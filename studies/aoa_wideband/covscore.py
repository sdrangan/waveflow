"""Detection scored by covariance reconstruction, per resource block (RB).

Each detector reports per bin a list of (az, el, p): a direction and its per-element INR. The
reconstruction is Qhat(f) = I + sum p a a^H, the truth Q(f) = I + sum_k u_k(f) u_k(f)^H; both are
averaged over each RB. Per RB, with lambda the eigenvalues of Q^-1 Qhat:
  d2 = sum ln^2 lambda   (affine-invariant distance, squared)
  d1 = sum |ln lambda|
  KL = tr(Qhat^-1 Q) - log det(Qhat^-1 Q) - N
Each normalized by "report nothing" (Qhat = I), summed over RBs and scenes.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detection as d

N = d.N


def true_Q(em, n_fft):
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
    for e in em:
        Q[e["bins"]] += e["u"][:, :, None] * e["u"][:, None, :].conj()
    return Q


def recon(dets, n_fft):
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
    for f, lst in enumerate(dets):
        for az, el, p in lst:
            a = d.steering(az, el, d.N_H, d.N_V)
            Q[f] += max(p, 0.0) * np.outer(a, a.conj())
    return Q


def rb_avg(Q, rb):
    n = Q.shape[0] // rb
    return Q[: n * rb].reshape(n, rb, N, N).mean(axis=1)


def scores(Q, Qh):
    L = np.linalg.solve(Q, Qh)
    lam = np.clip(np.linalg.eigvals(L).real, 1e-12, None)
    ll = np.log(lam)
    d2 = (ll ** 2).sum(-1)
    d1 = np.abs(ll).sum(-1)
    kl = (1 / lam).sum(-1) + ll.sum(-1) - N  # tr(Qh^-1 Q) - logdet(Qh^-1 Q) - N
    return np.stack([d2, d1, kl], -1)


# detectors that also report a power ------------------------------------------------------------
def det_deflate(X, w, thr, max_src=4):
    n_fft = X.shape[0]
    out = [[] for _ in range(n_fft)]
    Xr = X.copy()
    active = np.ones(n_fft, bool)
    for _ in range(max_src):
        P = d.bfmap(Xr, w)
        i = np.argmax(P, axis=1)
        pk = P[np.arange(n_fft), i]
        hit = active & (pk >= thr)
        if not hit.any():
            break
        for f in np.flatnonzero(hit):
            out[f].append((d.D_AZ[i[f]], d.D_EL[i[f]], (pk[f] - 1) / N))
        a = d.A_GRID[i] / np.sqrt(N)
        proj = np.sum(a.conj() * Xr, axis=1)
        Xr[hit] -= (a * proj[:, None])[hit]
        active &= hit
    return out


def det_genie(em, X, n_fft):
    out = [[] for _ in range(n_fft)]
    Xr = X.copy()
    for e in sorted(em, key=lambda e: -e["snr_bin"]):
        if e["int_snr_db"] < d.LO_DB:
            continue
        b = e["bins"]
        P = np.abs(Xr[b] @ d.A_GRID.conj().T) ** 2 / N
        S = P.mean(axis=0)
        i = int(np.argmax(S))
        a = d.A_GRID[i] / np.sqrt(N)
        Xr[b] -= np.outer(Xr[b] @ a.conj(), a)
        p = max((S[i] - 1) / N, 0.0)
        for f in b:
            out[f].append((d.D_AZ[i], d.D_EL[i], p))
    return out


def run(n_trials=60, n_fft=256, rb=16, mean_k=3.0, seed=0, ws=(0, 4, 16), thrs=(2.0, 4.0, 8.0, 16.0)):
    rng = np.random.default_rng(seed)
    acc, base = {}, np.zeros(3)
    for _ in range(n_trials):
        em = d.draw_scene(rng, n_fft, mean_k=mean_k)
        X = d.snapshot(rng, em, n_fft)
        Q = rb_avg(true_Q(em, n_fft), rb)
        eye = np.broadcast_to(np.eye(N, dtype=complex), Q.shape)
        base += scores(Q, eye).sum(0)
        algs = {"genie (bands, order known)": det_genie(em, X, n_fft)}
        tg = [[] for _ in range(n_fft)]
        for e in em:
            for f in e["bins"]:
                tg[f].append((e["az"], e["el"], e["snr_bin"]))
        algs["true angles+powers, strongest path"] = tg
        for w in ws:
            for thr in thrs:
                algs[f"deflate w={w} thr={thr}"] = det_deflate(X, w, thr)
        for k, D in algs.items():
            acc[k] = acc.get(k, 0) + scores(Q, rb_avg(recon(D, n_fft), rb)).sum(0)
    return {k: v / base for k, v in acc.items()}


if __name__ == "__main__":
    mean_k = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
    res = run(mean_k=mean_k)
    print(f"mean emitters {mean_k}; normalized (0 = oracle, 1 = report nothing): ln^2, |ln|, KL")
    for k, v in sorted(res.items(), key=lambda kv: kv[1][1])[:9]:
        print(f"{k:28s} {v[0]:6.3f} {v[1]:6.3f} {v[2]:6.3f}")
