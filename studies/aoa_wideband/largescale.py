"""Wideband AoA detection scored against the large-scale spatial covariance, Denver.

Truth per bin: Q(f) = I + sum over the emitters active at f, over their paths p, of P_p a(theta_p) a(theta_p)^H
(per-element INR P_p; the small-scale phases averaged out), so Q is piecewise constant in frequency and
changes only at band edges. The data are physical: per bin every path of an emitter carries the same
symbol, one snapshot per bin (no time).

Outputs are parametric: per bin a list of (az, el, p). The scorer builds Qhat = I + sum p a a^H and scores,
with lambda the eigenvalues of Q^-1 Qhat, d2 = sum ln^2 lambda and d1 = sum |ln lambda|, summed over bins
and normalized so 0 is the truth's own parameters and 1 is "report nothing".

Detectors:
  B1 pooled deflation: per bin the sample covariance pooled over +-w bins; greedy -- the grid direction
     maximizing a^H R a / N, kept if above thr (noise-normalized), then projected out of R -- up to
     max_src directions; powers by non-negative least squares of R - I on the chosen directions.
  B2 the same, but pooled over each true interval (the maximal runs of bins with the same active set):
     what knowing where Q is constant is worth.
"""
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import nnls

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detection as d  # noqa: E402

N = d.N
# a finer grid than detection.py's: 2 x 2 degrees
AZ = np.deg2rad(np.arange(-90, 90.1, 2.0))
EL = np.deg2rad(np.arange(-24, 0.1, 2.0))
GA, GE = np.meshgrid(AZ, EL, indexing="ij")
G_AZ, G_EL = GA.ravel(), GE.ravel()
A = d.steering(G_AZ, G_EL, d.N_H, d.N_V)  # (D, N), unit modulus


