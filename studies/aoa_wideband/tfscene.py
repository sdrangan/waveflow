"""Random time-frequency emitter scenes for the wideband AoA study, on the ray-traced Denver pool.

The time-frequency model is the one of ``RandTFSource.gen_rand_signals`` in the TRACER spectrum-sensing
project (sdrangan/tracerspecsense, ``specsense/tfsource.py``): emitters arrive at a fixed rate at uniform
times; each has a bandwidth log-uniform over a range, a uniform center, and a number of degrees of
freedom ``M`` that is exponential, so its duration is ``T = M / B`` -- narrow emitters last longer.
What is new here is the physics: in place of a random SNR and angle, each emitter sits at a position of
the ray-traced pool, so its path loss, its paths' directions and delays, and hence its per-element INR,
come from Sionna RT. Times and bands are snapped to the receiver's grid of FFT frames and bins.

    python studies/aoa_wideband/tfscene.py            # draws one scene and writes tfscene.png
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from examples.aoa_detect import rt_pool as rp  # noqa: E402
from examples.aoa_detect.array import steering  # noqa: E402


@dataclass
class SceneConfig:
    fs: float = 30.72e6           #: sample rate (Hz), the band monitored
    n_fft: int = 256              #: bins; a frame is n_fft / fs seconds
    tmax: float = 50e-3           #: scene length (s)
    rate: float = 1500.0          #: emitter arrivals per second
    bw_range: tuple = (1 / 256, 0.5)  #: bandwidth range, fraction of fs (log-uniform)
    dof_mean: float = 5e3         #: mean degrees of freedom M (exponential); T = M / B
    tmax_frac: float = 0.9        #: an emitter lasts at most this fraction of the scene
    pt_dbm: tuple = (5.0, 30.0)   #: transmit power range (uniform in dBm)
    sector: int = 0               #: the receiving sector
    n_h: int = 4                  #: array columns
    n_v: int = 4                  #: array rows

    @property
    def t_frame(self) -> float:
        return self.n_fft / self.fs

    @property
    def n_frames(self) -> int:
        return int(round(self.tmax / self.t_frame))


@dataclass
class Scene:
    cfg: SceneConfig
    emitters: pd.DataFrame        #: one row per emitter (times, band, position, power, INR)
    paths: list = field(default_factory=list)  #: per emitter: dict of phi, eps, tau, alpha, pw (per path)


_POOL = None


def _pool():
    global _POOL
    if _POOL is None:
        p = rp.load()
        phi, eps = p.path_directions()
        _POOL = (p, phi, eps)
    return _POOL


def _front_deg(phi: float) -> float:
    """Azimuth as the planar array sees it: a path from behind appears at its mirror in the array's plane."""
    az = float(np.angle(np.exp(1j * phi)))
    if abs(az) > np.pi / 2:
        az = float(np.sign(az) * np.pi - az)
    return float(np.rad2deg(az))


def gen_scene(cfg: SceneConfig = SceneConfig(), rng: np.random.Generator | None = None) -> Scene:
    """Draw one scene. All randomness comes from ``rng`` (reproducible from a seed)."""
    rng = np.random.default_rng() if rng is None else rng
    pool, PHI, EPS = _pool()
    s = cfg.sector
    idx = np.flatnonzero(pool.valid[:, s].any(axis=1))
    noise_w = 10 ** (rp.NOISE_DBM / 10) * 1e-3          # over the whole band fs
    df = cfg.fs / cfg.n_fft

    n = rng.poisson(cfg.rate * cfg.tmax)
    # bandwidth log-uniform, snapped to whole bins
    lbw = np.log(np.asarray(cfg.bw_range) * cfg.fs)
    bw = np.exp(rng.uniform(lbw[0], lbw[1], n))
    nb = np.clip(np.round(bw / df).astype(int), 1, cfg.n_fft)
    f0 = rng.integers(0, cfg.n_fft - nb + 1)            # first bin
    # duration T = M / B, M exponential
    dof = rng.exponential(cfg.dof_mean, n)
    tdur = np.minimum(dof / (nb * df), cfg.tmax_frac * cfg.tmax)
    tstart = rng.uniform(0, 1, n) * (cfg.tmax - tdur)
    k0 = np.floor(tstart / cfg.t_frame).astype(int)
    k1 = np.maximum(k0 + 1, np.ceil((tstart + tdur) / cfg.t_frame).astype(int))
    k1 = np.minimum(k1, cfg.n_frames)
    pos = rng.choice(idx, n)
    pt_dbm = rng.uniform(*cfg.pt_dbm, n)

    rows, paths = [], []
    for j in range(n):
        v = pool.valid[pos[j], s]
        alpha = pool.a[pos[j], s][v]
        pt = 10 ** (pt_dbm[j] / 10) * 1e-3
        # per element and bin, relative to the noise: signal pt * (df / B), noise noise_w / n_fft
        scale2 = (pt / nb[j]) / (noise_w / cfg.n_fft)
        pw = scale2 * np.abs(alpha) ** 2
        ph, ep = PHI[pos[j], s][v], EPS[pos[j], s][v]
        i = int(np.argmax(pw))
        paths.append(dict(phi=ph, eps=ep, tau=pool.tau[pos[j], s][v], alpha=alpha * np.sqrt(scale2), pw=pw))
        rows.append(dict(
            k0=k0[j], k1=k1[j], f0=f0[j], f1=f0[j] + nb[j],
            t0=k0[j] * cfg.t_frame, t1=k1[j] * cfg.t_frame,
            fc=(f0[j] + nb[j] / 2 - cfg.n_fft / 2) * df, bw=nb[j] * df, dof=dof[j],
            pos=int(pos[j]), pt_dbm=pt_dbm[j], n_paths=int(v.sum()),
            inr_db=10 * np.log10(pw.sum()),             # per element per bin, all paths
            az=_front_deg(ph[i]), el=float(np.rad2deg(ep[i])),  # strongest path, as the array sees it
        ))
    return Scene(cfg, pd.DataFrame(rows), paths)


