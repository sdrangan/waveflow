"""Feasibility check for wideband AoA detection: per-bin GOSPA of simple detectors vs a genie, Denver.

One sector, n_fft bins, one snapshot per bin (L = 1, no time). Emitters as in feasibility.py.
Truth per bin: the emitters active there, each with its strongest path's direction (az, el) and per-bin
per-element SNR. Detections per bin: a set of directions. Score per bin: GOSPA (p = 1, alpha = 2,
cutoff c degrees) on angular distance, with "don't care" emitters (band-integrated array SNR between
the two thresholds) removed together with any detection matched to them.
"""
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from examples.aoa_detect import rt_pool as rp
from examples.aoa_detect.array import steering

N_H = N_V = 4
N = N_H * N_V
FS = 30.72e6
SECT = 0
pool = rp.load()
PHI, EPS = pool.path_directions()
IDX = np.flatnonzero(pool.valid[:, SECT].any(axis=1))
LO_DB = 5.0
NOISE_W = 10 ** (rp.NOISE_DBM / 10) * 1e-3

# direction grid for the beam-frequency map
AZ = np.deg2rad(np.arange(-90, 90.1, 2.0))
EL = np.deg2rad(np.arange(-24, 0.1, 4.0))
GA, GE = np.meshgrid(AZ, EL, indexing="ij")
A_GRID = steering(GA.ravel(), GE.ravel(), N_H, N_V)  # (D, N)
D_AZ, D_EL = GA.ravel(), GE.ravel()


