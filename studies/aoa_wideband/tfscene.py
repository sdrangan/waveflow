"""Random time-frequency emitter scenes for the wideband AoA study, on the ray-traced Denver pool.

**The scene.** The time-frequency model is the one of ``RandTFSource.gen_rand_signals`` in the TRACER
spectrum-sensing project (sdrangan/tracerspecsense, ``specsense/tfsource.py``): emitters arrive at a fixed
rate at uniform times; each has a bandwidth log-uniform over a range, a uniform center, and a number of
degrees of freedom ``M`` that is exponential, so its duration is ``T = M / B`` -- narrow emitters last
longer. In place of a random SNR and angle, each emitter sits at a position of the ray-traced pool, so its
path loss, its paths' directions and delays, and hence its per-element INR, come from Sionna RT.

**The waveforms** (``render``) are those of TRACER's ``TimeFreqSource`` (``specsense/source.py``): complex
Gaussian noise at ``fs / 2^n``, ``n = floor(log2(fs / B))``, gated to the emitter's active interval; a
Remez low-pass to the digital bandwidth ``2^n B / fs``; ``n`` stages of up-sampling by two, each with the
same Remez half-band filter; then a shift to the center. Each emitter costs about one sample of work per
output sample, however narrow. Gating at the low rate gives the burst natural ramps; the filters give the
band a roll-off. Each frame of ``n_fft`` samples goes through the receiver's FFT (rectangular or Hann
window), so a strong emitter leaks into its neighbours' bins. The array and the multipath are applied per
bin: ``X[k, f] = sum_e S_e[k, f] u_e(f) + noise``, ``u_e(f) = sum_p alpha_p a(theta_p) exp(-j 2 pi f tau_p)``,
exact while the paths' delays are well under a frame.

**The truth is nominal**: each emitter's designed band ``[fc - B/2, fc + B/2]``, its active interval
``[t0, t1]``, its paths and their powers. ``large_scale_Q`` is flat over that band and interval, taking the
fraction of each bin and frame they cover; the data keep the roll-off and the leakage, which a monitor must
see past rather than report.

    python studies/aoa_wideband/tfscene.py [seed] [--window=rect|hann]   # draws, renders, plots tfscene.png
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import signal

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
    bw_range: tuple = (1 / 256, 0.5)  #: nominal bandwidth range, fraction of fs (log-uniform)
    dof_mean: float = 5e3         #: mean degrees of freedom M (exponential); T = M / B
    tmax_frac: float = 0.9        #: an emitter lasts at most this fraction of the scene
    pt_dbm: tuple = (5.0, 30.0)   #: transmit power range (uniform in dBm)
    sector: int = 0               #: the receiving sector
    az_max: float | None = 60.0   #: keep emitters whose strongest path arrives within +-az_max deg (as the
                                  #: array sees it): the sector's own coverage; beyond it, near endfire, the
                                  #: 4 x 4 array aliases. None keeps every position heard by the sector
    n_h: int = 4                  #: array columns
    n_v: int = 4                  #: array rows
    window: str = "rect"          #: the receiver's FFT window: "rect" or "hann"
    gen_taps: int = 40            #: taps of each generating filter (TRACER's default)
    gen_trans: float = 0.04       #: their transition band, fraction of each stage's rate (TRACER's default)
    nstage_max: int = 10          #: at most 2^10 up-sampling

    @property
    def t_frame(self) -> float:
        return self.n_fft / self.fs

    @property
    def n_frames(self) -> int:
        return int(round(self.tmax / self.t_frame))

    @property
    def df(self) -> float:
        return self.fs / self.n_fft


@dataclass
class Scene:
    cfg: SceneConfig
    emitters: pd.DataFrame        #: one row per emitter: nominal times and band, position, power, INR
    paths: list = field(default_factory=list)  #: per emitter: dict of phi, eps, tau, alpha, pw (per path)


_POOLS = {}


def _pool(path: str | None = None):
    """The ray-traced pool (Denver's by default; any file of rt_pool's format, e.g. the Munich pool)."""
    key = str(path or rp.POOL_FILE)
    if key not in _POOLS:
        p = rp.load(key)
        phi, eps = p.path_directions()
        _POOLS[key] = (p, phi, eps)
    return _POOLS[key]


def _front_deg(phi: float) -> float:
    """Azimuth as the planar array sees it: a path from behind appears at its mirror in the array's plane."""
    az = float(np.angle(np.exp(1j * phi)))
    if abs(az) > np.pi / 2:
        az = float(np.sign(az) * np.pi - az)
    return float(np.rad2deg(az))


