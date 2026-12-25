"""scorer.py -- the downstream task's score: regret on the RBs our cell uses, at the time of use.

A model is a few directions and powers, ``(u, v, p)``; its covariance ``Q(theta) = I + sum p a a^H``.  For
the RBs our cell uses in slot ``s``, the downstream task takes at the end of slot ``s - d`` the latest model
published for each, and the score is the regret (metric.md)::

    regret = sum_used [d1(Q, Q(theta)) - d1(Q, Q(theta*))] / sum_used d1(Q, I)

with ``theta*`` the best ``K_max``-direction fit to the truth (the golden with a generous budget), frozen per
(slot, RB), and an RB with nothing published scored as the empty report.  Time is in slots: slot ``t`` spans
``[t, t + 1)``, its covariances land at ``t + 1``, and the use for slot ``s`` is at ``s - d + 1``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench.workload import Frames

N = g.N
BEST = g.Params(newton_max=20, refine_rounds=3, refine_newton=5)


def model_cov(u, v, p) -> np.ndarray:
    """``I + sum p a a^H`` for a model."""
    u, v, p = (np.atleast_1d(np.asarray(x, float)) for x in (u, v, p))
    A = g.steer(u, v).reshape(-1, N)
    return np.eye(N, dtype=complex) + (A.T * p) @ A.conj()


def _best(args):
    Q, k_max = args
    r = g.Nomp(g.Params(**{**BEST.__dict__, "k_max": k_max})).run(Q, 10 ** 6, thr=1e-6)
    return g.log_eig_dist(Q, r.Q())[0]


@dataclass
class Scorer:
    """Scores published models against a :class:`Frames`' truth."""
    frames: Frames
    k_max: int = 3
    processes: int = 2
    _best: dict = field(default_factory=dict)

    def nil(self, s: int, rb: int) -> float:
        return g.log_eig_dist(self.frames.Q[s, rb], np.eye(N))[0]

    def prepare(self, cells) -> None:
        """Fit ``theta*`` for each (slot, RB) in *cells* not yet fitted."""
        todo = [c for c in cells if c not in self._best]
        if not todo:
            return
        args = [(self.frames.Q[s, rb], self.k_max) for s, rb in todo]
        if self.processes > 1:
            from multiprocessing import Pool
            with Pool(self.processes) as pool:
                out = pool.map(_best, args, chunksize=64)
        else:
            out = list(map(_best, args))
        self._best.update(zip(todo, out))

    def used_cells(self, slots) -> list:
        return [(s, int(rb)) for s in slots for rb in np.flatnonzero(self.frames.used[s])]

    def regret(self, in_force, slots) -> dict:
        """*in_force(s, rb)*: the model the task holds for RB ``rb`` when slot ``s`` is used -- ``(u, v, p)``,
        or ``None`` (the empty report).  Returns the normalized regret over the used RBs of *slots*, its
        per-slot values, and the floor (the best fit's own normalized d1)."""
        cells = self.used_cells(slots)
        self.prepare(cells)
        num = den = floor = 0.0
        per = {}
        for s, rb in cells:
            Q = self.frames.Q[s, rb]
            m = in_force(s, rb)
            d = g.log_eig_dist(Q, model_cov(*m))[0] if m is not None and len(np.atleast_1d(m[0])) else self.nil(s, rb)
            nil = self.nil(s, rb)
            num += d - self._best[(s, rb)]
            den += nil
            floor += self._best[(s, rb)]
            a = per.setdefault(s, [0.0, 0.0])
            a[0] += d - self._best[(s, rb)]
            a[1] += nil
        return {"regret": num / den, "floor": floor / den, "per_slot": {s: a / b for s, (a, b) in per.items()}}


class DownstreamTask:
    """The task's state: the latest model published for each RB, with its arrival time (slots)."""

    def __init__(self):
        self.pubs: dict[int, list] = {}          # rb -> [(time, model)] in arrival order

    def publish(self, time: float, rbs, model) -> None:
        for rb in rbs:
            self.pubs.setdefault(int(rb), []).append((float(time), model))

    def in_force(self, d: int):
        """The model held for RB ``rb`` at the use of slot ``s`` (time ``s - d + 1``)."""
        def f(s, rb):
            t_use = s - d + 1
            best = None
            for t, m in self.pubs.get(rb, ()):
                if t <= t_use:
                    best = m
            return best
        return f
