#!/usr/bin/env python3
"""Profile-aware Wiener (LMMSE) channel estimator vs the Gaussian kernel, on Sionna TDL.

Wiener per PRG:  Ĥ = R_kp (R_pp + σ² I)^-1 Ĥ_LS,   R(Δk) = Σ_l p_l e^{-j2π Δk Δf (τ_l + T0)}
  * profile-aware: the TDL tap delays/powers (scaled by the delay spread) and the timing
    offset T0 are known, i.e. a genie PDP — the upper bound for a linear estimator.
  * robust: uniform PDP over [0, T_CP] — needs no profile knowledge.
  * profile-aware wideband: same, but ignores PRG boundaries (bound for wideband precoding).
σ² is known in all cases. Metrics as in sionna_envs.py.

Run:  . .venv/bin/activate && python wiener_compare.py
"""
import numpy as np
from sionna.phy.channel.tr38901 import TDL

import dmrs_kernel_model as m
import sionna_envs as se

T_CP = 144 / 2048 / m.SCS          # normal CP, ~2.34 µs at 30 kHz


def corr(dk, delays, powers):
    """R(Δk) for delay-domain profile (delays [s], powers)."""
    return np.exp(-2j * np.pi * np.multiply.outer(dk, delays) * m.SCS) @ powers


def wiener_blocks(delays, powers, nv, prg_sc):
    """Wiener matrices for a full PRG and the partial last one, keyed by PRG size."""
    out = {}
    sizes = {prg_sc, m.NSC % prg_sc or prg_sc}
    for n in sizes:
        k = np.arange(n); p = k[::m.PILOT_STEP]
        Rpp = corr(p[:, None] - p[None, :], delays, powers)
        Rkp = corr(k[:, None] - p[None, :], delays, powers)
        out[n] = Rkp @ np.linalg.inv(Rpp + nv * np.eye(len(p)))
    return out


def apply_blocks(W, h_ls, prg_sc):
    out = np.zeros(m.NSC, complex)
    pil_per = prg_sc // m.PILOT_STEP
    for i, s in enumerate(range(0, m.NSC, prg_sc)):
        n = min(prg_sc, m.NSC - s)
        out[s:s + n] = W[n] @ h_ls[i * pil_per: i * pil_per + n // m.PILOT_STEP]
    return out


def main(snrs=(0, 10, 20, 30), trials=40, seed=7):
    rng = np.random.default_rng(seed)
    pilots = np.arange(0, m.NSC, m.PILOT_STEP)
    dat = np.setdiff1d(np.arange(m.NSC), pilots)
    prg = 12 * m.PRG_PRB
    print(f"Sionna TDL @ 3.5 GHz, {m.N_PRB} PRB, 30 kHz, PRG {m.PRG_PRB} PRB, "
          f"timing offset {se.TIMING_OFFSET * 1e9:.0f} ns, {trials} drops. Loss in dB "
          f"(target < 0.25).\n  A = MMSE-ρ² post-equalizer metric, C = course metric.\n")
    names = ("Gauss", "W-unif", "W-prof", "W-prof-wb")
    for e, (name, prof, ds, v) in enumerate(se.ENVIRONMENTS):
        H = se.sionna_draw(prof, ds, v, trials, seed + e)
        tdl = TDL(model=prof, delay_spread=ds, carrier_frequency=se.FC, device="cpu")
        d_true = tdl.delays.numpy().astype(float) + se.TIMING_OFFSET
        p_true = tdl.mean_powers.numpy().astype(float); p_true /= p_true.sum()
        d_unif = np.linspace(0, T_CP, 64); p_unif = np.full(64, 1 / 64)
        print(f"{name}: TDL-{prof}, DS {ds * 1e9:.0f} ns, {v / se.KMH:.0f} km/h")
        print(f"{'SNR':>5} " + " ".join(f"{'A:' + n:>11}" for n in names) + "  |"
              + " ".join(f"{'C:' + n:>11}" for n in names))
        for snr in snrs:
            nv = 10 ** (-snr / 10)
            Wu = wiener_blocks(d_unif, p_unif, nv, prg)
            Wp = wiener_blocks(d_true, p_true, nv, prg)
            Wwb = wiener_blocks(d_true, p_true, nv, m.NSC)
            ideal = se.SNDR()
            A = {k: se.SNDR() for k in ("Wu", "Wp", "Wwb", *m.SIGMA_BANKS)}
            C = {k: 0.0 for k in ("sig", "Wu", "Wp", "Wwb", *m.SIGMA_BANKS)}
            for h in H:
                h_ls = h[pilots] + np.sqrt(nv / 2) * (rng.standard_normal(len(pilots))
                                                      + 1j * rng.standard_normal(len(pilots)))
                x = (rng.choice([-1, 1], m.NSC) + 1j * rng.choice([-1, 1], m.NSC)) / np.sqrt(2)
                y = h * x + np.sqrt(nv / 2) * (rng.standard_normal(m.NSC)
                                               + 1j * rng.standard_normal(m.NSC))
                ideal.add(h, x, y, nv)
                C["sig"] += np.sum(np.abs(h[dat] * x[dat]) ** 2)
                ests = {"Wu": apply_blocks(Wu, h_ls, prg), "Wp": apply_blocks(Wp, h_ls, prg),
                        "Wwb": Wwb[m.NSC] @ h_ls}
                for s in m.SIGMA_BANKS:
                    ests[s] = m.estimate(h_ls, pilots, s)
                for k, he in ests.items():
                    A[k].add(he, x, y, nv)
                    C[k] += np.sum(np.abs(y[dat] - he[dat] * x[dat]) ** 2)
            la = lambda k: ideal.db() - A[k].db()
            lc = lambda k: snr - 10 * np.log10(C["sig"] / C[k])
            ga = min(la(s) for s in m.SIGMA_BANKS); gc = min(lc(s) for s in m.SIGMA_BANKS)
            ra = (ga, la("Wu"), la("Wp"), la("Wwb")); rc = (gc, lc("Wu"), lc("Wp"), lc("Wwb"))
            print(f"{snr:>5} " + " ".join(f"{v:>11.2f}" for v in ra) + "  |"
                  + " ".join(f"{v:>11.2f}" for v in rc))
        print()


if __name__ == "__main__":
    main()
