"""rt_pool.py -- the ray-traced emitter pool: positions in the Denver scene, traced once to the URA.

``plans/aoa_sionna_workload.md``.  The workload's ``mode="rt"`` (:mod:`.workload`) draws each new emitter
from this pool: a position on the ground of one sector of the Denver site (``examples/data/denver/``),
with every ray-traced path from it to the receiver.

**The geometry** is the Denver scene's (:mod:`examples.data.denver.scenario`): the base station 40 m
above the grid point nearest the origin, and the candidate positions drawn by the drop rule
(:func:`~examples.data.denver.scenario.sector_points`: the 10 m coverage grid, 100 m to 2 km, outside
buildings, in the sector's 120-degree wedge) for **one sector**, at yaw 0, 1.5 m above the ground.  Each
candidate is a transmitter with the drops' V dipole pointed at the base station; the receiver is **one**
tr38901 element (8 dBi) facing the sector's boresight and **tilted down 6 degrees**, so the element
pattern is the geometric model's (:func:`examples.aoa_detect.array.element_gain_db`).  The solver is the
drops' (``max_depth`` 3, specular reflection only, deterministic).

**One element traced, the URA applied** (the Denver helpers' method): each path keeps its arrival
direction ``k_rx``, and the 4 x 4 array is applied afterwards (:func:`path_directions` gives each path's
azimuth and elevation in the array's frame; the array itself, vertical and facing boresight, is
:func:`examples.aoa_detect.array.steering`).  The tilt is the element's only: the array's plane is
vertical, as in the geometric model.

**The pool** keeps, in draw order, the first ``POOL_MAX`` candidates with at least one path above the
noise floor at the top of the transmit power range (per-element SNR above 0 dB at 30 dBm); the rest
(no path at all, or every path too weak) are counted in the metadata.  The pool's file is committed
(``data/denver_pool.npz`` and ``.json``), so the workload needs numpy only; ``-m sionna`` retraces a
batch and compares.

**The truth.**  An emitter with a line-of-sight path (a valid path with no interaction) has its truth
direction from the geometry, the direction from the array to the emitter; one without has its strongest
path's direction of arrival.  Both are kept (:meth:`Pool.truth`).

``python -m examples.aoa_detect.rt_pool`` traces the pool (about 3 minutes on 4 CPU threads).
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

#: The sector the receiver serves (the Denver site's sector 0) and the element's downtilt.
SECTOR_YAW = 0.0
TILT_DEG = 6.0
#: Candidates drawn, the pool's size, and the seed of the draw.
N_CAND = 3000
POOL_MAX = 2000
POOL_SEED = 1
#: Transmitters per traced scene (memory, and one spec hash per batch).
BATCH = 100
#: The top of the transmit power range and the noise floor at 30.72 MHz with a 7 dB noise figure
#: (``WorkloadConfig``'s ``pt_dbm[1]`` and ``noise_dbm``): a kept position has a path above it.
PT_MAX_DBM = 30.0
NOISE_DBM = -174.0 + 10.0 * np.log10(30.72e6) + 7.0
C_LIGHT = 299_792_458.0


# -- drawing and tracing (needs Sionna) -------------------------------------------------------------
def candidates(grid: sc.Grid, n: int = N_CAND, seed: int = POOL_SEED) -> tuple[np.ndarray, np.ndarray]:
    """``(gnb, pos)``: the BS and ``n`` candidate positions ``(n, 3)``, drawn without replacement from
    the sector's grid points (:func:`~examples.data.denver.scenario.sector_points`)."""
    gnb = sc.bs_position(grid)
    ok = sc.sector_points(grid, gnb, SECTOR_YAW)
    rng = np.random.default_rng(seed)
    pick = rng.choice(ok[0].size, n, replace=False)
    r, c = ok[0][pick], ok[1][pick]
    pos = np.column_stack((grid.xgrid[r, c], grid.ygrid[r, c], grid.zmax[r, c] + sc.UE_HEIGHT))
    return gnb, pos.astype(np.float64)


def scene_spec(gnb: np.ndarray, pos: np.ndarray, scene_xml: Path = sc.SCENE_XML):
    """The ``SceneSpec`` of one batch: the positions transmit, the tilted sector element receives."""
    from waveflow.rfenv.sionna_backend import DeviceSpec, SceneSpec

    tx = tuple(DeviceSpec(f"e-{k}", tuple(p), look_at=tuple(gnb)) for k, p in enumerate(pos))
    rx = (DeviceSpec("bs", tuple(gnb), orientation=(SECTOR_YAW, np.radians(TILT_DEG), 0.0)),)
    return SceneSpec(scene=str(scene_xml), frequency_hz=sc.FC, transmitters=tx, receivers=rx,
                     tx_array=sc.UE_ARRAY, rx_array=sc.RX_ELEMENT, solver=sc.SOLVER)


