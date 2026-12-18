#!/usr/bin/env python3
"""Reference model for a Gaussian-kernel (Nadaraya-Watson) DMRS channel estimator.

Contents
  * gen_coef_rom()   - builds the normalized, quantized coefficient ROM the hardware uses
  * estimate()       - float or bit-true estimator (LS -> derotate -> kernel FIR -> re-rotate)
  * simulate()       - Monte-Carlo NMSE vs SNR on a synthetic multipath channel

Defaults: DMRS Type 1, single port (pilots on every 2nd subcarrier), 30 kHz SCS,
51 PRB, PRG = 4 PRB, taps = ±3σ window, sigma banks in units of pilot spacing.
Only numpy is required.  Run:  python3 dmrs_kernel_model.py
"""
import numpy as np

SCS = 30e3
N_PRB = 51
NSC = 12 * N_PRB
PILOT_STEP = 2            # DMRS Type 1 comb-2
PRG_PRB = 4               # precoding resource block group
L_TAPS = None             # kernel taps per output; None = 2*ceil(3*sigma)+1 (±3σ window)
SIGMA_BANKS = (0.75, 1.5, 3.0, 6.0)   # kernel std-dev, in pilot spacings
COEF_FRAC = 17            # Q1.17 coefficients
IQ_BITS = 16


# --------------------------------------------------------------------------- ROM
def taps_for(sigma_pilots):
    return L_TAPS if L_TAPS else 2 * int(np.ceil(3 * sigma_pilots)) + 1


def kernel_row(k, pilots, sigma_sc, L):
    """Normalized weights for output subcarrier k from the L nearest pilots
    inside the same PRG. Returns (pilot indices, weights)."""
    d = pilots - k
    idx = np.argsort(np.abs(d), kind="stable")[:L]
    idx.sort()
    w = np.exp(-(d[idx] ** 2) / (2 * sigma_sc ** 2))
    return idx, w / w.sum()


def gen_coef_rom(sigma_banks=SIGMA_BANKS, prg_sc=None, step=PILOT_STEP):
    """Enumerate every distinct weight vector the hardware can need.

    Address = (bank, phase, d_left, d_right) where d_left / d_right are the number of
    pilots available to the left / right of the output, clipped to L-1.  Each ROM
    word set is L coefficients aligned to a window that starts at the left-most
    pilot used.  Returns dict addr -> int array (Q1.COEF_FRAC) and a summary."""
    full = prg_sc or 12 * PRG_PRB
    sizes = [full] + ([NSC % full] if NSC % full else [])   # last PRG may be partial
    rom, words = {}, 0
    for b, s, prg_sc in ((b, s, z) for b, s in enumerate(sigma_banks) for z in sizes):
        pilots = np.arange(0, prg_sc, step)
        s_sc = s * step
        L = taps_for(s)
        for k in range(prg_sc):
            idx, w = kernel_row(k, pilots, s_sc, L)
            phase = k % step
            nearest = np.searchsorted(pilots, k)          # first pilot >= k
            d_left = min(nearest, L)
            d_right = min(len(pilots) - nearest, L)
            q = np.round(w * (1 << COEF_FRAC)).astype(np.int64)
            q[np.argmax(q)] += (1 << COEF_FRAC) - q.sum()   # keep DC gain exactly 1
            addr = (b, phase, d_left, d_right)
            assert addr not in rom or np.array_equal(rom[addr], q), f"ROM alias at {addr}"
            if addr not in rom:
                words += len(q)
            rom[addr] = q
    return rom, dict(entries=len(rom), words=words, bits=words * (COEF_FRAC + 1))


# --------------------------------------------------------------------- channel
def tdl_channel(rng, delay_spread, n_taps=12, timing_offset=0.0):
    """Exponential PDP, Rayleigh taps; returns H on all NSC subcarriers."""
    tau = np.sort(rng.exponential(delay_spread, n_taps))
    tau -= tau[0]
    p = np.exp(-tau / delay_spread)
    p /= p.sum()
    a = np.sqrt(p / 2) * (rng.standard_normal(n_taps) + 1j * rng.standard_normal(n_taps))
    k = np.arange(NSC)
    return np.exp(-2j * np.pi * k[:, None] * SCS * (tau + timing_offset)) @ a


# ------------------------------------------------------------------ estimator
def quant(x, bits, scale):
    lim = 2 ** (bits - 1) - 1
    f = lambda v: np.clip(np.round(v * scale), -lim, lim)
    return f(x.real) + 1j * f(x.imag)


