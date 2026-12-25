"""Check: scoring an RB's R against a model fitted elsewhere -- a pooled R, or the same RB earlier.

A model Q^ = I + A P A^H (k directions) is checked against one RB's R by three scores, cheapest first:

- cheap   ~ 256k + 16k^2 MACs.  U = orth(A); S = U^H R U; e = tr R - tr S (the power outside the model).
            Deviance of the two blocks, the in-model block against S^ = U^H Q^ U and the out-of-model block
            against isotropic noise of free level:
                D = L (tr(S^-1 S) - ln det(S^-1 S) - k) + L (16-k) (rho - 1 - ln rho),  rho = e / (16-k)
            (z_out = (e - (16-k)) / sqrt((16-k)/L) reported too: the out-of-model test alone).
- full    ~ 1,400 MACs more.  The Gaussian deviance L (tr(Q^-1 R) - ln det(Q^-1 R) - 16) (needs ln det R).
- grid    ~ 70,000 MACs, the detect stage's pass.  max over the grid of the GLRT for one more direction against
            the model, plus the in-model deviance.

Two scenarios on the 1-RB job stream:

- freq:  each slot's unused RBs in aligned groups of G RBs; one model fitted on the group's pooled R
         (L = n 168), scored on each RB in the group.
- time:  each RB's model is its last fresh fit (the last slot it was unused), scored on its R now.

The value of re-estimating an RB is its gain d1(Q, Q^model) - d1(Q, Q^fresh) (fresh: the golden on that RB's
own R).  A score is judged by the regret left when a budget's worth of RBs, the highest-scoring, are
re-estimated: the budget curve.  Also: detection of a real miss -- the true out-of-model power
lambda_max(P_perp (Q - I) P_perp) -- against its size, each score at 1% false alarm on RBs with nothing
missed.

    python -m examples.cov_nomp.checks.residual [--slots=40] [--scene=denver] [--group=8] [--persist=0] [--ue_persist=0.7]
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl

N = g.N
L1 = wl.SC * wl.SYM
EST = g.Nomp()


def fit(args):
    R, L = args
    r = EST.run(R, L)
    return r.u, r.v, r.p


def model(u, v, p):
    A = g.steer(np.asarray(u), np.asarray(v)).reshape(-1, N)            # (k, 16), rows a_i
    Q = np.eye(N, dtype=complex) + (A.T * np.asarray(p)) @ A.conj()
    return A, Q


def scores(R, L, A, Qh):
    k = A.shape[0]
    out = {}
    if k:
        U, _ = np.linalg.qr(A.T)                                          # (16, k)
        S = U.conj().T @ R @ U
        Sh = U.conj().T @ Qh @ U
        lam = np.linalg.eigvals(np.linalg.solve(Sh, S)).real
        d_in = L * np.sum(lam - 1 - np.log(lam))
        e = np.real(np.trace(R) - np.trace(S))
    else:
        d_in, e = 0.0, np.real(np.trace(R))
    m = N - k
    rho = e / m
    out["z_out"] = (e - m) / np.sqrt(m / L)
    out["cheap"] = d_in + L * m * (rho - 1 - np.log(rho))
    W = np.linalg.inv(Qh)
    lam = np.linalg.eigvals(W @ R).real
    out["full"] = L * np.sum(lam - 1 - np.log(lam))
    M = W @ R @ W
    G = EST.G
    x = np.real(np.einsum("di,ij,dj->d", G.conj(), M, G)) / np.real(np.einsum("di,ij,dj->d", G.conj(), W, G))
    J = L * (np.maximum(x, 1) - 1 - np.log(np.maximum(x, 1)))
    out["grid_out"] = J.max()
    out["grid"] = J.max() + d_in
    return out


def missed(Q, A):
    """The truth's largest eigenvalue outside the model's span: the power a fresh search could add."""
    if A.shape[0]:
        U, _ = np.linalg.qr(A.T)
        P = np.eye(N) - U @ U.conj().T
    else:
        P = np.eye(N)
    return np.linalg.eigvalsh(P @ (Q - np.eye(N)) @ P).max()


def evaluate(rows, label):
    d1m = np.array([r["d_model"] for r in rows])
    d1f = np.array([r["d_fresh"] for r in rows])
    nil = sum(r["nil"] for r in rows)
    gain = d1m - d1f
    fr = np.array([0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0])
    print(f"\n== {label}: {len(rows)} RB checks; regret (d1 / empty) with none re-estimated "
          f"{d1m.sum() / nil:.3f}, all {d1f.sum() / nil:.3f}; RBs better re-estimated {np.mean(gain > 0):.0%}")
    rng = np.random.default_rng(0)
    keys = ["z_out", "cheap", "full", "grid"]
    order = {k: np.argsort(-np.array([r[k] for r in rows])) for k in keys}
    order["random"] = rng.permutation(len(rows))
    order["oracle"] = np.argsort(-gain)
    print("re-estimated  " + "  ".join(f"{k:>7}" for k in order))
    curves = {}
    for k, o in order.items():
        c = []
        for f in fr:
            n = int(round(f * len(rows)))
            d = d1m.copy()
            d[o[:n]] = d1f[o[:n]]
            c.append(d.sum() / nil)
        curves[k] = c
    for i, f in enumerate(fr):
        print(f"{f:>11.0%}   " + "  ".join(f"{curves[k][i]:7.3f}" for k in order))
    # detection of a real miss, at 1% false alarm on RBs with nothing missed
    mx = np.array([r["missed"] for r in rows])
    null = mx < 0.05
    print(f"miss detection (P_FA 1% on the {null.sum()} RBs with lambda_miss < 0.05), by the miss's size "
          "lambda_miss (array power; per element = /16):")
    bins = [(0.05, 0.2), (0.2, 0.5), (0.5, 1), (1, 2), (2, 5), (5, 1e9)]
    keys = ["z_out", "grid_out"]
    print("lambda_miss   n    " + "  ".join(f"{k:>8}" for k in keys))
    for lo, hi in bins:
        sel = (mx >= lo) & (mx < hi)
        if not sel.any():
            continue
        line = f"{lo:>4.2g}-{hi:<6.3g} {sel.sum():4d}  "
        for k in keys:
            s = np.array([r[k] for r in rows])
            t = np.quantile(s[null], 0.99)
            line += f"  {np.mean(s[sel] > t):8.2f}"
        print(line)
    return curves


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    n_slots = int(args.get("slots", 40))
    group = int(args.get("group", 8))
    cfg = wl.NrConfig(scene=args.get("scene", "denver"), n_persist=int(args.get("persist", 0)),
                      persist=float(args.get("ue_persist", wl.NrConfig.persist)))
    _, _, jobs = wl.generate(cfg, n_slots, int(args.get("seed", 1)))
    print(f"{cfg.scene}: {len(jobs)} RB jobs over {n_slots} slots; {cfg.n_persist} persistent interferers, "
          f"UE allocations kept with probability {cfg.persist}")
    # fresh fits of every RB, and pooled fits of each slot's groups
    groups = {}
    for i, j in enumerate(jobs):
        groups.setdefault((j.slot, j.sb // group), []).append(i)
    pooled_keys = [k for k, v in groups.items() if len(v) >= 2]
    tasks = [(j.R, L1) for j in jobs] + \
            [(np.mean([jobs[i].R for i in groups[k]], axis=0), L1 * len(groups[k])) for k in pooled_keys]
    with Pool(2) as pool:
        fits = pool.map(fit, tasks, chunksize=16)
    fresh = fits[:len(jobs)]
    pooled = dict(zip(pooled_keys, fits[len(jobs):]))

    def row(j, m, f):
        A, Qh = model(*m)
        _, Qf = model(*f)
        r = scores(j.R, L1, A, Qh)
        r.update(d_model=g.log_eig_dist(j.Q, Qh)[0], d_fresh=g.log_eig_dist(j.Q, Qf)[0],
                 nil=g.log_eig_dist(j.Q, np.eye(N))[0], missed=missed(j.Q, A))
        return r

    freq = [row(jobs[i], pooled[k], fresh[i]) for k in pooled_keys for i in groups[k]]
    evaluate(freq, f"freq: model from the pooled R of its {group}-RB group, same slot")
    last, time_rows = {}, []
    for i, j in enumerate(jobs):                   # jobs are in slot order
        if j.sb in last:
            time_rows.append(row(j, fresh[last[j.sb]], fresh[i]) | {"age": j.slot - jobs[last[j.sb]].slot})
        last[j.sb] = i
    ages = np.array([r["age"] for r in time_rows])
    print(f"\ntime: model age in slots, median {np.median(ages):.0f}, 90th {np.quantile(ages, 0.9):.0f}")
    evaluate(time_rows, "time: model from the RB's last fresh fit")


if __name__ == "__main__":
    main()
