#!/usr/bin/env python3
"""Sliding-window Wiener FIR driven by an ESTIMATED power-delay profile (PDP).

Hardware view: the same folded/polyphase FIR + ROM datapath as the Gaussian design, but
the taps are Wiener rows  w_k = r_kp (R_pp + σ² I)^-1  over the L nearest pilots.
Interior rows are shift-invariant (one tap set per phase); edges get their own sets.

PDP estimator (slow loop, e.g. firmware, updated over K slots):
    P(τ_n) = mean_k |IDFT_N( hann · Ĥ_LS,k )|²   over K training slots
    subtract the noise floor (25th percentile of bins), keep bins > 2× floor, normalize.

Compares, wideband (no PRG resets), σ² known:
    Gauss    best-σ Gaussian kernel with derotation
    WF-g L   Wiener FIR, genie PDP, L taps
    WF-e L   Wiener FIR, estimated PDP, L taps
    W-wb     full wideband Wiener, genie PDP (bound)
Run:  . .venv/bin/activate && python wiener_fir.py
"""
import numpy as np
from sionna.phy.channel.tr38901 import TDL

import dmrs_kernel_model as m
m.PRG_PRB = m.N_PRB                       # wideband for every estimator here
import sionna_envs as se
from wiener_compare import corr

K_TRAIN = 20          # slots averaged by the PDP estimator
N_IDFT = 1024
L_LIST = (21, 37)


def estimate_pdp(h_ls_train, nv):
    """h_ls_train: [K, n_pilots]. Returns (delays [s], powers) on the IDFT grid."""
    n_p = h_ls_train.shape[1]
    win = np.hanning(n_p)
    g = np.fft.ifft(h_ls_train * win, N_IDFT, axis=1) * N_IDFT / win.sum()
    P = np.mean(np.abs(g) ** 2, axis=0)
    n = np.arange(N_IDFT); n = np.where(n < N_IDFT // 2, n, n - N_IDFT)
    tau = n / (N_IDFT * m.PILOT_STEP * m.SCS)
    floor = np.percentile(P, 25)                 # channel occupies few of the 1024 bins
    p = np.where(P > 2 * floor, P - floor, 0.0)
    keep = p > 0
    return tau[keep], p[keep] / p[keep].sum()


def wiener_fir(delays, powers, nv, L):
    """Return a function h_ls -> Ĥ on all subcarriers using L-nearest-pilot Wiener rows."""
    pilots = np.arange(0, m.NSC, m.PILOT_STEP)
    rows, cache = [], {}
    for k in range(m.NSC):
        idx = np.sort(np.argsort(np.abs(pilots - k), kind="stable")[:L])
        key = (k - pilots[idx[0]], len(idx))          # offset of k inside its window
        if key not in cache:
            p = pilots[idx] - pilots[idx[0]]
            Rpp = corr(p[:, None] - p[None, :], delays, powers)
            r = corr(key[0] - p, delays, powers)
            cache[key] = np.linalg.solve((Rpp + nv * np.eye(len(p))).T, r)
        rows.append((idx, cache[key]))
    def f(h_ls):
        return np.array([w @ h_ls[i] for i, w in rows])
    f.n_tapsets = len(cache)
    return f


def main(snrs=(0, 10, 20, 30), trials=40, seed=7):
    rng = np.random.default_rng(seed)
    pilots = np.arange(0, m.NSC, m.PILOT_STEP)
    dat = np.setdiff1d(np.arange(m.NSC), pilots)
    names = ["Gauss"] + [f"WF-g{L}" for L in L_LIST] + [f"WF-e{L}" for L in L_LIST] + ["W-wb"]
    print(f"Sionna TDL, {m.N_PRB} PRB wideband, 30 kHz, timing offset "
          f"{se.TIMING_OFFSET * 1e9:.0f} ns, {trials} test drops, PDP from {K_TRAIN} separate "
          f"training slots. Course-metric loss in dB (target < 0.25); MMSE-ρ² loss in brackets.\n")
    for e, (name, prof, ds, v) in enumerate(se.ENVIRONMENTS):
        H = se.sionna_draw(prof, ds, v, trials, seed + e)
        Htr = se.sionna_draw(prof, ds, v, K_TRAIN, 1000 + seed + e)
        tdl = TDL(model=prof, delay_spread=ds, carrier_frequency=se.FC, device="cpu")
        d_true = tdl.delays.numpy().astype(float) + se.TIMING_OFFSET
        p_true = tdl.mean_powers.numpy().astype(float); p_true /= p_true.sum()
        print(f"{name}: TDL-{prof}, DS {ds * 1e9:.0f} ns, {v / se.KMH:.0f} km/h")
        print(f"{'SNR':>5} " + " ".join(f"{n:>13}" for n in names))
        for snr in snrs:
            nv = 10 ** (-snr / 10)
            noise = lambda n: np.sqrt(nv / 2) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
            d_est, p_est = estimate_pdp(Htr[:, pilots] + noise((K_TRAIN, len(pilots))).reshape(K_TRAIN, -1), nv)
            ests = {}
            for L in L_LIST:
                ests[f"WF-g{L}"] = wiener_fir(d_true, p_true, nv, L)
                ests[f"WF-e{L}"] = wiener_fir(d_est, p_est, nv, L)
            k = np.arange(m.NSC)
            Rpp = corr(pilots[:, None] - pilots[None, :], d_true, p_true)
            Rkp = corr(k[:, None] - pilots[None, :], d_true, p_true)
            Wwb = Rkp @ np.linalg.inv(Rpp + nv * np.eye(len(pilots)))
            ests["W-wb"] = lambda h_ls: Wwb @ h_ls
            for s in m.SIGMA_BANKS:
                ests[s] = (lambda s: lambda h_ls: m.estimate(h_ls, pilots, s))(s)
            ideal = se.SNDR(); A = {n: se.SNDR() for n in ests}; C = {n: 0.0 for n in ests}; sig = 0.0
            for h in H:
                h_ls = h[pilots] + noise(len(pilots))
                x = (rng.choice([-1, 1], m.NSC) + 1j * rng.choice([-1, 1], m.NSC)) / np.sqrt(2)
                y = h * x + noise(m.NSC)
                ideal.add(h, x, y, nv); sig += np.sum(np.abs(h[dat] * x[dat]) ** 2)
                for n, f in ests.items():
                    he = f(h_ls)
                    A[n].add(he, x, y, nv)
                    C[n] += np.sum(np.abs(y[dat] - he[dat] * x[dat]) ** 2)
            la = lambda n: ideal.db() - A[n].db()
            lc = lambda n: snr - 10 * np.log10(sig / C[n])
            gs = min(m.SIGMA_BANKS, key=lc)
            vals = [(lc(gs), la(gs))] + [(lc(n), la(n)) for n in names[1:]]
            print(f"{snr:>5} " + " ".join(f"{c:>6.2f} ({a:4.2f})" for c, a in vals))
        print(f"      Wiener-FIR tap sets per (PDP, SNR): L=21 → "
              f"{ests['WF-e21'].n_tapsets}, L=37 → {ests['WF-e37'].n_tapsets}\n")


if __name__ == "__main__":
    main()
