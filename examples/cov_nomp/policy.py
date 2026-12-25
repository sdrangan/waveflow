"""policy.py -- the host's policy, untimed: which covariances to pool and estimate, scored on regret.

Our reference design's side of the bench (bench/: the workload, the golden, the scorer).  Each slot the
policy turns that slot's raw per-RB covariances into a budget of estimates -- jobs for the device -- and
publishes each model to the RBs it covers.  Here the estimates are the golden's and the timing is a fixed
lag: a slot's models are published ``lag`` slots after its covariances land (1: within the next slot).  The
timed device comes in through the pysim; this is the frontier it is measured against.

**Uniform.**  The 273 RBs in ``B`` equal intervals; each interval's covariance is the mean of its RBs' raw
``R`` folded into the interval's running average with weight ``w`` on the past,
``R = w Prev + (1 - w) C`` and ``L_eff = 1 / (w^2 / L_prev + (1 - w)^2 / L_C)``; one estimate an interval a
slot.  ``B`` is the budget.

    python -m examples.cov_nomp.policy [--slots=40] [--scene=denver] [--persist=3] [--ue_persist=0.7]
"""
from __future__ import annotations

import itertools
import sys
from multiprocessing import Pool

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl
from examples.cov_nomp.bench.scorer import DownstreamTask, Scorer

EST = g.Nomp()


def _fit(args):
    R, L = args
    r = EST.run(R, int(round(L)))
    return r.u, r.v, r.p


def uniform(frames: wl.Frames, B: int, w: float, lag: float = 1.0, processes: int = 2) -> DownstreamTask:
    """The uniform policy over every slot of *frames*: a :class:`DownstreamTask` holding what it published."""
    S = frames.R.shape[0]
    edges = np.linspace(0, wl.N_RB, B + 1).round().astype(int)
    tasks, meta = [], []
    for b in range(B):
        r0, r1 = edges[b], edges[b + 1]
        prev, Lp = None, None
        for t in range(S):
            C = frames.R[t, r0:r1].astype(complex).mean(axis=0)
            Lc = frames.L * (r1 - r0)
            if prev is None or w == 0:
                R, L = C, Lc
            else:
                R, L = w * prev + (1 - w) * C, 1.0 / (w ** 2 / Lp + (1 - w) ** 2 / Lc)
            prev, Lp = R, L
            tasks.append((R, L))
            meta.append((t, r0, r1))
    if processes > 1:
        with Pool(processes) as pool:
            fits = pool.map(_fit, tasks, chunksize=32)
    else:
        fits = list(map(_fit, tasks))
    task = DownstreamTask()
    for (t, r0, r1), m in sorted(zip(meta, fits), key=lambda x: x[0][0]):
        task.publish(t + 1 + lag, range(r0, r1), m)
    return task


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    S = int(args.get("slots", 40))
    cfg = wl.NrConfig(scene=args.get("scene", "denver"), n_persist=int(args.get("persist", 3)),
                      persist=float(args.get("ue_persist", 0.7)))
    ues, slots, _ = wl.generate(cfg, S, 1)
    frames = wl.rb_frames(cfg, ues, slots, 1)
    scorer = Scorer(frames)
    warm = 6
    scored = range(warm, S)
    print(f"{cfg.scene}, {cfg.n_persist} persistent interferers, UE allocations kept w.p. {cfg.persist}; "
          f"{S} slots, scored from slot {warm}; published 1 slot after the covariances land")
    res = scorer.regret(lambda s, rb: None, scored)
    print(f"the best 3-direction fit leaves {res['floor']:.3f} of the empty report; regret of reporting nothing "
          f"{res['regret']:.3f}")
    print(f"{'B':>4} {'w':>5} | {'regret d=0':>10} {'d=1':>6} {'d=2':>6}")
    for B, w in itertools.product((16, 32, 64, 128, 273), (0.0, 0.5, 0.8, 0.95)):
        task = uniform(frames, B, w)
        r = [scorer.regret(task.in_force(d), scored)["regret"] for d in (0, 1, 2)]
        print(f"{B:>4} {w:>5.2f} | {r[0]:10.3f} {r[1]:6.3f} {r[2]:6.3f}", flush=True)


if __name__ == "__main__":
    main()