def inr_grid(scene: Scene) -> np.ndarray:
    """Total per-element INR (linear) in each (frame, bin): the trace of Q - I over the array size."""
    cfg = scene.cfg
    g = np.zeros((cfg.n_frames, cfg.n_fft))
    for r in scene.emitters.itertuples():
        g[r.k0:r.k1, r.f0:r.f1] += 10 ** (r.inr_db / 10)
    return g


def large_scale_Q(scene: Scene, k: int, f: int) -> np.ndarray:
    """The truth at frame k, bin f: I + sum over the active emitters' paths of pw a a^H."""
    cfg = scene.cfg
    N = cfg.n_h * cfg.n_v
    Q = np.eye(N, dtype=complex)
    act = scene.emitters.index[(scene.emitters.k0 <= k) & (scene.emitters.k1 > k)
                               & (scene.emitters.f0 <= f) & (scene.emitters.f1 > f)]
    for j in act:
        p = scene.paths[j]
        a = steering(p["phi"], p["eps"], cfg.n_h, cfg.n_v)
        Q += np.einsum("p,pi,pj->ij", p["pw"], a, a.conj())
    return Q


def summary(scene: Scene) -> dict:
    g = inr_grid(scene)
    occ = (scene.emitters.k0.values[:, None] <= np.arange(scene.cfg.n_frames)) & \
          (scene.emitters.k1.values[:, None] > np.arange(scene.cfg.n_frames))
    e = scene.emitters
    return dict(
        emitters=len(e), occupied_tiles=float((g > 0).mean()),
        active_at_once_mean=float(occ.sum(0).mean()),
        duration_ms_median=float(((e.t1 - e.t0) * 1e3).median()),
        bw_mhz_median=float(e.bw.median() / 1e6),
        inr_db_pct_10_50_90=np.percentile(e.inr_db, [10, 50, 90]).round(1).tolist(),
        multipath_emitters=int((e.n_paths > 1).sum()),
    )


def plot_scene(scene: Scene, fn: str | Path | None = None, title: str | None = None):
    """Two panels: the per-element INR in each time-frequency tile (dB), and each emitter as a
    rectangle coloured by its azimuth, with its INR on the label."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    cfg, e = scene.cfg, scene.emitters
    g = inr_grid(scene)
    ext = [-cfg.fs / 2e6, cfg.fs / 2e6, cfg.tmax * 1e3, 0]
    fig, ax = plt.subplots(1, 2, figsize=(12, 6), sharey=True, constrained_layout=True)

    gdb = np.where(g > 0, 10 * np.log10(np.maximum(g, 1e-12)), np.nan)
    im = ax[0].imshow(gdb, aspect="auto", extent=ext, cmap="viridis", vmin=-10, vmax=40,
                      interpolation="nearest")
    ax[0].set_facecolor("#f2f2f2")
    fig.colorbar(im, ax=ax[0], label="INR per element (dB), all emitters in the tile")
    ax[0].set_xlabel("frequency (MHz)")
    ax[0].set_ylabel("time (ms)")
    ax[0].set_title("Interference power")

    cmap = plt.get_cmap("coolwarm")
    df = cfg.fs / cfg.n_fft / 1e6
    for r in e.sort_values("inr_db").itertuples():
        x0 = (r.f0 - cfg.n_fft / 2) * df
        c = cmap((r.az + 90) / 180)
        a = float(np.clip((r.inr_db + 10) / 40, 0.35, 0.95))
        ax[1].add_patch(Rectangle((x0, r.t0 * 1e3), (r.f1 - r.f0) * df, (r.t1 - r.t0) * 1e3,
                                  facecolor=c, edgecolor="k", lw=0.4, alpha=a))
        if (r.f1 - r.f0) * df > 1.5 and (r.t1 - r.t0) * 1e3 > 1.5:
            ax[1].text(x0 + (r.f1 - r.f0) * df / 2, (r.t0 + r.t1) / 2 * 1e3,
                       f"{r.az:+.0f}°\n{r.inr_db:.0f} dB", ha="center", va="center", fontsize=7)
    ax[1].set_xlim(ext[0], ext[1])
    ax[1].set_ylim(ext[2], ext[3])
    ax[1].set_xlabel("frequency (MHz)")
    ax[1].set_title("Emitters: azimuth of the strongest path, INR")
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(-90, 90))
    fig.colorbar(sm, ax=ax[1], label="azimuth as the array sees it (deg); fainter = weaker")

    s = summary(scene)
    fig.suptitle(title or (f"{s['emitters']} emitters over {cfg.tmax * 1e3:.0f} ms, "
                           f"{s['active_at_once_mean']:.1f} active at once on average, "
                           f"{s['occupied_tiles'] * 100:.0f}% of tiles occupied"))
    if fn:
        fig.savefig(fn, dpi=130)
    return fig


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    sc = gen_scene(SceneConfig(), np.random.default_rng(seed))
    print(summary(sc))
    out = Path(__file__).with_name("tfscene.png")
    plot_scene(sc, out)
    print("wrote", out)
