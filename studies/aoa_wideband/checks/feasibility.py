"""Feasibility check for aoa_wideband S0: capacity regret of simple estimators of G vs the oracle Q^-1.

One sector (sector 0) of the Denver pool, 4x4 array, n_fft bins over 30.72 MHz, interference only in
the blank frame.  Emitters: K ~ Poisson(mean_k) drawn from positions with a path to the sector,
band width log-uniform in [min_bw, n_fft] bins at a uniform start, transmit power uniform in dBm,
total power spread evenly over the emitter's bins.  Noise is 1 per bin per element.

Desired users h = sqrt(snr) a(phi, eps): phi over +-60 deg, eps over -13..-0.5 deg, per-element SNR
uniform in dB over -15..20; capacity log2(1 + min(gamma, gamma_max)), gamma_max = 25 dB.
"""
import sys
import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from examples.aoa_detect import rt_pool as rp
from examples.aoa_detect.array import steering

N_H = N_V = 4
N = N_H * N_V
FS = 30.72e6
SECT = 0
GAMMA_MAX = 10 ** 2.5

pool = rp.load()
PHI, EPS = pool.path_directions()
ok = pool.valid[:, SECT].any(axis=1)
IDX = np.flatnonzero(ok)
NOISE_W = 10 ** (rp.NOISE_DBM / 10) * 1e-3  # whole band, W


def quadrature(n_phi=31, n_eps=5, n_snr=8):
    phi = np.deg2rad(np.linspace(-60, 60, n_phi))
    eps = np.deg2rad(np.linspace(-13, -0.5, n_eps))
    snr_db = np.linspace(-15, 20, n_snr)
    P, E = np.meshgrid(phi, eps, indexing="ij")
    a = steering(P.ravel(), E.ravel(), N_H, N_V)  # (D, N)
    return a, 10 ** (snr_db / 10), snr_db


A_Q, SNR_Q, SNR_DB = quadrature()