# --------------------------------------------------------------------------------------------- the scene
def gen_scene(cfg: SceneConfig = SceneConfig(), rng: np.random.Generator | None = None) -> Scene:
    """Draw one scene's emitters (nominal parameters). All randomness comes from ``rng``."""
    rng = np.random.default_rng() if rng is None else rng
    pool, PHI, EPS = _pool()
    s = cfg.sector
    idx = np.flatnonzero(pool.valid[:, s].any(axis=1))
    if cfg.az_max is not None:
        pw0 = np.where(pool.valid[idx, s], np.abs(pool.a[idx, s]) ** 2, -1)
        j = np.argmax(pw0, axis=1)
        az0 = np.array([_front_deg(PHI[i, s][jj]) for i, jj in zip(idx, j)])
        idx = idx[np.abs(az0) <= cfg.az_max]
    # the pool's noise floor (7 dB noise figure) over the whole band fs
    noise_w = 10 ** ((-174.0 + 10 * np.log10(cfg.fs) + 7.0) / 10) * 1e-3
    df, n_fft = cfg.df, cfg.n_fft

    n = rng.poisson(cfg.rate * cfg.tmax)
    lbw = np.log(np.asarray(cfg.bw_range) * cfg.fs)
    bw = np.exp(rng.uniform(lbw[0], lbw[1], n))         # nominal bandwidth (Hz), not snapped
    fc = rng.uniform(-0.5, 0.5, n) * (cfg.fs - bw)      # the band inside [-fs/2, fs/2]
    dof = rng.exponential(cfg.dof_mean, n)
    tdur = np.minimum(dof / bw, cfg.tmax_frac * cfg.tmax)
    t0 = rng.uniform(0, 1, n) * (cfg.tmax - tdur)
    t1 = t0 + tdur
    pos = rng.choice(idx, n)
    pt_dbm = rng.uniform(*cfg.pt_dbm, n)

    rows, paths = [], []
    for j in range(n):
        v = pool.valid[pos[j], s]
        alpha = pool.a[pos[j], s][v]
        pt = 10 ** (pt_dbm[j] / 10) * 1e-3
        # per element and bin inside the band, relative to the noise: signal pt * df / B, noise noise_w / n_fft
        scale2 = (pt * df / bw[j]) / (noise_w / n_fft)
        pw = scale2 * np.abs(alpha) ** 2
        ph, ep = PHI[pos[j], s][v], EPS[pos[j], s][v]
        i = int(np.argmax(pw))
        paths.append(dict(phi=ph, eps=ep, tau=pool.tau[pos[j], s][v], alpha=alpha * np.sqrt(scale2), pw=pw))
        fl = (fc[j] - bw[j] / 2) / df + n_fft / 2         # band edges in bins (continuous)
        fh = (fc[j] + bw[j] / 2) / df + n_fft / 2
        rows.append(dict(
            t0=t0[j], t1=t1[j], fc=fc[j], bw=bw[j], fl=fl, fh=fh, dof=dof[j],
            # the frames and bins the nominal emitter touches (any overlap)
            k0=int(np.floor(t0[j] / cfg.t_frame)), k1=int(min(np.ceil(t1[j] / cfg.t_frame), cfg.n_frames)),
            f0=int(np.floor(fl)), f1=int(min(np.ceil(fh), n_fft)),
            pos=int(pos[j]), pt_dbm=pt_dbm[j], n_paths=int(v.sum()),
            inr_db=10 * np.log10(pw.sum()),             # per element per bin inside the band, all paths
            az=_front_deg(ph[i]), el=float(np.rad2deg(ep[i])),  # strongest path, as the array sees it
        ))
    cols = ["t0", "t1", "fc", "bw", "fl", "fh", "dof", "k0", "k1", "f0", "f1", "pos", "pt_dbm", "n_paths",
            "inr_db", "az", "el"]
    em = pd.DataFrame(rows, columns=cols)
    em["k1"] = np.maximum(em.k1, em.k0 + 1)
    return Scene(cfg, em, paths)