def estimate(h_ls, pilots, sigma, derotate=True, bit_true=False, rom=None, bank=None):
    """h_ls: LS estimates at `pilots` (complex). Returns H-hat on all NSC subcarriers."""
    h = h_ls.copy()
    if bit_true:
        scale = 2 ** (IQ_BITS - 4)        # 4 bits headroom
        h = quant(h, IQ_BITS, scale) / scale
    theta = 0.0
    if derotate:
        r1 = np.sum(h[1:] * np.conj(h[:-1]))
        theta = np.angle(r1) / PILOT_STEP          # phase per subcarrier
        h = h * np.exp(-1j * theta * pilots)
    out = np.zeros(NSC, complex)
    L = taps_for(sigma)
    prg_sc = 12 * PRG_PRB
    for start in range(0, NSC, prg_sc):
        sel = (pilots >= start) & (pilots < start + prg_sc)
        p_loc, h_loc = pilots[sel] - start, h[sel]
        for k in range(min(prg_sc, NSC - start)):
            if bit_true:
                nearest = np.searchsorted(p_loc, k)
                addr = (bank, k % PILOT_STEP, min(nearest, L),
                        min(len(p_loc) - nearest, L))
                idx, _ = kernel_row(k, p_loc, sigma * PILOT_STEP, L)
                w = rom[addr] / (1 << COEF_FRAC)
            else:
                idx, w = kernel_row(k, p_loc, sigma * PILOT_STEP, L)
            out[start + k] = w @ h_loc[idx]
    out *= np.exp(1j * theta * np.arange(NSC))
    if bit_true:
        scale = 2 ** (IQ_BITS - 4)
        out = quant(out, IQ_BITS, scale) / scale
    return out


def linear_interp(h_ls, pilots):
    k = np.arange(NSC)
    return np.interp(k, pilots, h_ls.real) + 1j * np.interp(k, pilots, h_ls.imag)


# ----------------------------------------------------------------- simulation
def nmse_db(e, h):
    return 10 * np.log10(np.mean(np.abs(e) ** 2) / np.mean(np.abs(h) ** 2))


def simulate(snrs=(0, 10, 20, 30), delay_spreads=(100e-9, 300e-9, 1000e-9),
             timing_offset=150e-9, trials=40, seed=1):
    rng = np.random.default_rng(seed)
    rom, info = gen_coef_rom()
    pilots = np.arange(0, NSC, PILOT_STEP)
    print(f"Coefficient ROM: {info['entries']} weight vectors, {info['words']} words, "
          f"{info['bits'] / 8 / 1024:.1f} KiB at Q1.{COEF_FRAC}\n")
    for ds in delay_spreads:
        print(f"Delay spread {ds * 1e9:.0f} ns, timing offset {timing_offset * 1e9:.0f} ns  "
              f"(NMSE dB, lower is better)")
        hdr = f"{'SNR':>5} {'linear':>8} {'NW no-derot':>12} {'NW derot':>9} {'best σ':>7} {'bit-true':>9}"
        print(hdr)
        for snr in snrs:
            nv = 10 ** (-snr / 10)
            acc = {"lin": [], "noder": [], "bt": []}
            per_sigma = {s: [] for s in SIGMA_BANKS}
            for _ in range(trials):
                h = tdl_channel(rng, ds, timing_offset=timing_offset)
                n = np.sqrt(nv / 2) * (rng.standard_normal(len(pilots))
                                       + 1j * rng.standard_normal(len(pilots)))
                h_ls = h[pilots] + n
                acc["lin"].append(np.mean(np.abs(linear_interp(h_ls, pilots) - h) ** 2))
                for s in SIGMA_BANKS:
                    per_sigma[s].append(np.mean(np.abs(estimate(h_ls, pilots, s) - h) ** 2))
                acc.setdefault("h", []).append(np.mean(np.abs(h) ** 2))
            best = min(SIGMA_BANKS, key=lambda s: np.mean(per_sigma[s]))
            # re-run the chosen sigma without derotation and bit-true, on fresh draws
            nd, bt, hp = [], [], []
            b = SIGMA_BANKS.index(best)
            for _ in range(trials):
                h = tdl_channel(rng, ds, timing_offset=timing_offset)
                n = np.sqrt(nv / 2) * (rng.standard_normal(len(pilots))
                                       + 1j * rng.standard_normal(len(pilots)))
                h_ls = h[pilots] + n
                nd.append(np.mean(np.abs(estimate(h_ls, pilots, best, derotate=False) - h) ** 2))
                bt.append(np.mean(np.abs(estimate(h_ls, pilots, best, bit_true=True,
                                                  rom=rom, bank=b) - h) ** 2))
                hp.append(np.mean(np.abs(h) ** 2))
            P = np.mean(acc["h"])
            db = lambda v, p=P: 10 * np.log10(np.mean(v) / p)
            print(f"{snr:>5} {db(acc['lin']):>8.1f} {db(nd, np.mean(hp)):>12.1f} "
                  f"{db(per_sigma[best]):>9.1f} {best:>7} {db(bt, np.mean(hp)):>9.1f}")
        print()


if __name__ == "__main__":
    simulate()