def draw_scene(rng, n_fft, mean_k=3.0, min_bw=4, pt_dbm=(5.0, 30.0)):
    k = rng.poisson(mean_k)
    f = (np.arange(n_fft) - n_fft // 2) * FS / n_fft
    em = []
    for _ in range(k):
        i = rng.choice(IDX)
        v = pool.valid[i, SECT]
        a, tau = pool.a[i, SECT][v], pool.tau[i, SECT][v]
        st = steering(PHI[i, SECT][v], EPS[i, SECT][v], N_H, N_V)
        j = np.argmax(np.abs(a))
        bw = int(np.clip(np.round(np.exp(rng.uniform(np.log(min_bw), np.log(n_fft)))), 1, n_fft))
        f0 = rng.integers(0, n_fft - bw + 1)
        bins = np.arange(f0, f0 + bw)
        u = (np.exp(-2j * np.pi * f[bins, None] * tau[None, :]) * a[None, :]) @ st
        pt = 10 ** (rng.uniform(*pt_dbm) / 10) * 1e-3
        u = u * np.sqrt((pt / bw) / (NOISE_W / n_fft))
        snr_bin = float(np.mean(np.sum(np.abs(u) ** 2, axis=1)) / N)  # per element per bin
        az = float(np.angle(np.exp(1j * PHI[i, SECT][v][j])))
        if abs(az) > np.pi / 2:  # a planar array cannot tell front from back: the mirror is what it sees
            az = float(np.sign(az) * np.pi - az)
        em.append(dict(bins=bins, u=u, az=az, el=float(EPS[i, SECT][v][j]),
                       snr_bin=snr_bin, int_snr_db=10 * np.log10(N * bw * snr_bin)))
    return em


def snapshot(rng, em, n_fft):
    X = (rng.standard_normal((n_fft, N)) + 1j * rng.standard_normal((n_fft, N))) / np.sqrt(2)
    for e in em:
        s = (rng.standard_normal(len(e["bins"])) + 1j * rng.standard_normal(len(e["bins"]))) / np.sqrt(2)
        X[e["bins"]] += e["u"] * s[:, None]
    return X


def angdist(az1, el1, az2, el2):
    """Angle between directions, degrees."""
    c = np.cos(el1) * np.cos(el2) * np.cos(az1 - az2) + np.sin(el1) * np.sin(el2)
    return np.rad2deg(np.arccos(np.clip(c, -1, 1)))


def gospa_bin(truth, dc, est, c):
    """truth, dc, est: lists of (az, el). Returns (cost, n_miss, n_fa, sum_matched_err, n_matched)."""
    est = list(est)
    if dc and est:  # drop detections explaining don't-care emitters
        D = np.array([[angdist(*t, *e) for e in est] for t in dc])
        r, k = linear_sum_assignment(D)
        drop = {kk for rr, kk in zip(r, k) if D[rr, kk] < c}
        est = [e for i, e in enumerate(est) if i not in drop]
    if not truth or not est:
        return c / 2 * (len(truth) + len(est)), len(truth), len(est), 0.0, 0
    D = np.array([[angdist(*t, *e) for e in est] for t in truth])
    r, k = linear_sum_assignment(np.minimum(D, c))
    ok = D[r, k] < c
    nm = int(ok.sum())
    err = float(D[r, k][ok].sum())
    miss, fa = len(truth) - nm, len(est) - nm
    return err + c / 2 * (miss + fa), miss, fa, err, nm


def bfmap(X, w):
    """Beam-frequency map, noise-normalized (noise mean 1), smoothed over +-w bins: (n_fft, D)."""
    P = np.abs(X @ A_GRID.conj().T) ** 2 / N
    if w > 0:
        c = np.cumsum(np.concatenate([np.zeros((1, P.shape[1])), P]), axis=0)
        n = P.shape[0]
        lo, hi = np.clip(np.arange(n) - w, 0, n), np.clip(np.arange(n) + w + 1, 0, n)
        P = (c[hi] - c[lo]) / (hi - lo)[:, None]
    return P


def detect_peaks(P, thr, max_src=4, excl_deg=20.0):
    """Per bin: grid peaks above thr, greedy with exclusion zone (a crude sidelobe guard)."""
    out = []
    for p in P:
        dets = []
        p = p.copy()
        for _ in range(max_src):
            i = int(np.argmax(p))
            if p[i] < thr:
                break
            dets.append((D_AZ[i], D_EL[i]))
            p[angdist(D_AZ[i], D_EL[i], D_AZ, D_EL) < excl_deg] = -np.inf
        out.append(dets)
    return out


def detect_deflate(X, w, thr, max_src=4):
    """Per bin, greedy: peak of the smoothed map, then project that direction out of X, repeat."""
    n_fft = X.shape[0]
    out = [[] for _ in range(n_fft)]
    Xr = X.copy()
    active = np.ones(n_fft, bool)
    for _ in range(max_src):
        P = bfmap(Xr, w)
        i = np.argmax(P, axis=1)
        pk = P[np.arange(n_fft), i]
        hit = active & (pk >= thr)
        if not hit.any():
            break
        for f in np.flatnonzero(hit):
            out[f].append((D_AZ[i[f]], D_EL[i[f]]))
        a = A_GRID[i] / np.sqrt(N)  # (n_fft, N)
        proj = np.sum(a.conj() * Xr, axis=1)
        Xr[hit] -= (a * proj[:, None])[hit]
        active &= hit
    return out


def genie(em, X, n_fft):
    """Knows every emitter's band and the order of their powers: strongest first, the peak of the map
    pooled over its band of the residual, then that direction projected out of its band."""
    out = [[] for _ in range(n_fft)]
    Xr = X.copy()
    for e in sorted(em, key=lambda e: -e["snr_bin"]):
        if e["int_snr_db"] < LO_DB:
            continue
        b = e["bins"]
        P = np.abs(Xr[b] @ A_GRID.conj().T) ** 2 / N
        i = int(np.argmax(P.sum(axis=0)))
        a = A_GRID[i] / np.sqrt(N)
        Xr[b] -= np.outer(Xr[b] @ a.conj(), a)
        for f in b:
            out[f].append((D_AZ[i], D_EL[i]))
    return out


def truth_sets(em, n_fft, lo_db, hi_db):
    T = [[] for _ in range(n_fft)]
    DC = [[] for _ in range(n_fft)]
    for e in em:
        dst = T if e["int_snr_db"] >= hi_db else DC if e["int_snr_db"] >= lo_db else None
        if dst is T and abs(e["az"]) > np.deg2rad(70):  # outside the sector's view, near endfire: don't care
            dst = DC
        if dst is None:
            continue
        for f in e["bins"]:
            dst[f].append((e["az"], e["el"]))
    return T, DC


def score(T, DC, E, c):
    tot = np.zeros(5)
    for t, d, e in zip(T, DC, E):
        tot += gospa_bin(t, d, e, c)
    n_true = sum(len(t) for t in T)
    return dict(gospa_per_bin=tot[0] / len(T), miss_rate=tot[1] / max(n_true, 1),
                fa_per_bin=tot[2] / len(T), mean_err_deg=tot[3] / max(tot[4], 1))


def run(n_trials=60, n_fft=256, mean_k=3.0, c=10.0, lo_db=5.0, hi_db=15.0, seed=0,
        ws=(0, 4, 16), thrs=(4.0, 8.0, 16.0)):
    rng = np.random.default_rng(seed)
    acc = {}
    for _ in range(n_trials):
        em = draw_scene(rng, n_fft, mean_k=mean_k)
        X = snapshot(rng, em, n_fft)
        T, DC = truth_sets(em, n_fft, lo_db, hi_db)
        algs = {"none (report nothing)": [[] for _ in range(n_fft)], "genie (bands known)": genie(em, X, n_fft)}
        for w in ws:
            P = bfmap(X, w)
            for thr in thrs:
                algs[f"peaks w={w} thr={thr}"] = detect_peaks(P, thr)
                algs[f"deflate w={w} thr={thr}"] = detect_deflate(X, w, thr)
        for k, E in algs.items():
            s = score(T, DC, E, c)
            acc.setdefault(k, []).append([s[x] for x in ("gospa_per_bin", "miss_rate", "fa_per_bin", "mean_err_deg")])
    return {k: np.mean(v, axis=0) for k, v in acc.items()}


if __name__ == "__main__":
    mean_k = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
    res = run(mean_k=mean_k)
    print(f"mean emitters {mean_k}; GOSPA per bin (c=10 deg), miss rate, FA per bin, mean matched err (deg)")
    for k, v in sorted(res.items(), key=lambda kv: kv[1][0]):
        print(f"{k:28s} {v[0]:6.3f} {v[1]:6.3f} {v[2]:6.3f} {v[3]:6.2f}")