def draw_scene(rng, n_fft, mean_k=3.0, min_bw=4, pt_dbm=(5.0, 30.0)):
    """Return per-bin interference terms: list of (bins, U (nb,N) signature, p per bin)."""
    k = rng.poisson(mean_k)
    f = (np.arange(n_fft) - n_fft // 2) * FS / n_fft  # baseband bin frequencies
    em = []
    for _ in range(k):
        i = rng.choice(IDX)
        v = pool.valid[i, SECT]
        a = pool.a[i, SECT][v]
        tau = pool.tau[i, SECT][v]
        st = steering(PHI[i, SECT][v], EPS[i, SECT][v], N_H, N_V)  # (p, N)
        bw = int(np.round(np.exp(rng.uniform(np.log(min_bw), np.log(n_fft)))))
        bw = max(1, min(bw, n_fft))
        f0 = rng.integers(0, n_fft - bw + 1)
        bins = np.arange(f0, f0 + bw)
        ph = np.exp(-2j * np.pi * f[bins, None] * tau[None, :])  # (nb, p)
        u = (ph * a[None, :]) @ st  # (nb, N), unnormalized: includes path gain
        pt = 10 ** (rng.uniform(*pt_dbm) / 10) * 1e-3
        # per-bin noise = NOISE_W / n_fft ; per-bin signal power = pt / bw
        scale = np.sqrt((pt / bw) / (NOISE_W / n_fft))
        em.append((bins, u * scale))
    return em


def true_Q(em, n_fft):
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
    for bins, u in em:
        Q[bins] += u[:, :, None] * u[:, None, :].conj()
    return Q


def snapshots(rng, em, n_fft, L):
    X = (rng.standard_normal((n_fft, N, L)) + 1j * rng.standard_normal((n_fft, N, L))) / np.sqrt(2)
    for bins, u in em:
        s = (rng.standard_normal((len(bins), L)) + 1j * rng.standard_normal((len(bins), L))) / np.sqrt(2)
        X[bins] += u[:, :, None] * s[:, None, :]
    return X


def cbar(G, Q):
    """Mean capacity over the quadrature, per bin: returns (n_fft, n_snr)."""
    # A: (n_fft, N, D)
    Ah = np.einsum("fij,dj->fid", G, A_Q)
    num = np.abs(np.einsum("di,fid->fd", A_Q.conj(), Ah)) ** 2
    den = np.einsum("fid,fij,fjd->fd", Ah.conj(), Q, Ah).real
    g1 = num / np.maximum(den, 1e-300)  # gamma for snr = 1; gamma scales linearly with snr
    g = np.minimum(g1[:, :, None] * SNR_Q[None, None, :], GAMMA_MAX)
    return np.log2(1 + g).mean(axis=1)


def scm(X, w, load):
    """Sample covariance pooled over +-w bins, diagonal loading `load` times its mean diag."""
    R = np.einsum("fil,fjl->fij", X, X.conj()) / X.shape[2]
    if w > 0:
        c = np.cumsum(np.concatenate([np.zeros((1, N, N)), R]), axis=0)
        n = R.shape[0]
        lo = np.clip(np.arange(n) - w, 0, n)
        hi = np.clip(np.arange(n) + w + 1, 0, n)
        R = (c[hi] - c[lo]) / (hi - lo)[:, None, None]
    d = np.real(np.trace(R, axis1=1, axis2=2)) / N
    R = R + (load * d)[:, None, None] * np.eye(N)
    return np.linalg.inv(R)


def run(n_trials=40, n_fft=256, Ls=(1, 2, 4, 16, 64), ws=(0, 2, 8, 32), loads=(1e-3, 1e-2, 1e-1, 1.0), seed=0,
        **scene_kw):
    rng = np.random.default_rng(seed)
    eye = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N))
    res = {"I": [], "oracle": []}
    for L in Ls:
        for w in ws:
            for ld in loads:
                res[(L, w, ld)] = []
    occ = []
    masks, inrs = [], []
    for t in range(n_trials):
        em = draw_scene(rng, n_fft, **scene_kw)
        Q = true_Q(em, n_fft)
        occ.append(len(em))
        res["I"].append(cbar(eye, Q))
        inr = np.real(np.trace(Q, axis1=1, axis2=2)) / N - 1
        masks.append(inr > 0)
        inrs.extend(10 * np.log10(inr[inr > 0]))
        res["oracle"].append(cbar(np.linalg.inv(Q), Q))
        for L in Ls:
            X = snapshots(rng, em, n_fft, L)
            for w in ws:
                for ld in loads:
                    res[(L, w, ld)].append(cbar(scm(X, w, ld), Q))
    return {k: np.stack(v) for k, v in res.items()}, np.array(occ), np.stack(masks), np.array(inrs)


if __name__ == "__main__":
    import json
    n_fft = int(sys.argv[1]) if len(sys.argv) > 1 else 256
    res, occ, mask, inrs = run(n_fft=n_fft)
    orc = res["oracle"]
    out = {"n_fft": n_fft, "mean_emitters": float(occ.mean()),
           "oracle_mean": float(orc.mean()), "I_mean": float(res["I"].mean()),
           "I_regret": float((orc - res["I"]).mean()),
           "frac_bins_interfered": float(mask.mean()),
           "INR_per_elem_dB_pct_10_50_90": np.percentile(inrs, [10, 50, 90]).round(1).tolist(),
           "I_regret_interfered_bins": float((orc - res["I"]).mean(axis=2)[mask].mean()),
           "oracle_interfered_bins": float(orc.mean(axis=2)[mask].mean()),
           "I_regret_by_snr": (orc - res["I"]).mean(axis=(0, 1)).round(3).tolist(),
           "oracle_by_snr": orc.mean(axis=(0, 1)).round(3).tolist(), "snr_db": SNR_DB.tolist()}
    best = {}
    for k, v in res.items():
        if isinstance(k, tuple):
            L, w, ld = k
            r = float((orc - v).mean())
            if True:
                rk = (orc - v).mean(axis=2)[mask].mean()
                bi = out.setdefault("best_interfered", {})
                if L not in bi or rk < bi[L][0]: bi[L] = (float(rk), w, ld)
            if L not in best or r < best[L][0]:
                best[L] = (r, w, ld, (orc - v).mean(axis=(0, 1)).round(3).tolist())
            if w == 0:
                pb = out.setdefault("perbin", {})
                pb[L] = min(pb.get(L, 9e9), r)
    out["best_scm"] = {L: {"regret": b[0], "w": b[1], "load": b[2], "by_snr": b[3]} for L, b in best.items()}
    print(json.dumps(out, indent=1))
