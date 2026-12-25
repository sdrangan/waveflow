"""policy.py -- the host's policy, untimed: which covariances to pool and estimate, scored on regret against work.

Our reference design's side of the bench (bench/: the workload, the golden, the scorer).  Each slot the policy
turns that slot's raw per-RB covariances into estimates -- jobs for the device -- and publishes each model to
the RBs it covers.  The estimates are the golden's; the timing is a fixed lag (a slot's models are published
``lag`` slots after its covariances land, 1 by default: within the next slot).  Each policy is charged its
**work**, the ring's complex MACs (``Work.ring_macs``) plus scoring, so policies are compared as regret against
work; the timed device comes in through the pysim.

**Uniform.**  The 273 RBs in ``B`` equal intervals; each interval's covariance is the mean of its RBs' raw ``R``
folded into its running average with weight ``w`` on the past, ``R = w Prev + (1 - w) C``,
``L_eff = 1 / (w^2 / L_prev + (1 - w)^2 / L_C)``.  One estimate an interval a slot -- cold, or with ``warm``,
started from the interval's last model.

**Adaptive.**  A partition carried from slot to slot, starting from ``B0`` equal intervals.  Each slot every RB is
scored against its interval's model (the cheap two-block deviance, about 1,000 MACs an RB, per degree of
freedom), and each interval, by its mean score:

* above ``t_split`` (and wider than one RB, and the partition under ``b_max``): split where the scores divide
  best, each half searched afresh, warm from the parent;
* above ``t_full``: searched afresh, warm, its average restarted;
* above ``t_track``: tracked -- its directions refined and pruned, no grid search -- its average continued;
* otherwise kept, its average continued.

Then neighbours that were kept or tracked and whose models agree (``d1`` between them under ``merge_tol``) are
merged, the wider one's model kept.

    python -m examples.cov_nomp.policy [--slots=30] [--scene=denver] [--persist=3] [--ue_persist=0.7] [--snap=2]
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from multiprocessing import Pool

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl
from examples.cov_nomp.bench.scorer import DownstreamTask, Scorer, model_cov

N = g.N
EST = g.Nomp()
EMPTY = (np.zeros(0), np.zeros(0), np.zeros(0))


def _fit(args):
    R, L, init, search = args
    r = EST.run(R, max(1, int(round(L))), init=init, search=search)
    return (r.u, r.v, r.p), r.work.ring_macs()


def score_rbs(Rs: np.ndarray, L: float, model) -> np.ndarray:
    """The cheap score of each raw covariance in *Rs* (n, 16, 16) against *model*: the deviance of the model's
    two blocks -- inside its directions' span against the model, outside against white noise of free level --
    per degree of freedom (k^2 + 1).  About 1,000 MACs an RB (``score_macs``)."""
    u, v, p = model
    k = len(u)
    Rs = Rs.astype(complex)
    tr = np.real(np.einsum("nii->n", Rs))
    if k:
        A = g.steer(np.asarray(u), np.asarray(v)).reshape(-1, N)
        U, _ = np.linalg.qr(A.T)
        Qh = model_cov(u, v, p)
        Sh = U.conj().T @ Qh @ U
        S = np.einsum("ia,nij,jb->nab", U.conj(), Rs, U)
        lam = np.linalg.eigvals(np.linalg.solve(Sh[None], S)).real
        lam = np.clip(lam, 1e-9, None)
        d_in = L * np.sum(lam - 1 - np.log(lam), axis=1)
        e = tr - np.real(np.einsum("naa->n", S))
    else:
        d_in, e = 0.0, tr
    m = N - k
    rho = np.clip(e / m, 1e-9, None)
    return (d_in + L * m * (rho - 1 - np.log(rho))) / (k * k + 1)


def score_macs(k: int) -> int:
    return N * N * max(k, 1) + N * k * k


@dataclass
class Run:
    task: DownstreamTask
    work: np.ndarray                 #: ring MACs a slot
    jobs: np.ndarray                 #: estimates a slot (searches, tracks)
    intervals: np.ndarray            #: intervals a slot
    extra: dict = field(default_factory=dict)


def _avg(prev, Lp, C, Lc, w):
    if prev is None or w == 0:
        return C, Lc
    return w * prev + (1 - w) * C, 1.0 / (w ** 2 / Lp + (1 - w) ** 2 / Lc)


def uniform(frames: wl.Frames, B: int, w: float, warm: bool = False, lag: float = 1.0, pool=None) -> Run:
    S = frames.R.shape[0]
    edges = np.linspace(0, wl.N_RB, B + 1).round().astype(int)
    task = DownstreamTask()
    work, jobs = np.zeros(S), np.zeros(S)
    state = [dict(R=None, L=None, m=EMPTY) for _ in range(B)]
    for t in range(S):
        args = []
        for b in range(B):
            r0, r1 = edges[b], edges[b + 1]
            st = state[b]
            st["R"], st["L"] = _avg(st["R"], st["L"], frames.R[t, r0:r1].astype(complex).mean(0),
                                    frames.L * (r1 - r0), w)
            args.append((st["R"], st["L"], st["m"] if warm else None, True))
        out = pool.map(_fit, args, chunksize=8) if pool else list(map(_fit, args))
        for b, (m, wk) in enumerate(out):
            state[b]["m"] = m
            task.publish(t + 1 + lag, range(edges[b], edges[b + 1]), m)
            work[t] += wk
        jobs[t] = B
    return Run(task, work, jobs, np.full(S, B))


@dataclass
class _Iv:
    r0: int
    r1: int
    R: np.ndarray = None
    L: float = None
    m: tuple = EMPTY


def adaptive(frames: wl.Frames, B0: int, b_max: int, w: float, t_track: float, t_full: float, t_split: float,
             merge_tol: float = 0.3, lag: float = 1.0, pool=None) -> Run:
    S = frames.R.shape[0]
    edges = np.linspace(0, wl.N_RB, B0 + 1).round().astype(int)
    ivs = [_Iv(int(edges[b]), int(edges[b + 1])) for b in range(B0)]
    task = DownstreamTask()
    work, jobs, nint = np.zeros(S), np.zeros(S), np.zeros(S)
    tiers = np.zeros(4)
    for t in range(S):
        Rt = frames.R[t]
        plan = []                                            # (interval, search?, restart average?)
        new = []
        for iv in ivs:
            if t == 0:
                new.append(iv)
                plan.append((iv, True, True))
                continue
            sc = score_rbs(Rt[iv.r0:iv.r1], frames.L, iv.m)
            work[t] += (iv.r1 - iv.r0) * score_macs(len(iv.m[0]))
            mean = sc.mean()
            if mean > t_split and iv.r1 - iv.r0 > 1 and len(ivs) + len(new) - len(plan) < b_max:
                c = np.cumsum(sc)
                n = len(sc)
                best, cut = -1.0, 1
                for i in range(1, n):                         # the cut that divides the scores best
                    a, b = c[i - 1] / i, (c[-1] - c[i - 1]) / (n - i)
                    gain = i * (n - i) * (a - b) ** 2
                    if gain > best:
                        best, cut = gain, i
                for lo, hi in ((iv.r0, iv.r0 + cut), (iv.r0 + cut, iv.r1)):
                    ch = _Iv(lo, hi, m=iv.m)
                    new.append(ch)
                    plan.append((ch, True, True))
                tiers[0] += 1
                continue
            new.append(iv)
            if mean > t_full:
                plan.append((iv, True, True))
                tiers[1] += 1
            elif mean > t_track:
                plan.append((iv, False, False))
                tiers[2] += 1
            else:
                plan.append((iv, None, False))
                tiers[3] += 1
        ivs = new
        args, which = [], []
        for iv, search, restart in plan:
            C, Lc = Rt[iv.r0:iv.r1].astype(complex).mean(0), frames.L * (iv.r1 - iv.r0)
            iv.R, iv.L = (C, Lc) if restart else _avg(iv.R, iv.L, C, Lc, w)
            if search is None:
                continue
            args.append((iv.R, iv.L, iv.m if len(iv.m[0]) else None, search))
            which.append(iv)
        out = pool.map(_fit, args, chunksize=4) if pool else list(map(_fit, args))
        for iv, (m, wk) in zip(which, out):
            iv.m = m
            work[t] += wk
            task.publish(t + 1 + lag, range(iv.r0, iv.r1), m)
        jobs[t] = len(args)
        # merge neighbours that were kept or tracked and agree
        changed = {id(iv) for iv, search, _ in plan if search}
        merged = [ivs[0]]
        for iv in ivs[1:]:
            a = merged[-1]
            if id(a) not in changed and id(iv) not in changed and \
                    g.log_eig_dist(model_cov(*a.m), model_cov(*iv.m))[0] < merge_tol:
                wa, wb = a.r1 - a.r0, iv.r1 - iv.r0
                keep = a.m if wa >= wb else iv.m
                R = (wa * a.R + wb * iv.R) / (wa + wb) if a.R is not None and iv.R is not None else None
                L = (a.L or 0) + (iv.L or 0)
                m = _Iv(a.r0, iv.r1, R, L, keep)
                merged[-1] = m
                changed.add(id(m))                           # one merge a pair a slot
                task.publish(t + 1 + lag, range(m.r0, m.r1), keep)
            else:
                merged.append(iv)
        ivs = merged
        nint[t] = len(ivs)
    return Run(task, work, jobs, nint, {"tiers": tiers / max(tiers.sum(), 1)})


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    S = int(args.get("slots", 30))
    cfg = wl.NrConfig(scene=args.get("scene", "denver"), n_persist=int(args.get("persist", 3)),
                      persist=float(args.get("ue_persist", 0.7)), snap_symbols=int(args.get("snap", 2)))
    ues, slots, _ = wl.generate(cfg, S, 1)
    frames = wl.rb_frames(cfg, ues, slots, 1)
    scorer = Scorer(frames)
    warmup = 6
    scored = range(warmup, S)
    print(f"{cfg.scene}, {cfg.n_persist} persistent interferers, UE allocations kept w.p. {cfg.persist}, "
          f"L = {frames.L} snapshots an RB a slot; {S} slots, scored from {warmup}; published 1 slot after")
    nil = scorer.regret(lambda s, rb: None, scored)
    print(f"floor (best 3-direction fit) {nil['floor']:.3f}; regret of reporting nothing {nil['regret']:.3f}")
    print(f"{'policy':<44} {'kMAC/slot':>9} {'jobs':>5} {'ivals':>5} | {'d=0':>6} {'d=1':>6}")

    def show(name, run):
        w = run.work[warmup:].mean() / 1e3
        r = [scorer.regret(run.task.in_force(d), scored)["regret"] for d in (0, 1)]
        tiers = run.extra.get("tiers")
        t = "" if tiers is None else "  split/full/track/keep " + "/".join(f"{x:.2f}" for x in tiers)
        print(f"{name:<44} {w:9.0f} {run.jobs[warmup:].mean():5.0f} {run.intervals[warmup:].mean():5.0f} | "
              f"{r[0]:6.3f} {r[1]:6.3f}{t}", flush=True)

    with Pool(2) as pool:
        for B in (32, 64, 128, 273):
            for w in (0.0, 0.5, 0.8):
                show(f"uniform B={B} w={w}", uniform(frames, B, w, pool=pool))
                show(f"uniform B={B} w={w} warm", uniform(frames, B, w, warm=True, pool=pool))
        for b_max in (64, 128, 273):
            for w in (0.0, 0.5, 0.8):
                for th in ((1.5, 3.0, 6.0), (2.0, 5.0, 10.0), (3.0, 8.0, 16.0)):
                    show(f"adaptive B0=32 max={b_max} w={w} t={th}",
                         adaptive(frames, 32, b_max, w, *th, pool=pool))


if __name__ == "__main__":
    main()