def _overlap(lo, hi, a, b):
    return np.clip(np.minimum(hi, b) - np.maximum(lo, a), 0, None)


def coverage(scene: Scene, j: int):
    """Fractions of each frame k0..k1-1 and each bin f0..f1-1 that emitter j's nominal interval and band cover."""
    cfg, e = scene.cfg, scene.emitters.iloc[j]
    k = np.arange(int(e.k0), int(e.k1))
    f = np.arange(int(e.f0), int(e.f1))
    tc = _overlap(k * cfg.t_frame, (k + 1) * cfg.t_frame, e.t0, e.t1) / cfg.t_frame
    fcv = _overlap(f, f + 1, e.fl, e.fh)
    return k, tc, f, fcv


def inr_grid(scene: Scene) -> np.ndarray:
    """Nominal total per-element INR (linear) in each (frame, bin)."""
    cfg = scene.cfg
    g = np.zeros((cfg.n_frames, cfg.n_fft))
    for j, r in enumerate(scene.emitters.itertuples()):
        k, tc, f, fcv = coverage(scene, j)
        g[np.ix_(k, f)] += 10 ** (r.inr_db / 10) * np.outer(tc, fcv)
    return g


def emitter_Q(scene: Scene, j: int) -> np.ndarray:
    """Emitter j's spatial covariance inside its band and interval: sum over paths of pw a a^H."""
    cfg, p = scene.cfg, scene.paths[j]
    a = steering(p["phi"], p["eps"], cfg.n_h, cfg.n_v)
    return np.einsum("p,pi,pj->ij", p["pw"], a, a.conj())


def large_scale_Q(scene: Scene, k: int, f: int) -> np.ndarray:
    """The nominal truth at frame k, bin f: I + sum over emitters of (fraction covered) x emitter_Q."""
    cfg = scene.cfg
    N = cfg.n_h * cfg.n_v
    Q = np.eye(N, dtype=complex)
    e = scene.emitters
    for j in np.flatnonzero((e.k0 <= k) & (e.k1 > k) & (e.f0 <= f) & (e.f1 > f)):
        r = e.iloc[j]
        tc = _overlap(k * cfg.t_frame, (k + 1) * cfg.t_frame, r.t0, r.t1) / cfg.t_frame
        fcv = _overlap(f, f + 1, r.fl, r.fh)
        Q += tc * fcv * emitter_Q(scene, j)
    return Q


# ------------------------------------------------------------------------------------------ the waveforms
_FILT = {}


def _filters(cfg: SceneConfig, digbw: float | None):
    """TRACER's Remez filters: the initial low-pass at digbw (None if it would pass everything), and the
    half-band of each up-sampling stage, scaled so a stage keeps the power of a signal in its pass band."""
    key = ("half", cfg.gen_taps, cfg.gen_trans)
    if key not in _FILT:
        t = cfg.gen_trans
        h = signal.remez(cfg.gen_taps, [0, 0.25 - t / 2, 0.25 + t / 2, 0.5], [1, 0], weight=[0.2, 1], fs=1)
        _FILT[key] = h * np.sqrt(2 / np.sum(h ** 2))
    init = None
    if digbw is not None and digbw / 2 + cfg.gen_trans / 2 < 0.5:
        t = cfg.gen_trans
        b = signal.remez(cfg.gen_taps, [0, (digbw - t) / 2, (digbw + t) / 2, 0.5], [1, 0], weight=[0.2, 1], fs=1)
        init = b / np.sqrt(np.sum(b ** 2))
    return init, _FILT[key]


