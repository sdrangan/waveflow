"""Checks of the time-domain waveforms of tfscene.render against their nominal parameters.

1. Noise alone: unit power per bin and element, for each window.
2. One emitter at a time (one path, broadside), rendered without noise and averaged over its frames: the
   power per bin inside the nominal band against the nominal INR, the roll-off at the edges, the leakage
   far from the band; for a narrow, a medium and a wide emitter, rectangular and Hann windows.
3. A short burst: the power per frame against the fraction of each frame the nominal interval covers.

    python studies/aoa_wideband/checks/tfscene_check.py        # prints, and writes tfscene_check.png
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tfscene as ts  # noqa: E402


def one_emitter(cfg, bw, fc, t0, t1, inr_db):
    """A scene with one emitter, one path from broadside, per-element INR inr_db inside its band."""
    pw = 10 ** (inr_db / 10)
    df, n = cfg.df, cfg.n_fft
    fl, fh = (fc - bw / 2) / df + n / 2, (fc + bw / 2) / df + n / 2
    row = dict(t0=t0, t1=t1, fc=fc, bw=bw, fl=fl, fh=fh, dof=bw * (t1 - t0),
               k0=int(np.floor(t0 / cfg.t_frame)), k1=int(np.ceil(t1 / cfg.t_frame)),
               f0=int(np.floor(fl)), f1=int(np.ceil(fh)), pos=0, pt_dbm=0.0, n_paths=1,
               inr_db=inr_db, az=0.0, el=0.0)
    paths = [dict(phi=np.array([0.0]), eps=np.array([0.0]), tau=np.array([0.0]),
                  alpha=np.array([np.sqrt(pw) + 0j]), pw=np.array([pw]))]
    return ts.Scene(cfg, pd.DataFrame([row]), paths)


def mean_psd(sc, rng):
    """Per-element power per bin, averaged over the frames fully inside the nominal interval."""
    e = sc.emitters.iloc[0]
    k_lo = int(np.ceil(e.t0 / sc.cfg.t_frame)) + 1
    k_hi = int(np.floor(e.t1 / sc.cfg.t_frame)) - 1
    P = np.zeros(sc.cfg.n_fft)
    for k, X in ts.render(sc, rng, (k_lo, k_hi), noise=False):
        P += np.mean(np.abs(X) ** 2, axis=1)
    return P / (k_hi - k_lo)


if __name__ == "__main__":
    import matplotlib.pyplot as plt
    rng = np.random.default_rng(0)

    print("1. noise alone: mean power per bin and element")
    for win in ("rect", "hann"):
        cfg = ts.SceneConfig(window=win, tmax=200 * 256 / 30.72e6)
        sc = ts.Scene(cfg, pd.DataFrame(columns=["k0", "k1", "f0", "f1"]), [])
        p = np.mean([np.mean(np.abs(X) ** 2) for _, X in ts.render(sc, rng)])
        print(f"   {win}: {p:.3f}")

    print("2. one emitter, 30 dB, broadside: inside the band (mean, dB vs nominal), at 1/2/5/20 bins outside")
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.5), sharey=True, constrained_layout=True)
    rows = []
    for i, (bw, fc) in enumerate([(150e3, 1.03e6), (1.2e6, -2.07e6), (10.3e6, 3.11e6)]):
        for win, sty in (("rect", "-"), ("hann", "--")):
            cfg = ts.SceneConfig(window=win, tmax=6e-3)
            sc = one_emitter(cfg, bw, fc, 0.5e-3, 5.5e-3, 30.0)
            P = mean_psd(sc, rng)
            e = sc.emitters.iloc[0]
            f = np.arange(cfg.n_fft)
            inside = (f >= np.ceil(e.fl)) & (f + 1 <= np.floor(e.fh))
            outside = lambda d: np.mean([P[int(np.floor(e.fl)) - d], P[int(np.ceil(e.fh)) - 1 + d]])
            rows.append(dict(bw_khz=bw / 1e3, window=win, bins=round(e.fh - e.fl, 1),
                             inside_db=10 * np.log10(P[inside].mean() / 1000) if inside.any() else np.nan,
                             **{f"out_{d}_db": 10 * np.log10(outside(d) + 1e-12) for d in (1, 2, 5, 20)}))
            fmhz = (f - cfg.n_fft / 2 + 0.5) * cfg.df / 1e6
            ax[i].plot(fmhz, 10 * np.log10(P + 1e-6), sty, label=f"{win} window")
        nom = np.zeros(cfg.n_fft)
        k, tc, fb, fcv = ts.coverage(sc, 0)
        nom[fb] = 1000 * fcv
        ax[i].step(fmhz, 10 * np.log10(nom + 1e-6), "k:", where="mid", label="nominal")
        ax[i].set_xlim(fc / 1e6 - max(3 * bw, 2e6) / 1e6, fc / 1e6 + max(3 * bw, 2e6) / 1e6)
        ax[i].set_ylim(-50, 40)
        ax[i].set_title(f"B = {bw / 1e6:.2f} MHz")
        ax[i].set_xlabel("frequency (MHz)")
        ax[i].grid(alpha=0.3)
    ax[0].set_ylabel("power per element and bin (dB re noise)")
    ax[0].legend()
    print(pd.DataFrame(rows).round(1).to_string(index=False))

    print("3. a 100 us burst: power per frame (all bins of its band) / nominal, against the frame's coverage")
    cfg = ts.SceneConfig(window="rect", tmax=40 * 256 / 30.72e6)
    sc = one_emitter(cfg, 2e6, 0.0, 10.3 * cfg.t_frame, 22.6 * cfg.t_frame, 20.0)
    e = sc.emitters.iloc[0]
    band = slice(int(np.ceil(e.fl)), int(np.floor(e.fh)))
    for k, X in ts.render(sc, rng, (8, 26), noise=False):
        cov = ts._overlap(k * cfg.t_frame, (k + 1) * cfg.t_frame, e.t0, e.t1) / cfg.t_frame
        print(f"   frame {k}: coverage {cov:.2f}  measured {np.mean(np.abs(X[band]) ** 2) / 100:.2f}")
    out = Path(__file__).with_name("tfscene_check.png")
    fig.savefig(out, dpi=120)
    print("wrote", out)
