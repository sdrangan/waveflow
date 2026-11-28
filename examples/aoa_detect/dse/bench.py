"""bench.py -- the benchmark: how much of the true Pareto front a method finds, for what it spends.

Three objectives, all minimized (``oracle.py``): ``loss`` (the fraction of the fixed-point golden's
detections the system misses), ``p99`` (a search's decision time, 99th percentile, cycles) and ``util``
(the tightest resource on the part).  A design that does not fit is out.

**The reference front** is the truth sweep's Pareto front over the whole space (``sweep.py``).  A method
proposes designs in its order of preference; each proposal is a **truth evaluation**, what an RTL
simulation of the trace would be, and costs ``oracle.cost_seconds``.  After ``k`` proposals its front is
the Pareto front of the truth results it has; its **score** is that front's hypervolume over the
reference's (1: the whole front found).

The methods:

* ``proxy``: the per-block analyst.  For each design it predicts, from the golden's job rates and the
  per-block times (a read of 256 or 1,024 words, the compute), whether every pool and the ring's port are
  under 100% busy.  If so it predicts no loss, and a decision time equal to a search's time alone.  It
  proposes the designs it predicts lossless, by predicted latency then cost.  It sees no reason for
  catch-up, a deeper ring or more credits, so it takes the cheapest: no catch-up, ``R = 4``, 4 credits.
* ``pysim``: sweeps the space in the designer's pysim (``sweep.py --model pysim``: its wall time is its
  cost), and proposes its own front, spread out by hypervolume contribution, then the rest by Pareto rank.
* ``random``: random designs that fit (averaged over 50 orders) -- an RTL-only flow without a model.

    python -m examples.aoa_detect.dse.bench
"""
from __future__ import annotations

import argparse
import json
from itertools import pairwise

import numpy as np

from examples.aoa_detect.dse.oracle import (
    XSIM_CYCLES_PER_S,
    _load,
    cost_seconds,
    workload,
)
from examples.aoa_detect.dse.space import Design, designs, resources
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.system import BLOCK_CYCLES
from examples.aoa_detect.units import TAIL_CYCLES, systolic_cycles

#: The hypervolume's reference point: (loss, p99 cycles, util).
REF = (0.5, 30_000.0, 1.0)
OBJ = ("loss", "p99", "util")


# --- the Pareto front and its hypervolume -----------------------------------------------------------


#: The cost axis: ``"max"``, the tightest resource's utilization (what decides whether it fits), or
#: ``"sum"``, the fractions of the DSPs, the URAM and the LUTs added (so every resource counts).
COST = {"mode": "max"}
PART = {"dsp": 4272, "uram": 80, "lut": 425_280}


def cost_of(r: dict) -> float:
    if COST["mode"] == "sum":
        return sum(float(r[k]) / v for k, v in PART.items())
    return float(r["util"])


def objectives(r: dict) -> tuple[float, float, float]:
    return (float(r["loss"]), float(r["p99"]), cost_of(r))


def ref() -> tuple:
    """The reference point, (loss, p99 cycles, cost): the cost's reference 1 (max) or 2 (sum)."""
    return (REF[0], REF[1], 2.0 if COST["mode"] == "sum" else REF[2])


def pareto(points: list[tuple]) -> list[int]:
    """Indices of the non-dominated points (all objectives minimized)."""
    P = np.asarray(points, dtype=float)
    keep = []
    for i, p in enumerate(P):
        dom = np.all(P <= p, axis=1) & np.any(P < p, axis=1)
        if not dom.any():
            keep.append(i)
    return keep


def hv2(points: np.ndarray, ref: tuple) -> float:
    pts = sorted((x, y) for x, y in points if x < ref[0] and y < ref[1])
    hv, best_y = 0.0, ref[1]
    for k, (x, y) in enumerate(pts):
        if y < best_y:
            x_next = ref[0]
            for x2, y2 in pts[k + 1:]:
                if y2 < y:
                    x_next = x2
                    break
            hv += (x_next - x) * (ref[1] - y)
            best_y = y
    return hv


def hypervolume(points: list[tuple], ref: tuple | None = None) -> float:
    """The exact hypervolume of *points* (3 objectives, minimized) up to *ref*, normalized by *ref*."""
    ref = ref if ref is not None else globals()["ref"]()
    P = np.asarray([p for p in points if all(p[i] < ref[i] for i in range(3))], dtype=float)
    if not len(P):
        return 0.0
    P = P / np.asarray(ref)
    r = (1.0, 1.0, 1.0)
    zs = np.unique(np.append(P[:, 2], r[2]))
    hv = 0.0
    for z0, z1 in pairwise(zs):
        hv += (z1 - z0) * hv2(P[P[:, 2] <= z0][:, :2], r[:2])
    return hv


# --- the methods' orders of proposal ---------------------------------------------------------------


