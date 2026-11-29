"""rt_pool.py -- the ray-traced emitter pool: positions in the Denver scene, traced once to the site's
three sectors.

``plans/aoa_sionna_workload.md``.  The workload's ``mode="rt"`` (:mod:`.workload`) draws each new emitter
from this pool: a position on the ground of the Denver site (``examples/data/denver/``), with every
ray-traced path from it to each of the site's three sector arrays.

**The geometry** is the Denver scene's (:mod:`examples.data.denver.scenario`): the base station 40 m
above the grid point nearest the origin, three sectors at yaws 0, 120 and 240 degrees, and the
candidate positions drawn by the drop rule (:func:`~examples.data.denver.scenario.sector_points`: the
10 m coverage grid, 100 m to 2 km, outside buildings, in a sector's 120-degree wedge) for **each**
sector, 1.5 m above the ground.  Each candidate is a transmitter with the drops' V dipole pointed at the
base station; each sector receives with **one** tr38901 element (8 dBi) facing its boresight and
**tilted down 6 degrees**, so the element pattern is the geometric model's
(:func:`examples.aoa_detect.array.element_gain_db`).  The solver is the drops' (``max_depth`` 3, specular
reflection and transmission, no diffraction, deterministic).  A position's **home** is the sector it was
drawn in.

**One element traced, the URA applied** (the Denver helpers' method): each path keeps its arrival
direction ``k_rx``, and each sector's 4 x 4 array is applied afterwards (:meth:`Pool.path_directions`
gives each path's azimuth and elevation in its sector's frame; the array, vertical and facing
boresight, is :func:`examples.aoa_detect.array.steering`).  The tilt is the element's only.

**The pool** keeps every candidate with at least one path above the noise floor at the top of the
transmit power range in some sector (per-element SNR above 0 dB at 30 dBm); the rest (no path at all,
or every path too weak: inaudible, the same as no emitter) are counted in the metadata.  All are kept,
not a number per sector, so a position drawn uniformly from the pool is uniform over the ground an
emitter can be heard from: sector 2's wedge is mostly blocked, and keeps fewer.  The pool's file is committed (``data/denver_pool.npz`` and ``.json``), so the workload needs
numpy only; ``-m sionna`` retraces a batch and compares.

**The truth, per sector.**  In a sector with a line-of-sight path (a valid path with no interaction),
the direction from the array to the emitter, in that sector's frame; in a sector without one, its
strongest path's direction of arrival; in a sector with no path, none (NaN).  :meth:`Pool.truth`.

``python -m examples.aoa_detect.rt_pool`` traces the pool (a few minutes on 4 CPU threads).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

from examples.data.denver import scenario as sc

HERE = Path(__file__).resolve().parent
#: The committed pool.
POOL_FILE = HERE / "data" / "denver_pool.npz"

#: The sectors (the Denver site's) and the elements' downtilt.
N_SECT = sc.N_SECT
YAWS = tuple(2.0 * np.pi * s / N_SECT for s in range(N_SECT))
TILT_DEG = 6.0
#: Candidates drawn per sector, and the seed of the draw.
N_CAND_PER_SECTOR = 3000
POOL_SEED = 1
#: Transmitters per traced scene (memory, and one spec hash per batch).
BATCH = 100
#: The top of the transmit power range and the noise floor at 30.72 MHz with a 7 dB noise figure
#: (``WorkloadConfig``'s ``pt_dbm[1]`` and ``noise_dbm``): a kept position has a path above it.
PT_MAX_DBM = 30.0
NOISE_DBM = -174.0 + 10.0 * np.log10(30.72e6) + 7.0
C_LIGHT = 299_792_458.0


# -- drawing and tracing (needs Sionna) -------------------------------------------------------------
def candidates(grid: sc.Grid, n: int = N_CAND_PER_SECTOR, seed: int = POOL_SEED):
    """``(gnb, pos, home)``: the BS, ``n`` candidate positions per sector ``(N_SECT * n, 3)`` drawn
    without replacement from each sector's grid points
    (:func:`~examples.data.denver.scenario.sector_points`), and each one's home sector."""
    gnb = sc.bs_position(grid)
    rng = np.random.default_rng(seed)
    pos, home = [], []
    for s, yaw in enumerate(YAWS):
        ok = sc.sector_points(grid, gnb, yaw)
        pick = rng.choice(ok[0].size, n, replace=False)
        r, c = ok[0][pick], ok[1][pick]
        pos.append(np.column_stack((grid.xgrid[r, c], grid.ygrid[r, c], grid.zmax[r, c] + sc.UE_HEIGHT)))
        home.append(np.full(n, s))
    return gnb, np.vstack(pos).astype(np.float64), np.concatenate(home)