def _stage_gain(cfg: SceneConfig) -> float:
    """Power gain of one up-sampling stage on a signal in its pass band, measured once on long noise."""
    key = ("gain", cfg.gen_taps, cfg.gen_trans)
    if key not in _FILT:
        r = np.random.default_rng(12345)
        init, half = _filters(cfg, 0.8)
        x = (r.standard_normal(1 << 16) + 1j * r.standard_normal(1 << 16)) / np.sqrt(2)
        x = np.convolve(x, init)[cfg.gen_taps:-cfg.gen_taps]
        y = signal.upfirdn(half, x, up=2)[2 * cfg.gen_taps:-2 * cfg.gen_taps]
        _FILT[key] = np.mean(np.abs(y) ** 2) / np.mean(np.abs(x) ** 2)
    return _FILT[key]


def waveform(cfg: SceneConfig, bw: float, fc: float, t0: float, t1: float, rng: np.random.Generator):
    """One emitter's baseband samples at fs, TRACER's way. Returns (n_start, x): x[i] is sample n_start + i.
    Scaled so the power per bin inside the band, through a unit-gain FFT, is 1 (the paths carry the INR)."""
    fs, L = cfg.fs, cfg.gen_taps
    nst = int(np.clip(np.floor(np.log2(fs / bw)), 0, cfg.nstage_max))
    R = 2 ** nst
    digbw = R * bw / fs
    init, half = _filters(cfg, digbw)
    n_on, n_off = int(np.floor(t0 * fs)), int(np.ceil(t1 * fs))
    m = max(1, int(np.ceil((n_off - n_on) / R)))                  # low-rate samples while on
    x = (rng.standard_normal(m) + 1j * rng.standard_normal(m)) / np.sqrt(2)
    delay = 0.0                                                   # group delay, in output samples
    if init is not None:
        x = np.convolve(x, init)
        delay += (L - 1) / 2 * R
    for i in range(1, nst + 1):
        x = signal.upfirdn(half, x, up=2)
        delay += (L - 1) / 2 * 2 ** (nst - i)
    x = x / np.sqrt(_stage_gain(cfg) ** nst)                     # unit power while on, in the band
    n_start = n_on - int(round(delay))
    n = n_start + np.arange(len(x))
    x = x * np.exp(2j * np.pi * fc * n / fs)
    # unit power spread over B / df bins: per bin (unit-gain FFT) n_fft * P / (B / df) = 1
    return n_start, x * np.sqrt(bw / cfg.df / cfg.n_fft)


def _window(cfg: SceneConfig) -> np.ndarray:
    if cfg.window == "rect":
        w = np.ones(cfg.n_fft)
    elif cfg.window == "hann":
        w = np.hanning(cfg.n_fft + 1)[:-1]
    else:
        raise ValueError(cfg.window)
    return w / np.sqrt(np.mean(w ** 2))                           # unit noise power per bin