def trace_batch(gnb: np.ndarray, pos: np.ndarray) -> dict:
    """Trace one batch: :func:`~examples.data.denver.scenario.trace_links` with the receiver axis
    dropped, so ``a``, ``tau``, ``valid``, ``los`` are ``(n, P)`` and ``k_rx`` is ``(n, P, 3)``."""
    rec = sc.trace_links(scene_spec(gnb, pos))
    return {k: (v[0] if k != "spec_hash" else v) for k, v in rec.items()}


def _pad(x: np.ndarray, p: int, fill) -> np.ndarray:
    w = [(0, 0)] * x.ndim
    w[1] = (0, p - x.shape[1])
    return np.pad(x, w, constant_values=fill)


def build(out: Path = POOL_FILE, threads: int = 4, n_cand: int = N_CAND) -> Path:
    """Trace the candidates in batches and write the pool's ``.npz`` and ``.json``."""
    import time

    import drjit as dr

    from waveflow.rfenv.sionna_backend import import_sionna, versions

    import_sionna()
    dr.set_thread_count(threads)
    t0 = time.time()
    grid = sc.coverage_grid()
    gnb, pos = candidates(grid, n_cand)
    recs = [trace_batch(gnb, pos[i:i + BATCH]) for i in range(0, n_cand, BATCH)]
    seconds = time.time() - t0
    p = max(r["a"].shape[1] for r in recs)
    cat = {k: np.concatenate([_pad(r[k], p, 0) for r in recs]) for k in ("a", "tau", "valid", "los", "k_rx")}
    gain = np.where(cat["valid"], np.abs(cat["a"]) ** 2, 0.0)
    no_path = ~cat["valid"].any(axis=1)
    above = (PT_MAX_DBM + 10.0 * np.log10(np.maximum(gain.max(axis=1), 1e-300)) > NOISE_DBM) & ~no_path
    keep = np.flatnonzero(above)[:POOL_MAX]
    p_keep = int(cat["valid"][keep].sum(axis=1).max())
    arrays = {"gnb": gnb, "pos": pos[keep], "cand_index": keep}
    for k in ("a", "tau", "valid", "los", "k_rx"):
        arrays[k] = cat[k][keep][:, :p_keep]
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **arrays)
    los = arrays["los"].any(axis=1)
    los_cand = cat["los"].any(axis=1)
    meta = {
        "scene": "examples/data/denver/denver.xml",
        "sector_yaw_rad": SECTOR_YAW, "tilt_deg": TILT_DEG, "seed": POOL_SEED,
        "candidates": int(n_cand), "batch": BATCH,
        "no_path": int(no_path.sum()), "below_floor": int((~no_path & ~above).sum()),
        "eligible": int(above.sum()), "kept": int(keep.size),
        "los": int(los.sum()), "los_fraction": float(los.mean()),
        "candidates_los": int(los_cand.sum()),
        "candidates_with_path_los_fraction": float(los_cand.sum() / max((~no_path).sum(), 1)),
        "max_paths": p_keep,
        "spec_hash": [r["spec_hash"] for r in recs],
        "versions": versions(),
        "trace_seconds": round(seconds, 1),
        "threads": threads,
    }
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1) + "\n")
    return out


# -- the committed pool (numpy only) ---------------------------------------------------------------
def direction(k: np.ndarray, yaw: float = SECTOR_YAW) -> tuple[np.ndarray, np.ndarray]:
    """``(phi, eps)``: the azimuth about boresight and the elevation of unit vectors ``k (..., 3)`` in
    the global frame, for an array facing ``yaw`` (its plane vertical)."""
    k = np.asarray(k, dtype=np.float64)
    c, s = np.cos(yaw), np.sin(yaw)
    x = c * k[..., 0] + s * k[..., 1]
    y = -s * k[..., 0] + c * k[..., 1]
    return np.arctan2(y, x), np.arcsin(np.clip(k[..., 2], -1.0, 1.0))