def scene_spec(gnb: np.ndarray, pos: np.ndarray, scene_xml: Path = sc.SCENE_XML):
    """The ``SceneSpec`` of one batch: the positions transmit, the three tilted sector elements
    receive."""
    from waveflow.rfenv.sionna_backend import DeviceSpec, SceneSpec

    tx = tuple(DeviceSpec(f"e-{k}", tuple(p), look_at=tuple(gnb)) for k, p in enumerate(pos))
    rx = tuple(DeviceSpec(f"bs-{s}", tuple(gnb), orientation=(float(yaw), np.radians(TILT_DEG), 0.0))
               for s, yaw in enumerate(YAWS))
    return SceneSpec(scene=str(scene_xml), frequency_hz=sc.FC, transmitters=tx, receivers=rx,
                     tx_array=sc.UE_ARRAY, rx_array=sc.RX_ELEMENT, solver=sc.SOLVER)


def trace_batch(gnb: np.ndarray, pos: np.ndarray) -> dict:
    """Trace one batch: :func:`~examples.data.denver.scenario.trace_links` with the emitter first, so
    ``a``, ``tau``, ``valid``, ``los`` are ``(n, N_SECT, P)`` and ``k_rx`` is ``(n, N_SECT, P, 3)``."""
    rec = sc.trace_links(scene_spec(gnb, pos))
    return {k: (np.swapaxes(v, 0, 1) if k != "spec_hash" else v) for k, v in rec.items()}


def _pad(x: np.ndarray, p: int, fill) -> np.ndarray:
    w = [(0, 0)] * x.ndim
    w[2] = (0, p - x.shape[2])
    return np.pad(x, w, constant_values=fill)


def build(out: Path = POOL_FILE, threads: int = 4, n_cand: int = N_CAND_PER_SECTOR) -> Path:
    """Trace the candidates in batches and write the pool's ``.npz`` and ``.json``."""
    import time

    import drjit as dr

    from waveflow.rfenv.sionna_backend import import_sionna, versions

    import_sionna()
    dr.set_thread_count(threads)
    t0 = time.time()
    grid = sc.coverage_grid()
    gnb, pos, home = candidates(grid, n_cand)
    recs = [trace_batch(gnb, pos[i:i + BATCH]) for i in range(0, pos.shape[0], BATCH)]
    seconds = time.time() - t0
    p = max(r["a"].shape[2] for r in recs)
    cat = {k: np.concatenate([_pad(r[k], p, 0) for r in recs]) for k in ("a", "tau", "valid", "los", "k_rx")}
    gain = np.where(cat["valid"], np.abs(cat["a"]) ** 2, 0.0).max(axis=2)          # (n, S)
    no_path = ~cat["valid"].any(axis=(1, 2))
    above = (PT_MAX_DBM + 10.0 * np.log10(np.maximum(gain.max(axis=1), 1e-300)) > NOISE_DBM) & ~no_path
    keep = np.flatnonzero(above)
    p_keep = int(cat["valid"][keep].sum(axis=2).max())
    arrays = {"gnb": gnb, "yaws": np.array(YAWS), "pos": pos[keep], "home": home[keep], "cand_index": keep}
    for k in ("a", "tau", "valid", "los", "k_rx"):
        arrays[k] = cat[k][keep][:, :, :p_keep]
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **arrays)
    hk = arrays["home"]
    los_home = arrays["los"][np.arange(keep.size), hk].any(axis=1)
    with_path = ~no_path
    los_cand_home = cat["los"][np.arange(home.size), home].any(axis=1)
    meta = {
        "scene": "examples/data/denver/denver.xml",
        "yaws_rad": list(YAWS), "tilt_deg": TILT_DEG, "seed": POOL_SEED,
        "candidates": int(pos.shape[0]), "candidates_per_sector": int(n_cand), "batch": BATCH,
        "no_path": int(no_path.sum()), "below_floor": int((with_path & ~above).sum()),
        "eligible": int(above.sum()), "kept": int(keep.size),
        "kept_per_sector": [int((hk == s).sum()) for s in range(N_SECT)],
        "no_path_per_sector": [int((no_path & (home == s)).sum()) for s in range(N_SECT)],
        "los_home": int(los_home.sum()), "los_home_fraction": float(los_home.mean()),
        "candidates_los_home": int(los_cand_home.sum()),
        "candidates_with_path_los_home_fraction": float(los_cand_home.sum() / max(with_path.sum(), 1)),
        "max_paths": p_keep,
        "spec_hash": [r["spec_hash"] for r in recs],
        "versions": versions(),
        "trace_seconds": round(seconds, 1),
        "threads": threads,
    }
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1) + "\n")
    return out