def draw_scene(rng, n_fft, mean_k=3.0, min_bw=4, pt_dbm=(5.0, 30.0)):
    k = rng.poisson(mean_k)
    f = (np.arange(n_fft) - n_fft // 2) * d.FS / n_fft
    em = []
    for _ in range(k):
        i = rng.choice(d.IDX)
        v = d.pool.valid[i, d.SECT]
        a, tau = d.pool.a[i, d.SECT][v], d.pool.tau[i, d.SECT][v]
        phi, eps = d.PHI[i, d.SECT][v], d.EPS[i, d.SECT][v]
        st = d.steering(phi, eps, d.N_H, d.N_V)
        bw = int(np.clip(np.round(np.exp(rng.uniform(np.log(min_bw), np.log(n_fft)))), 1, n_fft))
        f0 = rng.integers(0, n_fft - bw + 1)
        bins = np.arange(f0, f0 + bw)
        pt = 10 ** (rng.uniform(*pt_dbm) / 10) * 1e-3
        scale2 = (pt / bw) / (d.NOISE_W / n_fft)
        u = (np.exp(-2j * np.pi * f[bins, None] * tau[None, :]) * a[None, :]) @ st * np.sqrt(scale2)
        em.append(dict(bins=bins, u=u, phi=phi, eps=eps, pw=scale2 * np.abs(a) ** 2))
    return em


def true_Q(em, n_fft):
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
    for e in em:
        st = d.steering(e["phi"], e["eps"], d.N_H, d.N_V)
        Ql = np.einsum("p,pi,pj->ij", e["pw"], st, st.conj())
        Q[e["bins"]] += Ql
    return Q


def oracle(em, n_fft):
    out = [[] for _ in range(n_fft)]
    for e in em:
        for f in e["bins"]:
            out[f].extend(zip(e["phi"], e["eps"], e["pw"]))
    return out


def recon(dets, n_fft):
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
    for f, lst in enumerate(dets):
        for az, el, p in lst:
            a = d.steering(az, el, d.N_H, d.N_V)
            Q[f] += max(p, 0.0) * np.outer(a, a.conj())
    return Q


def scores(Q, Qh):
    lam = np.clip(np.linalg.eigvals(np.linalg.solve(Q, Qh)).real, 1e-12, None)
    ll = np.log(lam)
    return np.stack([(ll ** 2).sum(-1), np.abs(ll).sum(-1)], -1)


def deflate_cov(R, thr, max_src):
    """Greedy on one covariance: directions, then NNLS powers. Returns list of (az, el, p)."""
    Rr = R.copy()
    idx = []
    for _ in range(max_src):
        s = np.einsum("dn,nm,dm->d", A.conj(), Rr, A).real / N
        i = int(np.argmax(s))
        if s[i] < thr:
            break
        idx.append(i)
        a = A[i] / np.sqrt(N)
        Pi = np.eye(N) - np.outer(a, a.conj())
        Rr = Pi @ Rr @ Pi
    if not idx:
        return []
    S = A[idx]  # (k, N)
    M = np.stack([np.outer(a, a.conj()).ravel() for a in S], 1)  # (N*N, k)
    y = (R - np.eye(N)).ravel()
    p, _ = nnls(np.concatenate([M.real, M.imag]), np.concatenate([y.real, y.imag]))
    return [(G_AZ[i], G_EL[i], pk) for i, pk in zip(idx, p) if pk > 0]


def sample_cov(X):
    return np.einsum("fi,fj->fij", X, X.conj())


def b1(X, w, thr, max_src=4):
    R = sample_cov(X)
    c = np.cumsum(np.concatenate([np.zeros((1, N, N)), R]), axis=0)
    n = R.shape[0]
    lo, hi = np.clip(np.arange(n) - w, 0, n), np.clip(np.arange(n) + w + 1, 0, n)
    Rp = (c[hi] - c[lo]) / (hi - lo)[:, None, None]
    return [deflate_cov(Rp[f], thr, max_src) for f in range(n)]


def intervals(em, n_fft):
    """Maximal runs of bins with the same active set."""
    key = [frozenset() for _ in range(n_fft)]
    for j, e in enumerate(em):
        for f in e["bins"]:
            key[f] = key[f] | {j}
    runs, s = [], 0
    for f in range(1, n_fft + 1):
        if f == n_fft or key[f] != key[s]:
            runs.append((s, f))
            s = f
    return runs


def b2(X, em, thr, max_src=4):
    R = sample_cov(X)
    out = [[] for _ in range(X.shape[0])]
    for s, e in intervals(em, X.shape[0]):
        dets = deflate_cov(R[s:e].mean(0), thr, max_src)
        for f in range(s, e):
            out[f] = dets
    return out


def run(n_trials=40, n_fft=256, mean_k=3.0, seed=0, ws=(0, 2, 8, 32), thrs=(1.5, 2.0, 4.0, 8.0)):
    rng = np.random.default_rng(seed)
    acc, base = {}, np.zeros(2)
    for _ in range(n_trials):
        em = draw_scene(rng, n_fft, mean_k=mean_k)
        X = d.snapshot(rng, em, n_fft)
        Q = true_Q(em, n_fft)
        eye = np.broadcast_to(np.eye(N, dtype=complex), Q.shape)
        base += scores(Q, eye).sum(0)
        algs = {"oracle (every path)": oracle(em, n_fft)}
        for thr in thrs:
            algs[f"B2 true intervals thr={thr}"] = b2(X, em, thr)
            for w in ws:
                algs[f"B1 w={w} thr={thr}"] = b1(X, w, thr)
        for k, D in algs.items():
            acc[k] = acc.get(k, 0) + scores(Q, recon(D, n_fft)).sum(0)
    return {k: v / base for k, v in acc.items()}


if __name__ == "__main__":
    mean_k = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
    res = run(mean_k=mean_k)
    print(f"mean emitters {mean_k}; normalized (0 = truth, 1 = report nothing): ln^2, |ln|")
    for k, v in sorted(res.items(), key=lambda kv: kv[1][1]):
        print(f"{k:28s} {v[0]:6.3f} {v[1]:6.3f}")
