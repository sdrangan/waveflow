#!/usr/bin/env python3
"""Slot-level test vectors for chest_top (LS stage + Wiener FIR).

One 30 kHz slot (14 symbols x 3276 subcarriers) on 4 Rx antennas through a Sionna TDL-B
channel (100 ns, 30 km/h, time-varying over the slot). DMRS type 1, port 1000, single symbol
at l = DMRS_L, Gold seed c_init per 38.211 7.4.1.1.1; QPSK data elsewhere.
Writes rtl/vec/{params,taps,slot_in,expected}.hex. The expected output is bit-exact:
  u = y_int * conj(s)           (s = sqrt(2) r, in {+-1 +-j})
  taps' = round(taps/sqrt(2) * 2^15)    (Q1.15, host side)
  H = sat16(round_half_up(sum taps' * u / 2^15))
Run from /home/user:  . .venv/bin/activate && python rtl/gen_slot.py [snr_db]"""
import sys, os
import numpy as np
import torch
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sionna.phy.channel.tr38901 import TDL
from sionna.phy.channel import cir_to_ofdm_channel, subcarrier_frequencies
from sionna.phy.nr.utils import generate_prng_seq
import dmrs_kernel_model as m
from wf_fixed import build_tap_ram

NSC, NSYM, L, NLINK, SCS, FC, T0 = 3276, 14, 37, 4, 30e3, 3.5e9, 150e-9
NP, HL, DW, FRAC, YSC = NSC // 2, 18, 16, 15, 2 ** 12
DMRS_L, N_SLOT, N_ID, N_SCID = 2, 0, 17, 0
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vec")
m.SCS = SCS


def gold(c_init, n):
    x1 = np.zeros(n + 1600 + 31, np.uint8); x2 = np.zeros_like(x1)
    x1[0] = 1
    x2[:31] = [(c_init >> i) & 1 for i in range(31)]
    for i in range(n + 1600):
        x1[i + 31] = x1[i + 3] ^ x1[i]
        x2[i + 31] = x2[i + 3] ^ x2[i + 2] ^ x2[i + 1] ^ x2[i]
    return x1[1600:1600 + n] ^ x2[1600:1600 + n]