@dataclass(frozen=True, eq=False)
class Pool:
    """The committed pool: ``gnb`` (3,), ``pos`` (N, 3), and per path ``a``, ``tau``, ``valid``,
    ``los`` (N, P) and ``k_rx`` (N, P, 3)."""

    gnb: np.ndarray
    pos: np.ndarray
    a: np.ndarray
    tau: np.ndarray
    valid: np.ndarray
    los: np.ndarray
    k_rx: np.ndarray
    meta: dict

    def __len__(self) -> int:
        return int(self.pos.shape[0])

    @property
    def has_los(self) -> np.ndarray:
        return self.los.any(axis=1)

    @property
    def range_m(self) -> np.ndarray:
        """Horizontal distance from the BS."""
        return np.hypot(self.pos[:, 0] - self.gnb[0], self.pos[:, 1] - self.gnb[1])

    def gain_db(self) -> np.ndarray:
        """Each position's channel power gain, every path summed in power (dB)."""
        g = np.where(self.valid, np.abs(self.a) ** 2, 0.0).sum(axis=1)
        return 10.0 * np.log10(g)

    def element_gain_db(self, n_h: int, n_v: int, fs: float) -> np.ndarray:
        """Each position's mean power gain per element of the ``n_h x n_v`` URA, with its signal
        applied as :class:`EmitterSignal` applies it (dB).

        For a white unit-power signal, element ``i`` receives ``sum_pq g_p g_q* a_ip a_iq* R_pq``, with
        ``R_pq = sum_m h_p[m] h_q[m]`` the overlap of the paths' delay filters (the applier's own
        windowed-sinc kernels at their relative delays).  Paths far apart in delay add in power; paths
        within a sample of each other (a line of sight and a grazing ground reflection) add
        coherently, which the power sum (:meth:`gain_db`) does not see.  The per-element SNR of an
        emitter is its transmit power plus this gain, less the noise.
        """
        return _element_gain_db(self, int(n_h), int(n_v), float(fs))

    def path_directions(self) -> tuple[np.ndarray, np.ndarray]:
        """``(phi, eps)`` of every path, ``(N, P)``, in the array's frame."""
        return direction(self.k_rx)

    def los_direction(self) -> tuple[np.ndarray, np.ndarray]:
        """``(phi, eps)`` from the array to each position, from the geometry."""
        u = self.pos - self.gnb
        return direction(u / np.linalg.norm(u, axis=1, keepdims=True))

    def strongest(self) -> np.ndarray:
        """Each position's strongest path."""
        return np.argmax(np.where(self.valid, np.abs(self.a), -1.0), axis=1)

    def truth(self) -> dict:
        """The truth per position: ``phi``, ``eps`` (the line of sight's, or with none the strongest
        path's), ``los``, and both directions ``los_phi``, ``los_eps``, ``sp_phi``, ``sp_eps``."""
        lp, le = self.los_direction()
        pp, pe = self.path_directions()
        i = self.strongest()
        n = np.arange(len(self))
        sp, se = pp[n, i], pe[n, i]
        los = self.has_los
        return {"phi": np.where(los, lp, sp), "eps": np.where(los, le, se), "los": los,
                "los_phi": lp, "los_eps": le, "sp_phi": sp, "sp_eps": se}


@cache
def _element_gain_db(pool: Pool, n_h: int, n_v: int, fs: float) -> np.ndarray:
    from examples.aoa_detect.array import steering
    from waveflow.rfenv.apply import DEFAULT_BETA, DEFAULT_FILT_LEN, fractional_delay_kernel, split_delay

    half = DEFAULT_FILT_LEN // 2
    phi, eps = pool.path_directions()
    out = np.empty(len(pool))
    for i in range(len(pool)):
        v = pool.valid[i]
        tau = pool.tau[i][v] - pool.tau[i][v].min()
        ks = [split_delay(float(t), fs, half) for t in tau]
        h = np.zeros((tau.size, max(k for k, _ in ks) + DEFAULT_FILT_LEN))
        for p, (k, mu) in enumerate(ks):     # y(n) = sum_j c[j] x(n - k - j), j = -half+1 .. half
            h[p, k - half + 1: k + half + 1] = fractional_delay_kernel(mu, DEFAULT_FILT_LEN, DEFAULT_BETA)
        R = h @ h.T
        w = pool.a[i][v][None, :] * steering(phi[i][v], eps[i][v], n_h, n_v).T     # (n_rx, P)
        out[i] = 10.0 * np.log10(np.real(np.einsum("ip,pq,iq->i", w, R, w.conj())).mean())
    out.setflags(write=False)
    return out


@cache
def load(path: str = str(POOL_FILE)) -> Pool:
    """The pool at ``path`` (cached)."""
    p = Path(path)
    with np.load(p) as f:
        d = {k: f[k] for k in ("gnb", "pos", "a", "tau", "valid", "los", "k_rx")}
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

    ``y[k, i] = sum_p g_p a_i(phi_p, eps_p) s(k - tau_p + tau_0 - D)`` with ``g_p`` the path's
    coefficient scaled to the noise (``amp``), ``a`` the unit-modulus steering vector
    (:func:`examples.aoa_detect.array.steering`), ``tau_0`` the earliest path's delay and ``D`` the
    interpolator's group delay.  The delays are applied by :class:`waveflow.rfenv.apply.ChannelApplier`
    (relative delays, windowed-sinc fractional delay) on a :func:`path_pathset`, one channel per path,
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
        self.applier = ChannelApplier(path_pathset(np.asarray(tau)), fs, delay_mode="relative")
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


def emitter_signal(pool: Pool, i: int, amp: float, n_h: int, n_v: int, fs: float) -> EmitterSignal:
    """The :class:`EmitterSignal` of pool position ``i`` (its valid paths) at noise-scaled ``amp``."""
    v = pool.valid[i]
    phi, eps = pool.path_directions()
    return EmitterSignal(pool.a[i][v], pool.tau[i][v], phi[i][v], eps[i][v], amp, n_h, n_v, fs)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=build.__doc__)
    ap.add_argument("--out", type=Path, default=POOL_FILE)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--candidates", type=int, default=N_CAND)
    a = ap.parse_args()
    print(build(a.out, a.threads, a.candidates))
