"""Spatial separation with oracle directions, one frame at a time (no averaging), on time-domain waveforms.

Per frame, A (16 x k) holds the steering vectors of every path of the emitters active in that frame (the
oracle: true directions, at most 14, strongest first). G = (A^H A + eps I)^-1 A^H maps the frame Y (16 x n_fft)
to path coefficients Z = G Y; under noise alone z_i ~ CN(0, (G G^H)_ii), so x_i = |z_i|^2 / (G G^H)_ii is
Exp(1), and Exp(1 + P_i / (G G^H)_ii) when path i carries per-element power P_i. The per-bin, per-frame
estimate of path i's power is the clipped subtraction P_i_hat = max(|z_i|^2 - (G G^H)_ii, 0) -- one sample,
no averaging.

    python studies/aoa_wideband/checks/oracle_sep.py [seed] [--window=hann|rect]   # writes oracle_sep.png
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tfscene as ts  # noqa: E402

N = 16
K_MAX = 14
EPS = 1e-3


def separate(scene, seed, keep, per_bin=True, guard=2):
    """Run the oracle separation over the scene. Returns, for each emitter in `keep`, the per-frame per-bin
    clipped estimate of its strongest path's power (n_frames, n_fft) and x (the normalized statistic); the
    residual power per element (n_frames, n_fft); and the number of directions in A per frame and bin.
    per_bin: A holds, in each bin, only the paths of emitters whose nominal band (widened by `guard` bins)
    covers it; else every path of every emitter active anywhere in the frame (at most K_MAX)."""
    cfg, e = scene.cfg, scene.emitters
    est = {j: np.zeros((cfg.n_frames, cfg.n_fft)) for j in keep}
    xst = {j: np.zeros((cfg.n_frames, cfg.n_fft)) for j in keep}
    resid = np.zeros((cfg.n_frames, cfg.n_fft))
    nk = np.zeros((cfg.n_frames, cfg.n_fft), int)
    strongest = {j: int(np.argmax(scene.paths[j]["pw"])) for j in range(len(e))}
    steer = [ts.steering(p["phi"], p["eps"], cfg.n_h, cfg.n_v) for p in scene.paths]
    f = np.arange(cfg.n_fft)
    for k, X in ts.render(scene, np.random.default_rng(seed + 1000)):
        act = np.flatnonzero((e.k0 - 1 <= k) & (e.k1 + 1 > k))       # ramps included
        if per_bin:
            cover = {j: (f + 1 > e.fl.iloc[j] - guard) & (f < e.fh.iloc[j] + guard) for j in act}
            keys = [tuple(j for j in act if cover[j][ff]) for ff in f]
        else:
            keys = [tuple(act)] * cfg.n_fft
        groups = {}
        for ff, key in enumerate(keys):
            groups.setdefault(key, []).append(ff)
        Y = X.T                                                       # (16, n_fft)
        for key, fs in groups.items():
            fs = np.array(fs)
            cols = [(scene.paths[j]["pw"][i], j, i, steer[j][i]) for j in key for i in range(len(scene.paths[j]["pw"]))]
            cols = sorted(cols, key=lambda c: -c[0])[:K_MAX]
            nk[k, fs] = len(cols)
            if not cols:
                resid[k, fs] = np.mean(np.abs(Y[:, fs]) ** 2, axis=0)
                continue
            A = np.stack([c[3] for c in cols], 1)
            G = np.linalg.solve(A.conj().T @ A + EPS * np.eye(len(cols)), A.conj().T)
            D = np.real(np.einsum("ij,ij->i", G, G.conj()))           # (G G^H)_ii
            Z = G @ Y[:, fs]
            resid[k, fs] = np.mean(np.abs(Y[:, fs] - A @ Z) ** 2, axis=0) * N / max(N - len(cols), 1)
            for r, (_, j, i, _) in enumerate(cols):
                if j in est and i == strongest[j]:
                    est[j][k, fs] = np.maximum(np.abs(Z[r]) ** 2 - D[r], 0.0)
                    xst[j][k, fs] = np.abs(Z[r]) ** 2 / D[r]
    return est, xst, resid, nk


if __name__ == "__main__":
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    args = sys.argv[1:]
    seed = int(next((a for a in args if not a.startswith("--")), 1))
    win = next((a.split("=")[1] for a in args if a.startswith("--window=")), "hann")
    cfg = ts.SceneConfig(tmax=20e-3, window=win)
    sc = ts.gen_scene(cfg, np.random.default_rng(seed))
    e = sc.emitters
    # six emitters to look at: a spread of INR and bandwidth among those lasting at least 1 ms
    cand = e[(e.t1 - e.t0) > 1e-3].sort_values("inr_db")
    keep = list(cand.index[np.linspace(0, len(cand) - 1, 6).round().astype(int)])
    per_bin = "--whole-band" not in args
    est, xst, resid, nk = separate(sc, seed, keep, per_bin=per_bin)
    print(f"{len(e)} emitters; A {'per bin' if per_bin else 'whole band'}: directions per bin and frame "
          f"median {np.median(nk):.0f}, max {nk.max()}")

    fig, ax = plt.subplots(2, 3, figsize=(15, 9), constrained_layout=True)
    df = cfg.df / 1e6
    for a_, j in zip(ax.ravel(), keep):
        r = e.loc[j]
        pw = sc.paths[j]["pw"].max()
        f_lo, f_hi = max(0, int(r.fl) - 12), min(cfg.n_fft, int(np.ceil(r.fh)) + 12)
        k_lo = max(0, int(r.k0) - int(0.25 * (r.k1 - r.k0)) - 4)
        k_hi = min(cfg.n_frames, int(r.k1) + int(0.25 * (r.k1 - r.k0)) + 4)
        img = 10 * np.log10(est[j][k_lo:k_hi, f_lo:f_hi] / pw + 1e-6)
        ext = [(f_lo - cfg.n_fft / 2) * df, (f_hi - cfg.n_fft / 2) * df, k_hi * cfg.t_frame * 1e3, k_lo * cfg.t_frame * 1e3]
        im = a_.imshow(img, aspect="auto", extent=ext, cmap="viridis", vmin=-20, vmax=10, interpolation="nearest")
        a_.add_patch(Rectangle(((r.fc - r.bw / 2) / 1e6, r.t0 * 1e3), r.bw / 1e6, (r.t1 - r.t0) * 1e3,
                               fill=False, ec="w", lw=1.2, ls="--"))
        # other emitters overlapping the view, outlined in red
        for o in e.itertuples():
            if o.Index != j and o.fh > f_lo and o.fl < f_hi and o.k1 > k_lo and o.k0 < k_hi:
                a_.add_patch(Rectangle(((o.fc - o.bw / 2) / 1e6, o.t0 * 1e3), o.bw / 1e6, (o.t1 - o.t0) * 1e3,
                                       fill=False, ec="r", lw=0.8, ls=":"))
        a_.set_xlim(ext[0], ext[1])
        a_.set_ylim(ext[2], ext[3])
        a_.set_title(f"az {r.az:+.0f}°, path INR {10 * np.log10(pw):.0f} dB, B {r.bw / 1e6:.2f} MHz", fontsize=10)
        a_.set_xlabel("frequency (MHz)")
        a_.set_ylabel("time (ms)")
    fig.colorbar(im, ax=ax, label="clipped estimate / true path power (dB), one frame, one bin", shrink=0.6)
    fig.suptitle(f"Oracle directions ({'per bin' if per_bin else 'whole band'}), Z = G Y per frame, clipped |z|² - (GGᴴ)ᵢᵢ, no averaging ({win} window); "
                 "white: the emitter's nominal band and interval, red: other emitters")
    out = Path(__file__).with_name("oracle_sep.png" if per_bin else "oracle_sep_wholeband.png")
    fig.savefig(out, dpi=120)

    # inside vs outside the nominal tile, per emitter: the mean of x, and how often the estimate is 0
    print("emitter  az   pathINR  B(MHz)  | inside: mean x, mean est/true, frac 0 | outside (+-12 bins): mean x, frac 0")
    for j in keep:
        r = e.loc[j]
        pw = sc.paths[j]["pw"].max()
        kk, tc, ff, fcv = ts.coverage(sc, j)
        full_k = kk[tc > 0.99]
        full_f = ff[fcv > 0.99]
        ins = np.ix_(full_k, full_f)
        mask = np.zeros_like(est[j], bool)
        f_lo, f_hi = max(0, int(r.fl) - 12), min(cfg.n_fft, int(np.ceil(r.fh)) + 12)
        mask[np.ix_(full_k, np.arange(f_lo, f_hi))] = True
        mask[ins] = False
        print(f"{j:6d} {r.az:+5.0f} {10 * np.log10(pw):7.1f} {r.bw / 1e6:7.2f}  | "
              f"{xst[j][ins].mean():8.1f} {est[j][ins].mean() / pw:8.2f} {np.mean(est[j][ins] == 0):6.2f} | "
              f"{xst[j][mask].mean():8.2f} {np.mean(est[j][mask] == 0):6.2f}")
    print("wrote", out)