def main(snr=20.0, seed=5):
    os.makedirs(OUT, exist_ok=True)
    rng = np.random.default_rng(seed); torch.manual_seed(seed)
    c_init = (2 ** 17 * (14 * N_SLOT + DMRS_L + 1) * (2 * N_ID + 1) + 2 * N_ID + N_SCID) % 2 ** 31
    c = gold(c_init, 2 * NP)
    assert np.array_equal(c, generate_prng_seq(2 * NP, c_init)), "Gold sequence != Sionna"
    s = (1 - 2 * c[0::2].astype(int)) + 1j * (1 - 2 * c[1::2].astype(int))     # sqrt(2) r

    # ---- channel over the slot: [NLINK, NSYM, NSC]
    tdl = TDL(model="B", delay_spread=100e-9, carrier_frequency=FC, min_speed=30 / 3.6,
              num_rx_ant=NLINK, device="cpu")
    a, tau = tdl(batch_size=1, num_time_steps=NSYM, sampling_frequency=SCS * 14 / 15)
    h = cir_to_ofdm_channel(subcarrier_frequencies(NSC, SCS, device="cpu"), a, tau + T0,
                            normalize=True).reshape(NLINK, NSYM, NSC).numpy().astype(complex)

    # ---- transmit grid and received symbols
    x = (rng.choice([-1, 1], (NSYM, NSC)) + 1j * rng.choice([-1, 1], (NSYM, NSC))) / np.sqrt(2)
    x[DMRS_L, 0::2] = s / np.sqrt(2)
    nv = 10 ** (-snr / 10)
    y = h * x + np.sqrt(nv / 2) * (rng.standard_normal(h.shape) + 1j * rng.standard_normal(h.shape))
    lim = 2 ** (DW - 1) - 1
    q = lambda v: np.clip(np.round(v * YSC), -lim, lim).astype(np.int64)    # symmetric saturation
    yr, yi = q(y.real), q(y.imag)

    # ---- LS (integer): u = y * conj(s)
    sr, si = s.real.astype(np.int64), s.imag.astype(np.int64)
    ur = yr[:, DMRS_L, 0::2] * sr + yi[:, DMRS_L, 0::2] * si
    ui = yi[:, DMRS_L, 0::2] * sr - yr[:, DMRS_L, 0::2] * si

    # ---- host taps (profile from the host = TDL profile + timing offset), indexed by key
    d = tdl.delays.numpy().astype(float) + T0
    p = tdl.mean_powers.numpy().astype(float); p /= p.sum()
    T, start_ref, tid = build_tap_ram(d, p, nv, L=L, nsc=NSC, step=2)
    k = np.arange(NSC)
    start = np.clip(k // 2 - HL, 0, NP - L); key = k - 2 * start
    assert np.array_equal(start, start_ref)
    taps = np.zeros((2 * L, L), complex)
    for kk in k:
        taps[key[kk]] = T[tid[kk]]
    taps /= np.sqrt(2)
    mx = max(np.abs(taps.real).max(), np.abs(taps.imag).max()); assert mx < 1
    tc = np.round(taps.real * 2 ** FRAC).astype(np.int64)
    td = np.round(taps.imag * 2 ** FRAC).astype(np.int64)

    # ---- bit-exact expected output
    rs = lambda v: np.clip((v + (1 << (FRAC - 1))) >> FRAC, -lim - 1, lim)
    er = np.zeros((NLINK, NSC), np.int64); ei = np.zeros_like(er)
    for kk in k:
        st, ky = start[kk], key[kk]
        A, B = ur[:, st:st + L], ui[:, st:st + L]
        er[:, kk] = rs((A * tc[ky] - B * td[ky]).sum(1))
        ei[:, kk] = rs((B * tc[ky] + A * td[ky]).sum(1))

    # ---- files
    hx = lambda v, bits: format(int(v) & ((1 << bits) - 1), f"0{(bits + 3) // 4}x")
    with open(f"{OUT}/params.hex", "w") as f:
        f.write(hx(c_init, 32) + "\n" + hx(DMRS_L, 32) + "\n")
    with open(f"{OUT}/taps.hex", "w") as f:
        for ky in range(2 * L):
            for i in range(L):
                cc, dd = int(tc[ky, i]), int(td[ky, i])
                f.write(hx((cc & 0xFFFF) << 34 | ((dd - cc) & 0x1FFFF) << 17 | ((cc + dd) & 0x1FFFF), 50) + "\n")
    with open(f"{OUT}/slot_in.hex", "w") as f:
        for l in range(NSYM):
            for kk in k:
                w = 0
                for a_ in range(NLINK):
                    w |= (int(yr[a_, l, kk]) & 0xFFFF) << (32 * a_ + 16) | (int(yi[a_, l, kk]) & 0xFFFF) << (32 * a_)
                f.write(hx(w, 32 * NLINK) + "\n")
    with open(f"{OUT}/expected.hex", "w") as f:
        for kk in k:
            w = 0
            for a_ in range(NLINK):
                w |= (int(er[a_, kk]) & 0xFFFF) << (32 * a_ + 16) | (int(ei[a_, kk]) & 0xFFFF) << (32 * a_)
            f.write(hx(w, 32 * NLINK) + "\n")

    # ---- sanity: estimate quality on the DMRS symbol (course metric on its odd subcarriers)
    he = (er + 1j * ei) / YSC
    hd = h[:, DMRS_L]; dat = k[1::2]
    sig = np.sum(np.abs(hd[:, dat] * x[DMRS_L, dat]) ** 2)
    err = np.sum(np.abs(y[:, DMRS_L, dat] - he[:, dat] * x[DMRS_L, dat]) ** 2)
    print(f"c_init={c_init} (Gold matches Sionna), DMRS l={DMRS_L}, TDL-B 4 Rx, SNR {snr} dB, "
          f"max|tap'|={mx:.3f}")
    print(f"NMSE {10 * np.log10(np.mean(np.abs(he - hd) ** 2) / np.mean(np.abs(hd) ** 2)):.1f} dB, "
          f"SNDR loss on DMRS-symbol data REs {snr - 10 * np.log10(sig / err):.2f} dB")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 20.0)