def proxy_order(wl: str = "timing") -> list[Design]:
    blocks, _truth, _ = workload(wl=wl)
    g = AoaGolden(GoldenConfig())
    g.run(blocks)
    n = len(blocks)
    s_rate = sum(1 for _b, _c, k in g.jobs if k == "search") / n      # jobs a block
    c_rate = sum(1 for _b, _c, k in g.jobs if k == "check") / n
    rows = []
    for d in designs():
        if d.catch_up or d.R != 4 or d.n_cred != 4:                    # no reason for more
            continue
        res = resources(d)
        if res["util"] > 1:
            continue
        read = 1228 if d.n_banks == 4 else 256 + 60                   # a block alone, cycles
        search = read + systolic_cycles(16, 256, 256, d.A)
        check = read + TAIL_CYCLES
        rho = (s_rate * search / d.n_search / BLOCK_CYCLES, c_rate * check / d.n_check / BLOCK_CYCLES,
               (s_rate + c_rate) * read / BLOCK_CYCLES)
        if max(rho) < 1.0:
            rows.append((search + 35, cost_of(res), d))
    return [d for *_x, d in sorted(rows, key=lambda r: (r[0], r[1]))]


def pysim_order(wl: str = "timing", model: str = "pysim") -> list[Design]:
    have = {k[0]: r for k, r in _load(model, wl).items()}
    rs = [have[d.key] for d in designs() if d.key in have and have[d.key]["fits"]]
    order, rest = [], list(range(len(rs)))
    pts = [objectives(r) for r in rs]
    while rest:                                       # peel the fronts, rank by rank
        front = [rest[i] for i in pareto([pts[j] for j in rest])]
        chosen: list[int] = []
        while front:                                  # spread each by hypervolume contribution
            best = max(front, key=lambda j: hypervolume([pts[i] for i in chosen + [j]]))
            chosen.append(best)
            front.remove(best)
        order += chosen
        rest = [j for j in rest if j not in chosen]
    return [Design(**rs[j]["design"]) for j in order]


def random_orders(n: int = 50, seed: int = 0) -> list[list[Design]]:
    fit = [d for d in designs() if resources(d)["util"] <= 1]
    rng = np.random.default_rng(seed)
    return [[fit[i] for i in rng.permutation(len(fit))] for _ in range(n)]


# --- scoring -------------------------------------------------------------------------------------


#: The resource levels of the budget score: the largest fraction of any resource type (Ali's metric).
CAPS = (0.25, 0.3, 0.5, 0.75, 1.0)


def best_under_caps(order: list[Design], truth: dict, k: int, caps=CAPS, max_loss: float = 0.01) -> list:
    """The **budget score** of a method's first *k* designs: at each resource level, the lowest p99
    among the designs it proposed that fit under the level and lose at most *max_loss*, and the lowest
    loss under it -- ``[(p99 | None, loss | None), ...]``.  The agent proposes *k* designs without
    running RTL; the designs are run (here, in truth) and its best kept at each level."""
    out = []
    for c in caps:
        ok = [truth[d.key] for d in order[:k] if truth[d.key]["fits"] and truth[d.key]["util"] <= c]
        p = [r["p99"] for r in ok if r["loss"] <= max_loss]
        out.append((min(p) if p else None, min(r["loss"] for r in ok) if ok else None))
    return out



def score_order(order: list[Design], truth: dict, budgets) -> list[float]:
    ref_hv = hypervolume([objectives(r) for r in truth.values() if r["fits"]])
    out, seen = [], []
    for k in budgets:
        seen = [truth[d.key] for d in order[:k] if d.key in truth]
        pts = [objectives(r) for r in seen if r["fits"]]
        out.append(hypervolume(pts) / ref_hv if ref_hv else float("nan"))
    return out


def run(budgets=(1, 2, 4, 8, 16, 32, 64), wl: str = "timing", refs=None) -> dict:
    truth = {k[0]: r for k, r in _load("truth", wl).items()}
    pys = {k[0]: r for k, r in _load("pysim", wl).items()}
    fit_truth = [r for r in truth.values() if r["fits"]]
    front = [fit_truth[i] for i in pareto([objectives(r) for r in fit_truth])]
    truth_eval_s = len(workload(wl=wl)[0]) * BLOCK_CYCLES / XSIM_CYCLES_PER_S
    res = {
        "space": len(designs()), "fit": len(fit_truth), "reference_front": len(front),
        "truth_eval_s": truth_eval_s,
        "pysim_sweep_s": sum(cost_seconds(r) for r in pys.values()),
        "budgets": list(budgets),
        "workload": wl, "cost": COST["mode"], "ref": ref(),
        "proxy": score_order(proxy_order(wl), truth, budgets),
        "pysim": score_order(pysim_order(wl), truth, budgets),
        "random": list(np.mean([score_order(o, truth, budgets) for o in random_orders()], axis=0)),
        "front": sorted(({**r["design"], "loss": r["loss"], "p99": round(r["p99"]), "util": round(r["util"], 3),
                          "cost": round(cost_of(r), 3)}
                         for r in front), key=lambda x: x["cost"]),
    }
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workload", default="timing")
    ap.add_argument("--cost", default="max", choices=["max", "sum"])
    ap.add_argument("--ref", type=float, nargs=2, default=list(REF[:2]), metavar=("LOSS", "P99"),
                    help="the reference point's loss and p99 (default 0.5 30000)")
    a = ap.parse_args(argv)
    COST["mode"] = a.cost
    globals()["REF"] = (a.ref[0], a.ref[1], REF[2])
    print(json.dumps(run(wl=a.workload), indent=1, default=float))


if __name__ == "__main__":
    main()


__all__ = ["REF", "hypervolume", "pareto", "proxy_order", "pysim_order", "run", "score_order"]
