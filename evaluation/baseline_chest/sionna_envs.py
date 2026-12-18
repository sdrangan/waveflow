#!/usr/bin/env python3
"""Evaluate the Gaussian-kernel DMRS estimator on 3GPP TR 38.901 TDL channels from Sionna.

Requires the virtualenv in .venv (sionna-no-rt 2.2.1, PyTorch backend):
    . .venv/bin/activate && python sionna_envs.py
Estimator, ROM and numerology come from dmrs_kernel_model.py.
"""
import numpy as np
import torch
from sionna.phy.channel.tr38901 import TDL
from sionna.phy.channel import cir_to_ofdm_channel, subcarrier_frequencies

import dmrs_kernel_model as m

FC = 3.5e9
TIMING_OFFSET = 150e-9     # residual timing error left by the receiver's sync
KMH = 1 / 3.6

# name, TDL profile, rms delay spread, UE speed
ENVIRONMENTS = [
    ("Indoor office",      "A", 30e-9,   3 * KMH),
    ("Urban micro, LOS",   "D", 100e-9,  3 * KMH),
    ("Urban micro, NLOS",  "B", 100e-9,  30 * KMH),
    ("Urban macro",        "C", 300e-9,  60 * KMH),
    ("Rural / long delay", "C", 1000e-9, 120 * KMH),
]


def sionna_draw(profile, ds, speed, batch, seed):
    torch.manual_seed(seed)
    tdl = TDL(model=profile, delay_spread=ds, carrier_frequency=FC,
              min_speed=speed, max_speed=speed, device="cpu")
    a, tau = tdl(batch_size=batch, num_time_steps=1, sampling_frequency=m.SCS)
    f = subcarrier_frequencies(m.NSC, m.SCS, device="cpu")
    h = cir_to_ofdm_channel(f, a, tau + TIMING_OFFSET, normalize=True)
    return h.reshape(batch, m.NSC).numpy().astype(complex)   # [batch, NSC]


class SNDR:
    """Accumulates rho^2 = |E[conj(xhat) x]|^2 / (E|x|^2 E|xhat|^2) over REs and drops,
    for the MMSE equalizer xhat = conj(g) y / (|g|^2 + sigma^2) built from channel g."""
    def __init__(self):
        self.c, self.xx, self.ee = 0j, 0.0, 0.0

    def add(self, g, x, y, nv):
        xh = np.conj(g) * y / (np.abs(g) ** 2 + nv)
        self.c += np.sum(np.conj(xh) * x)
        self.xx += np.sum(np.abs(x) ** 2)
        self.ee += np.sum(np.abs(xh) ** 2)

    def db(self):
        r2 = np.abs(self.c) ** 2 / (self.xx * self.ee)
        return 10 * np.log10(r2 / (1 - r2))


def run(snrs=(0, 10, 20, 30), trials=40, seed=7):
    rng = np.random.default_rng(seed)
    rom, info = m.gen_coef_rom()
    pilots = np.arange(0, m.NSC, m.PILOT_STEP)
    print(f"Sionna TDL @ {FC / 1e9:.1f} GHz, {m.N_PRB} PRB, {m.SCS / 1e3:.0f} kHz SCS, "
          f"timing offset {TIMING_OFFSET * 1e9:.0f} ns, {trials} drops/point.")
    print("SNDR after MMSE equalization: ideal (known h) in dB, then LOSS vs ideal in dB "
          "for each estimator. Target loss < 0.25 dB.\n"
          "Right of | : course-demo metric, loss = SNR - E|hx|^2/E|y-hhat x|^2 on data REs.\n")
    rows = []
    for e, (name, prof, ds, v) in enumerate(ENVIRONMENTS):
        H = sionna_draw(prof, ds, v, trials, seed + e)
        print(f"{name}: TDL-{prof}, DS {ds * 1e9:.0f} ns, {v / KMH:.0f} km/h")
        print(f"{'SNR':>5} {'ideal':>7} {'linear':>7} {'NW no-derot':>12} {'NW derot':>9} "
              f"{'best σ':>7} {'bit-true':>9} | {'C:lin':>7} {'C:NW':>7} {'σ':>6}")
        for snr in snrs:
            nv = 10 ** (-snr / 10)
            acc = {k: SNDR() for k in ("ideal", "lin", *m.SIGMA_BANKS)}
            dat = np.setdiff1d(np.arange(m.NSC), pilots)
            cs = {k: 0.0 for k in ("sig", "lin", *m.SIGMA_BANKS)}
            drops = []
            for h in H:
                n = np.sqrt(nv / 2) * (rng.standard_normal(len(pilots))
                                       + 1j * rng.standard_normal(len(pilots)))
                h_ls = h[pilots] + n
                x = (rng.choice([-1, 1], m.NSC) + 1j * rng.choice([-1, 1], m.NSC)) / np.sqrt(2)
                w = np.sqrt(nv / 2) * (rng.standard_normal(m.NSC) + 1j * rng.standard_normal(m.NSC))
                y = h * x + w
                drops.append((h_ls, x, y))
                acc["ideal"].add(h, x, y, nv)
                cs["sig"] += np.sum(np.abs(h[dat] * x[dat]) ** 2)
                hl = m.linear_interp(h_ls, pilots)
                acc["lin"].add(hl, x, y, nv)
                cs["lin"] += np.sum(np.abs(y[dat] - hl[dat] * x[dat]) ** 2)
                for s in m.SIGMA_BANKS:
                    he = m.estimate(h_ls, pilots, s)
                    acc[s].add(he, x, y, nv)
                    cs[s] += np.sum(np.abs(y[dat] - he[dat] * x[dat]) ** 2)
            best = max(m.SIGMA_BANKS, key=lambda s: acc[s].db())
            b = m.SIGMA_BANKS.index(best)
            nd, bt = SNDR(), SNDR()
            for h_ls, x, y in drops:
                nd.add(m.estimate(h_ls, pilots, best, derotate=False), x, y, nv)
                bt.add(m.estimate(h_ls, pilots, best, bit_true=True, rom=rom, bank=b), x, y, nv)
            ideal = acc["ideal"].db()
            loss = lambda a: ideal - a.db()
            r = (name, snr, ideal, loss(acc["lin"]), loss(nd), loss(acc[best]), best, loss(bt))
            closs = lambda k: snr - 10 * np.log10(cs["sig"] / cs[k])
            cbest = min(m.SIGMA_BANKS, key=closs)
            r = r + (closs("lin"), closs(cbest), cbest)
            rows.append(r)
            print(f"{snr:>5} {ideal:>7.2f} {r[3]:>7.2f} {r[4]:>12.2f} {r[5]:>9.2f} {best:>7} {r[7]:>9.2f} | {r[8]:>7.2f} {r[9]:>7.2f} {r[10]:>6}")
        print()
    return rows


if __name__ == "__main__":
    run()
