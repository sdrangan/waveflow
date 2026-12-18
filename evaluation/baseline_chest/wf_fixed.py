#!/usr/bin/env python3
"""Bit-true model of the profile-aware Wiener FIR, with taps loaded by the host.

Split of work
  Host (firmware, per UE profile & SNR bin, off the slot-critical path):
      build_tap_ram(pdp, σ²) -> tap RAM image: N_SETS tap sets × L complex taps,
      plus a per-output descriptor (window start pilot, tap-set id).
  Hardware (per RE, streaming):
      Ĥ(k) = Σ_{i<L} T[set_k, i] · Ĥ_LS[start_k + i]      complex taps, no folding

Fixed point
  Ĥ_LS in:  IQ_BITS signed, scale 2^(IQ_BITS-4) (4 bits headroom)
  taps:     COEF_BITS signed, COEF_INT integer bits (incl. sign)
  acc:      full precision; output rounded back to IQ_BITS
Sweeps coefficient and input word lengths and reports the SNDR loss (course metric)
on the Sionna environments, relative to float.

Run:  . .venv/bin/activate && python wf_fixed.py
"""
import numpy as np
from sionna.phy.channel.tr38901 import TDL

import dmrs_kernel_model as m
m.PRG_PRB = m.N_PRB
import sionna_envs as se
from wiener_compare import corr

L = 37


# ------------------------------------------------------------------ host side
def build_tap_ram(delays, powers, nv, L=L, nsc=None, step=None):
    nsc = nsc or m.NSC; step = step or m.PILOT_STEP
    pilots = np.arange(0, nsc, step)
    sets, key2id, start, tid = [], {}, np.zeros(nsc, int), np.zeros(nsc, int)
    for k in range(nsc):
        idx = np.sort(np.argsort(np.abs(pilots - k), kind="stable")[:L])
        key = k - pilots[idx[0]]
        if key not in key2id:
            p = pilots[idx] - pilots[idx[0]]
            Rpp = corr(p[:, None] - p[None, :], delays, powers)
            r = corr(key - p, delays, powers)
            w = np.linalg.solve((Rpp + nv * np.eye(L)).T, r)
            key2id[key] = len(sets); sets.append(w)
        start[k], tid[k] = idx[0], key2id[key]
    return np.array(sets), start, tid


def quantize_taps(T, bits, int_bits):
    frac = bits - int_bits
    lim = 2 ** (bits - 1) - 1
    q = lambda v: np.clip(np.round(v * 2 ** frac), -lim - 1, lim)
    return (q(T.real) + 1j * q(T.imag)), frac


# -------------------------------------------------------------- hardware side
def fir(h_ls, T, start, tid, coef_bits=None, coef_int=2, iq_bits=None):
    if coef_bits is None:                       # float reference
        return np.array([T[t] @ h_ls[s:s + L] for s, t in zip(start, tid)])
    sc = 2 ** (iq_bits - 4); lim = 2 ** (iq_bits - 1) - 1
    qi = lambda v: np.clip(np.round(v * sc), -lim - 1, lim)
    x = qi(h_ls.real) + 1j * qi(h_ls.imag)                     # integer I/Q
    Tq, frac = quantize_taps(T, coef_bits, coef_int)
    acc = np.array([Tq[t] @ x[s:s + L] for s, t in zip(start, tid)])   # exact integer
    y = np.round(acc.real / 2 ** frac) + 1j * np.round(acc.imag / 2 ** frac)
    y = np.clip(y.real, -lim - 1, lim) + 1j * np.clip(y.imag, -lim - 1, lim)
    return y / sc


def main(snrs=(10, 30), trials=30, seed=11):
    rng = np.random.default_rng(seed)
    pilots = np.arange(0, m.NSC, m.PILOT_STEP)
    dat = np.setdiff1d(np.arange(m.NSC), pilots)
    configs = [("float", None, None)] + [(f"c{c}/i16", c, 16) for c in (10, 12, 14, 16, 18)] \
        + [(f"c16/i{i}", 16, i) for i in (12, 14)]
    print(f"Wiener FIR L={L}, host-supplied PDP, {m.N_PRB} PRB, 30 kHz. Course-metric loss in "
          f"dB; columns = coef bits / input bits (coef has 2 integer bits).\n")
    print(f"{'env':<20}{'SNR':>4} " + " ".join(f"{n:>8}" for n, *_ in configs) + "   max|tap|  sets")
    for e, (name, prof, ds, v) in enumerate(se.ENVIRONMENTS):
        H = se.sionna_draw(prof, ds, v, trials, seed + e)
        tdl = TDL(model=prof, delay_spread=ds, carrier_frequency=se.FC, device="cpu")
        d = tdl.delays.numpy().astype(float) + se.TIMING_OFFSET
        p = tdl.mean_powers.numpy().astype(float); p /= p.sum()
        for snr in snrs:
            nv = 10 ** (-snr / 10)
            T, start, tid = build_tap_ram(d, p, nv)
            C = {n: 0.0 for n, *_ in configs}; sig = 0.0
            for h in H:
                h_ls = h[pilots] + np.sqrt(nv / 2) * (rng.standard_normal(len(pilots))
                                                      + 1j * rng.standard_normal(len(pilots)))
                x = (rng.choice([-1, 1], m.NSC) + 1j * rng.choice([-1, 1], m.NSC)) / np.sqrt(2)
                y = h * x + np.sqrt(nv / 2) * (rng.standard_normal(m.NSC) + 1j * rng.standard_normal(m.NSC))
                sig += np.sum(np.abs(h[dat] * x[dat]) ** 2)
                for n, cb, ib in configs:
                    he = fir(h_ls, T, start, tid, cb, 2, ib)
                    C[n] += np.sum(np.abs(y[dat] - he[dat] * x[dat]) ** 2)
            loss = {n: snr - 10 * np.log10(sig / C[n]) for n in C}
            mx = max(np.abs(T.real).max(), np.abs(T.imag).max())
            print(f"{name:<20}{snr:>4} " + " ".join(f"{loss[n]:>8.2f}" for n, *_ in configs)
                  + f"   {mx:7.3f}  {len(T):>4}")


if __name__ == "__main__":
    main()
