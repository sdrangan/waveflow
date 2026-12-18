#!/usr/bin/env python3
"""Reproduce the Unit 7 kernel-regression SNDR demo (wirelesscomm/unit07_chanest,
demoKernelEstSoln) in numpy, then put our estimator and the Sionna TDL channels on the
same metric.

Course SNDR (received domain, data REs only):
    SNDR = E|h x|^2 / E|y - hhat x|^2
so the loss vs SNR is ~ 10 log10(1 + MSE/sigma^2).

Run:  . .venv/bin/activate && python compare_course.py
"""
import numpy as np
import dmrs_kernel_model as m

SNRS = (-5, 0, 5, 10, 15, 20, 30, 40)


# ---------------------------------------------------------- course model, ported
def rand_chan(rng, nsc, dlymean, scs, npaths=20):
    dly = rng.exponential(dlymean, npaths)
    f = scs * np.arange(nsc)
    ph = 2 * np.pi * np.outer(f, dly) + rng.uniform(0, 2 * np.pi, npaths)
    return np.exp(1j * ph).sum(1) / np.sqrt(npaths)


def kernel_reg(ind, h_raw, nsc, ln, sig):
    """Port of kernelReg.m: zero-padded Gaussian filter normalized by the filtered indicator."""
    w = np.exp(-0.5 * np.arange(-ln, ln + 1) ** 2 / sig ** 2)
    y = np.zeros(nsc, complex); y0 = np.zeros(nsc)
    y[ind] = h_raw; y0[ind] = 1
    return np.convolve(y, w, "same") / np.maximum(1e-8, np.convolve(y0, w, "same"))


def course_sndr(rng, est_fns, nsc=624, scs=15e3, dlymean=200e-9, rs_spacing=2, trials=100):
    rs = np.arange(0, nsc, rs_spacing)
    dat = np.setdiff1d(np.arange(nsc), rs)
    out = {k: [] for k in est_fns}
    for snr in SNRS:
        nv = 10 ** (-snr / 10)
        sig_e = 0.0; noise = {k: 0.0 for k in est_fns}
        for _ in range(trials):
            x = (rng.choice([-1, 1], nsc) + 1j * rng.choice([-1, 1], nsc)) / np.sqrt(2)
            h = rand_chan(rng, nsc, dlymean, scs)
            y = h * x + np.sqrt(nv / 2) * (rng.standard_normal(nsc) + 1j * rng.standard_normal(nsc))
            h_raw = y[rs] / x[rs]
            sig_e += np.mean(np.abs(h[dat] * x[dat]) ** 2)
            for k, f in est_fns.items():
                hh = f(rs, h_raw, nsc)
                noise[k] += np.mean(np.abs(y[dat] - hh[dat] * x[dat]) ** 2)
        for k in est_fns:
            out[k].append(10 * np.log10(sig_e / noise[k]))
    return out


def ours(sigma_pilots, derotate, L):
    def f(rs, h_raw, nsc):
        m.NSC, m.PRG_PRB, m.L_TAPS = nsc, nsc // 12, L        # wideband: no PRG resets
        return m.estimate(h_raw, rs, sigma_pilots, derotate=derotate)
    return f


def main():
    rng = np.random.default_rng(3)
    print("Part 1: course setup (15 kHz SCS, 52 RB, comb-2 RS, 20-path exp. channel, "
          "mean delay 200 ns, 100 trials)")
    print("SNDR in dB on data REs; loss = SNR - SNDR\n")
    fns = {
        "course kernelReg σ=7sc": lambda rs, hr, nsc: kernel_reg(rs, hr, nsc, 21, 7.0),
        "ours σ=3.5p, no derot":  ours(3.5, False, 21),
        "ours σ=3.5p, derot":     ours(3.5, True, 21),
    }
    res = course_sndr(rng, fns)
    hdr = f"{'SNR':>5} " + " ".join(f"{k:>24}" for k in fns)
    print(hdr)
    for i, snr in enumerate(SNRS):
        print(f"{snr:>5} " + " ".join(f"{res[k][i]:>12.2f} (−{snr - res[k][i]:4.2f})" for k in fns))
    print("\nReference values printed in demoKernelEstSoln.pdf p.9-10: "
          "SNR −5.00→−5.31, 0.26→−0.36, 5.53→4.82, 10.79→10.14, 21.32→20.44, 31.84→26.07, "
          "≈27.7 dB ceiling at 40+ dB.")


if __name__ == "__main__":
    main()