def signatures(scene: Scene) -> list:
    """Per emitter, u_e(f) for every bin: sum over paths of alpha a(theta) exp(-j 2 pi f tau). (n_fft, N)."""
    cfg = scene.cfg
    fr = (np.arange(cfg.n_fft) - cfg.n_fft // 2) * cfg.df
    out = []
    for p in scene.paths:
        A = steering(p["phi"], p["eps"], cfg.n_h, cfg.n_v)
        out.append((np.exp(-2j * np.pi * fr[:, None] * p["tau"][None, :]) * p["alpha"][None, :]) @ A)
    return out


def render(scene: Scene, rng: np.random.Generator, k_range: tuple | None = None, noise: bool = True):
    """Yield (k, X) for each frame: X (n_fft, N) the array's FFT outputs, bins in order of frequency
    (-fs/2 first), unit noise per bin and element. Emitters' waveforms are made once, lazily."""
    cfg = scene.cfg
    N, n = cfg.n_h * cfg.n_v, cfg.n_fft
    w = _window(cfg) / np.sqrt(n)                                 # unit-gain FFT
    U = signatures(scene)
    e = scene.emitters
    wav = {}
    k_lo, k_hi = k_range or (0, cfg.n_frames)
    for k in range(k_lo, k_hi):
        s0, s1 = k * n, (k + 1) * n
        X = np.zeros((n, N), complex)
        if noise:
            z = (rng.standard_normal((n, N)) + 1j * rng.standard_normal((n, N))) / np.sqrt(2)
            X += np.fft.fftshift(np.fft.fft(z * w[:, None], axis=0), axes=0)
        # emitters whose samples (ramps included) reach this frame
        for j in np.flatnonzero((e.k0 - 2 <= k) & (e.k1 + 2 > k)):
            if j not in wav:
                r = e.iloc[j]
                wav[j] = waveform(cfg, r.bw, r.fc, r.t0, r.t1, rng)
            ns, x = wav[j]
            lo, hi = max(s0, ns), min(s1, ns + len(x))
            if hi <= lo:
                continue
            seg = np.zeros(n, complex)
            seg[lo - s0:hi - s0] = x[lo - ns:hi - ns]
            S = np.fft.fftshift(np.fft.fft(seg * w))
            X += S[:, None] * U[j]
        for j in [j for j in wav if e.k1.iloc[j] + 2 <= k]:
            del wav[j]                                              # done with it
        yield k, X


def expected_power(scene: Scene, j: int, n_real: int = 16, rng: np.random.Generator | None = None, margin: int = 2):
    """E|S_j[k, f]|^2 for emitter j alone, by averaging n_real independent renderings of its waveform (no
    noise): its expected power per frame and bin through the receiver's FFT, roll-off, filter skirts, window
    spill and partial frames included. Returns (k_lo, P) with P (n_frames_j, n_fft) for frames
    k_lo .. k_lo + n_frames_j - 1. The array response is u_j(f) (signatures), so emitter j's contribution
    to the expected covariance at (k, f) is P[k, f] u_j(f) u_j(f)^H, exactly, multipath included."""
    rng = np.random.default_rng() if rng is None else rng
    cfg, e = scene.cfg, scene.emitters
    one = Scene(cfg, e.iloc[[j]].reset_index(drop=True), [scene.paths[j]])
    k_lo = max(0, int(e.k0.iloc[j]) - margin)
    k_hi = min(cfg.n_frames, int(e.k1.iloc[j]) + margin)
    P = np.zeros((k_hi - k_lo, cfg.n_fft))
    # render the scalar waveform's FFT: a one-path emitter at broadside with unit amplitude, element 0
    flat = dict(phi=np.zeros(1), eps=np.zeros(1), tau=np.zeros(1), alpha=np.ones(1, complex), pw=np.ones(1))
    one_flat = Scene(cfg, one.emitters, [flat])
    for _ in range(n_real):
        for k, X in render(one_flat, rng, (k_lo, k_hi), noise=False):
            P[k - k_lo] += np.abs(X[:, 0]) ** 2
    return k_lo, P / n_real


def power_map(scene: Scene, rng: np.random.Generator) -> np.ndarray:
    """Per-element power in each (frame, bin) of the rendered data (noise included): (n_frames, n_fft)."""
    P = np.zeros((scene.cfg.n_frames, scene.cfg.n_fft))
    for k, X in render(scene, rng):
        P[k] = np.mean(np.abs(X) ** 2, axis=1)
    return P


# ------------------------------------------------------------------------------------------- summaries
def summary(scene: Scene) -> dict:
    g = inr_grid(scene)
    e = scene.emitters
    occ = (e.k0.values[:, None] <= np.arange(scene.cfg.n_frames)) & (e.k1.values[:, None] > np.arange(scene.cfg.n_frames))
    return dict(
        emitters=len(e), occupied_tiles=float((g > 0).mean()),
        active_at_once_mean=float(occ.sum(0).mean()),
        duration_ms_median=float(((e.t1 - e.t0) * 1e3).median()),
        bw_mhz_median=float(e.bw.median() / 1e6),
        inr_db_pct_10_50_90=np.percentile(e.inr_db, [10, 50, 90]).round(1).tolist(),
        multipath_emitters=int((e.n_paths > 1).sum()),
    )


def plot_scene(scene: Scene, fn: str | Path | None = None, title: str | None = None, P: np.ndarray | None = None):
    """Two panels: the rendered data's per-element power per tile (dB, noise included) if P is given (else
    the nominal INR), and each emitter's nominal band and interval coloured by its azimuth."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    cfg, e = scene.cfg, scene.emitters
    ext = [-cfg.fs / 2e6, cfg.fs / 2e6, cfg.tmax * 1e3, 0]
    fig, ax = plt.subplots(1, 2, figsize=(12, 6), sharey=True, constrained_layout=True)
    if P is not None:
        im = ax[0].imshow(10 * np.log10(P), aspect="auto", extent=ext, cmap="viridis", vmin=-5, vmax=40,
                          interpolation="nearest")
        ax[0].set_title(f"Received power ({cfg.window} window, noise at 0 dB)")
        fig.colorbar(im, ax=ax[0], label="power per element and bin (dB)")
    else:
        g = inr_grid(scene)
        gdb = np.where(g > 0, 10 * np.log10(np.maximum(g, 1e-12)), np.nan)
        im = ax[0].imshow(gdb, aspect="auto", extent=ext, cmap="viridis", vmin=-10, vmax=40, interpolation="nearest")
        ax[0].set_facecolor("#f2f2f2")
        ax[0].set_title("Nominal interference power")
        fig.colorbar(im, ax=ax[0], label="INR per element (dB)")
    ax[0].set_xlabel("frequency (MHz)")
    ax[0].set_ylabel("time (ms)")

    cmap = plt.get_cmap("coolwarm")
    for r in e.sort_values("inr_db").itertuples():
        x0, wd = (r.fc - r.bw / 2) / 1e6, r.bw / 1e6
        c = cmap((r.az + 90) / 180)
        a = float(np.clip((r.inr_db + 10) / 40, 0.35, 0.95))
        ax[1].add_patch(Rectangle((x0, r.t0 * 1e3), wd, (r.t1 - r.t0) * 1e3, facecolor=c, edgecolor="k", lw=0.4, alpha=a))
        if wd > 1.5 and (r.t1 - r.t0) * 1e3 > 1.5:
            ax[1].text(x0 + wd / 2, (r.t0 + r.t1) / 2 * 1e3, f"{r.az:+.0f}°\n{r.inr_db:.0f} dB",
                       ha="center", va="center", fontsize=7)
    ax[1].set_xlim(ext[0], ext[1])
    ax[1].set_ylim(ext[2], ext[3])
    ax[1].set_xlabel("frequency (MHz)")
    ax[1].set_title("Emitters (nominal): azimuth of the strongest path, INR")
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
    args = sys.argv[1:]
    seed = int(next((a for a in args if not a.startswith("--")), 1))
    win = next((a.split("=")[1] for a in args if a.startswith("--window=")), "rect")
    sc = gen_scene(SceneConfig(window=win), np.random.default_rng(seed))
    print(summary(sc))
    P = power_map(sc, np.random.default_rng(seed + 1000))
    out = Path(__file__).with_name("tfscene.png")
    plot_scene(sc, out, P=P)
    print("wrote", out)