# -- the committed pool (numpy only) ---------------------------------------------------------------
def direction(k: np.ndarray, yaw: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """``(phi, eps)``: the azimuth about boresight and the elevation of unit vectors ``k (..., 3)`` in
    the global frame, for an array facing ``yaw`` (its plane vertical)."""
    k = np.asarray(k, dtype=np.float64)
    c, s = np.cos(yaw), np.sin(yaw)
    x = c * k[..., 0] + s * k[..., 1]
    y = -s * k[..., 0] + c * k[..., 1]
    return np.arctan2(y, x), np.arcsin(np.clip(k[..., 2], -1.0, 1.0))


@dataclass(frozen=True, eq=False)
class Pool:
    """The committed pool: ``gnb`` (3,), ``yaws`` (S,), ``pos`` (N, 3), ``home`` (N,), and per sector
    and path ``a``, ``tau``, ``valid``, ``los`` (N, S, P) and ``k_rx`` (N, S, P, 3)."""

    gnb: np.ndarray
    yaws: np.ndarray
    pos: np.ndarray
    home: np.ndarray
    a: np.ndarray
    tau: np.ndarray
    valid: np.ndarray
    los: np.ndarray
    k_rx: np.ndarray
    meta: dict

    def __len__(self) -> int:
        return int(self.pos.shape[0])

    @property
    def n_sect(self) -> int:
        return int(self.yaws.size)

    @property
    def has_los(self) -> np.ndarray:
        """``(N, S)``: a line-of-sight path to each sector."""
        return self.los.any(axis=2)

    @property
    def has_path(self) -> np.ndarray:
        """``(N, S)``: any path to each sector."""
        return self.valid.any(axis=2)

    @property
    def range_m(self) -> np.ndarray:
        """Horizontal distance from the BS."""
        return np.hypot(self.pos[:, 0] - self.gnb[0], self.pos[:, 1] - self.gnb[1])

    def gain_db(self) -> np.ndarray:
        """``(N, S)``: each position's channel power gain to each sector, every path summed in power
        (dB; ``-inf`` with no path)."""
        g = np.where(self.valid, np.abs(self.a) ** 2, 0.0).sum(axis=2)
        with np.errstate(divide="ignore"):
            return 10.0 * np.log10(g)

    def element_gain_db(self, n_h: int, n_v: int, fs: float) -> np.ndarray:
        """``(N, S)``: each position's mean power gain per element of each sector's ``n_h x n_v`` URA,
        with its signal applied as :class:`EmitterSignal` applies it (dB; ``-inf`` with no path).

        For a white unit-power signal, element ``i`` receives ``sum_pq g_p g_q* a_ip a_iq* R_pq``, with
        ``R_pq = sum_m h_p[m] h_q[m]`` the overlap of the paths' delay filters (the applier's own
        windowed-sinc kernels at their delays).  Paths far apart in delay add in power; paths within a
        sample of each other (a line of sight and a grazing ground reflection) add coherently, which
        the power sum (:meth:`gain_db`) does not see.  An emitter's per-element SNR in a sector is its
        transmit power plus this gain, less the noise.
        """
        return _element_gain_db(self, int(n_h), int(n_v), float(fs))

    def path_directions(self) -> tuple[np.ndarray, np.ndarray]:
        """``(phi, eps)`` of every path, ``(N, S, P)``, in its sector's frame."""
        out = [direction(self.k_rx[:, s], float(y)) for s, y in enumerate(self.yaws)]
        return np.stack([o[0] for o in out], axis=1), np.stack([o[1] for o in out], axis=1)

    def los_direction(self) -> tuple[np.ndarray, np.ndarray]:
        """``(phi, eps)``, ``(N, S)``: from the array to each position, from the geometry, in each
        sector's frame."""
        u = self.pos - self.gnb
        u = u / np.linalg.norm(u, axis=1, keepdims=True)
        out = [direction(u, float(y)) for y in self.yaws]
        return np.stack([o[0] for o in out], axis=1), np.stack([o[1] for o in out], axis=1)

    def strongest(self) -> np.ndarray:
        """``(N, S)``: each position's strongest path to each sector."""
        return np.argmax(np.where(self.valid, np.abs(self.a), -1.0), axis=2)

    def ref_delay(self) -> np.ndarray:
        """``(N,)``: each position's earliest path over all sectors, the time reference of its signal."""
        return np.where(self.valid, self.tau, np.inf).min(axis=(1, 2))

    def truth(self) -> dict:
        """The truth per position and sector, ``(N, S)``: ``phi``, ``eps`` (the line of sight's, or with
        none the strongest path's, NaN with no path), ``los``, and both directions ``los_phi``,
        ``los_eps``, ``sp_phi``, ``sp_eps``."""
        lp, le = self.los_direction()
        pp, pe = self.path_directions()
        i = self.strongest()[..., None]
        sp = np.take_along_axis(pp, i, axis=2)[..., 0]
        se = np.take_along_axis(pe, i, axis=2)[..., 0]
        los, path = self.has_los, self.has_path
        phi = np.where(los, lp, np.where(path, sp, np.nan))
        eps = np.where(los, le, np.where(path, se, np.nan))
        return {"phi": phi, "eps": eps, "los": los, "los_phi": lp, "los_eps": le, "sp_phi": sp,
                "sp_eps": se}


@cache
def _element_gain_db(pool: Pool, n_h: int, n_v: int, fs: float) -> np.ndarray:
    from examples.aoa_detect.array import steering
    from waveflow.rfenv.apply import DEFAULT_BETA, DEFAULT_FILT_LEN, fractional_delay_kernel, split_delay

    half = DEFAULT_FILT_LEN // 2
    phi, eps = pool.path_directions()
    ref = pool.ref_delay()
    out = np.full((len(pool), pool.n_sect), -np.inf)
    for i in range(len(pool)):
        for s in range(pool.n_sect):
            v = pool.valid[i, s]
            if not v.any():
                continue
            ks = [split_delay(float(t), fs, half) for t in pool.tau[i, s][v] - ref[i]]
            h = np.zeros((len(ks), max(k for k, _ in ks) + DEFAULT_FILT_LEN))
            for p, (k, mu) in enumerate(ks):     # y(n) = sum_j c[j] x(n - k - j), j = -half+1 .. half
                h[p, k - half + 1: k + half + 1] = fractional_delay_kernel(mu, DEFAULT_FILT_LEN, DEFAULT_BETA)
            R = h @ h.T
            w = pool.a[i, s][v][None, :] * steering(phi[i, s][v], eps[i, s][v], n_h, n_v).T  # (n_rx, P)
            out[i, s] = 10.0 * np.log10(np.real(np.einsum("ip,pq,iq->i", w, R, w.conj())).mean())
    out.setflags(write=False)
    return out


@cache
def load(path: str = str(POOL_FILE)) -> Pool:
    """The pool at ``path`` (cached)."""
    p = Path(path)
    with np.load(p) as f:
        d = {k: f[k] for k in ("gnb", "yaws", "pos", "home", "a", "tau", "valid", "los", "k_rx")}
    meta = json.loads(p.with_suffix(".json").read_text())
    for v in d.values():
        v.setflags(write=False)
    return Pool(meta=meta, **d)


# -- the time-domain application ---------------------------------------------------------------
def path_pathset(tau: np.ndarray, carrier_hz: float = sc.FC):
    """A :class:`~waveflow.rfenv.paths.PathSet` with one receive channel per path: channel ``p`` holds
    path ``p`` alone, with unit amplitude and its delay (``tau (P,)``, seconds), no Doppler."""
    from waveflow.rfenv.paths import ABSOLUTE_DELAYS, SCHEMA_VERSION, PathSet, channel_map, spec_hash

    n = int(tau.size)
    shape = (n, 1, 1)
    spec = {"generator": "examples.aoa_detect.rt_pool.path_pathset",
            "tau": [float(t) for t in np.asarray(tau).ravel()]}
    manifest = {"schema_version": SCHEMA_VERSION, "carrier_hz": float(carrier_hz),
                "delays": ABSOLUTE_DELAYS,
                "channels": channel_map([("path", i) for i in range(n)], [("emitter", 0)]),
                "generator": {"name": "examples.aoa_detect.rt_pool"}, "spec": spec,
                "spec_hash": spec_hash(spec), "created": "2026-11-29"}
    return PathSet(a=np.ones(shape, complex), tau=np.asarray(tau, float).reshape(shape),
                   doppler=np.zeros(shape), valid=np.ones(shape, bool), manifest=manifest)


class EmitterSignal:
    """One emitter's signal at the URA, block by block, through its traced paths.

    ``y[k, i] = sum_p g_p a_i(phi_p, eps_p) s(k - tau_p - D)`` with ``g_p`` the path's coefficient
    scaled to the noise (``amp``), ``a`` the unit-modulus steering vector
    (:func:`examples.aoa_detect.array.steering`), ``tau_p`` its delay after the emitter's earliest path
    to any sector (so one emitter's three sectors share a time reference) and ``D`` the interpolator's
    group delay.  The delays are applied by :class:`waveflow.rfenv.apply.ChannelApplier` (windowed-sinc
    fractional delay) on a :func:`path_pathset`, one channel per path,
    and the steering vectors after; this is the applier on the full ``n_rx``-channel ``PathSet``,
    summed in another order.  :meth:`prime` fills the applier's history with signal, so an emitter is
    in steady state from its first block, as in the geometric model.
    """

    def __init__(self, a: np.ndarray, tau: np.ndarray, phi: np.ndarray, eps: np.ndarray,
                 amp: float, n_h: int, n_v: int, fs: float) -> None:
        from examples.aoa_detect.array import steering
        from waveflow.rfenv.apply import ChannelApplier

        self.g = np.asarray(a, complex) * float(amp)                      # (P,)
        self.S = steering(np.asarray(phi), np.asarray(eps), n_h, n_v)     # (P, n_rx)
        self.applier = ChannelApplier(path_pathset(np.asarray(tau)), fs, delay_mode="absolute")
        self.n = 0

    @property
    def history_len(self) -> int:
        return self.applier.history_len

    def prime(self, s: np.ndarray) -> None:
        """Feed ``s`` (``history_len`` samples, the emitter's signal before its first block)."""
        self.block(s)

    def block(self, s: np.ndarray) -> np.ndarray:
        """The ``(len(s), n_rx)`` samples at the array for the emitter's next ``len(s)`` samples."""
        f = self.applier.process(np.asarray(s, complex)[None, :], self.n)     # (P, len)
        self.n += f.shape[1]
        return (self.g[:, None] * f).T @ self.S


def emitter_signal(pool: Pool, i: int, s: int, amp: float, n_h: int, n_v: int,
                   fs: float) -> EmitterSignal | None:
    """The :class:`EmitterSignal` of pool position ``i`` at sector ``s`` (its valid paths, delays after
    :meth:`Pool.ref_delay`) at noise-scaled ``amp``; ``None`` with no path to the sector."""
    v = pool.valid[i, s]
    if not v.any():
        return None
    phi, eps = _directions(pool)
    return EmitterSignal(pool.a[i, s][v], pool.tau[i, s][v] - pool.ref_delay()[i], phi[i, s][v],
                         eps[i, s][v], amp, n_h, n_v, fs)


@cache
def _directions(pool: Pool):
    return pool.path_directions()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=build.__doc__)
    ap.add_argument("--out", type=Path, default=POOL_FILE)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--candidates", type=int, default=N_CAND_PER_SECTOR, help="per sector")
    a = ap.parse_args()
    print(build(a.out, a.threads, a.candidates))
