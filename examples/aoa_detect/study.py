"""study.py -- step 4: the whole DUT on the timing workload, scored against the truth, and the per-block
proxies it is compared with (``docs/examples/aoa_detect/results.md``).

For one design point (the pools' sizes, the systolic array's side) on one workload:

* **the metrics** (``problem.md``, kept separate): missed detections, false alarms, early stops, the
  angular error, the SNR at 90% detection, and the **detection latency** -- from the arrival of an
  emitter's first block to its arrival result message, in cycles;
* **the timing loss**: the same samples through the float golden, the fixed-point golden and the
  system, each miss attributed to its cause (:func:`~examples.aoa_detect.score.loss_split`);
* **the proxies**: what an analysis without the timed simulation predicts for a search's decision
  time, against pysim's --

  1. ``alone``: every search takes its time alone (the per-block analysis of ``timing.md``);
  2. ``poisson``: a queue of ``n_search`` units, a search's time each, fed by arrivals at the measured
     average rate, at random (Poisson) -- the average-rate model;
  3. ``trace``: the same queue fed by the notifications' actual times, so the bursts are in it but
     not the memory (no bank sharing, no reads slowed, no late reads);
  4. ``pysim``: the timed simulation.

    python -m examples.aoa_detect.study [--blocks 2000] [--points 1,1 2,1 4,2] [--seed 1]
"""
from __future__ import annotations

import argparse
import time
from dataclasses import dataclass, field

import numpy as np

from examples.aoa_detect.golden import AoaGolden, Decision, GoldenConfig
from examples.aoa_detect.schemas import Kind
from examples.aoa_detect.score import Score, loss_split, score, snr_at_pd
from examples.aoa_detect.system import BLOCK_CYCLES, AoaSystem
from examples.aoa_detect.units import systolic_cycles
from examples.aoa_detect.workload import Workload, timing_workload


def system_decisions(s: AoaSystem) -> list[Decision]:
    """The system's result messages as the golden's :class:`Decision` records (the direction from the
    grid, the SNR estimate from the stored power), so :func:`score` takes either."""
    g = s.golden
    out = []
    for m, _t in s.results:
        ell = int(m.ell)
        if m.kind == Kind.ARRIVAL:
            out.append(Decision(int(m.channel), int(m.block), "arrival", ell, float(g.grid_phi[ell]),
                                float(g.grid_eps[ell]), g.gamma_hat(int(m.p), ell)))
        else:
            out.append(Decision(int(m.channel), int(m.block), "departure", ell))
    return out


def detection_latency(s: AoaSystem, truth, n_blocks: int) -> np.ndarray:
    """Per detected emitter: cycles from its first block's arrival to its first arrival result."""
    first: dict[int, list] = {}
    for m, t in s.results:
        if m.kind == Kind.ARRIVAL:
            first.setdefault(int(m.channel), []).append((int(m.block), t))
    out = []
    for e in truth:
        if e.start >= n_blocks or e.start not in s.block_in:
            continue
        end = n_blocks if e.end is None else min(e.end, n_blocks)
        hits = [t for b, t in first.get(e.channel, []) if e.start <= b < end]
        if hits:
            out.append(min(hits) - s.block_in[e.start])
    return np.array(out)


def queue_waits(arrivals: np.ndarray, servers: int, service: float) -> np.ndarray:
    """First-come first-served, *servers* identical units, a deterministic *service*: each job's wait."""
    free = np.zeros(servers)
    waits = np.empty(len(arrivals))
    for i, a in enumerate(np.sort(arrivals)):
        k = int(np.argmin(free))
        start = max(a, free[k])
        waits[i] = start - a
        free[k] = start + service
    return waits


@dataclass
class Point:
    """One design point's results."""

    n_search: int
    n_check: int
    A: int
    blocks: int
    n_banks: int = 4
    catch_up: bool = False
    front: str = "per_bank"
    lanes: int | None = None
    R: int = 8
    n_cred: int = 16
    wall_s: float = 0.0
    counts: dict = field(default_factory=dict)
    score: Score | None = None
    snr90_db: float = float("nan")
    snr90_fixed_db: float = float("nan")
    pd10_fixed: float = float("nan")
    timing_misses: int = 0
    recovered: int = 0
    latency: np.ndarray = field(default_factory=lambda: np.zeros(0))
    search_time: dict = field(default_factory=dict)     # proxy name -> decision times (cycles)


def run_point(n_search: int, n_check: int, A: int = 8, n_blocks: int = 2000, seed: int = 1,
              blocks=None, truth=None, n_banks: int = 4, catch_up: bool = False,
              front: str = "per_bank", lanes: int | None = None, R: int = 8,
              n_cred: int = 16) -> Point:
    """One design point on the timing workload (or on *blocks* with their *truth*)."""
    if blocks is None:
        w = Workload(timing_workload(seed=seed))
        blocks = list(w.blocks(n_blocks))
        truth = w.finish()
    n_blocks = len(blocks)
    c = GoldenConfig()
    n_rx = c.n_rx
    gf = AoaGolden(GoldenConfig(fixed=False))
    gf.run(blocks)
    gx = AoaGolden(GoldenConfig())
    gx.run(blocks)
    t0 = time.time()
    s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=n_search, n_check=n_check, A=A,
                  n_banks=n_banks, catch_up=catch_up, front=front, lanes=lanes, R=R,
                  n_cred=n_cred)
    s.run(blocks, tail_blocks=40)
    p = Point(n_search, n_check, A, n_blocks, wall_s=time.time() - t0, n_banks=n_banks,
              catch_up=catch_up, front=front, lanes=lanes, R=R, n_cred=n_cred)
    p.counts = {**s.ctl.counts, **{f"cap_{k}": v for k, v in s.cap.counts.items()}}
    sf, sx = score(gf.decisions, truth, n_blocks, n_rx), score(gx.decisions, truth, n_blocks, n_rx)
    p.score = score(system_decisions(s), truth, n_blocks, n_rx)
    split = loss_split(sf, sx, p.score)
    p.timing_misses, p.recovered = split.timing, split.recovered
    p.snr90_db, p.snr90_fixed_db = snr_at_pd(p.score), snr_at_pd(sx)
    p.pd10_fixed = _pd_above(sx, 10.0)
    p.latency = detection_latency(s, truth, n_blocks)

    # the proxies, for a search's decision time from its block's arrival
    jobs = [r for r in s.ctl.job_log if r[0] == Kind.ARRIVAL and r[4] is not None]
    pysim = np.array([r[4] - s.block_in[r[2]] for r in jobs])
    notified = np.array([r[3] for r in jobs])
    lay = s.cap.layout
    read_alone = (min(u.log[0][2] - u.log[0][1] for u in s.units["search"] if u.log) * s.clk.freq
                  if any(u.log for u in s.units["search"]) else 1228.0)
    service = read_alone + systolic_cycles(lay.n_rx, lay.B, c.L, A, lanes)       # read alone + compute
    alone = float(pysim.min()) if len(pysim) else float("nan")      # nothing else running
    lead = alone - service                                          # the block's end, the controller
    rng = np.random.default_rng(seed)
    span = n_blocks * BLOCK_CYCLES
    poisson = np.sort(rng.uniform(0, span, size=len(jobs)))         # the same count, at random
    p.search_time = {
        "alone": np.full(len(jobs), alone),
        "poisson": lead + service + queue_waits(poisson, n_search, service),
        "trace": lead + service + queue_waits(notified, n_search, service),
        "pysim": pysim,
    }
    return p


def _pd_above(sc: Score, snr_db: float) -> float:
    """The fraction detected among emitters above *snr_db* per element: well above the detection
    limit, so a miss there is not the SNR's."""
    snr, det = np.asarray(sc.emitter_snr_db), np.asarray(sc.emitter_detected, dtype=bool)
    m = snr > snr_db
    return float(det[m].mean()) if m.any() else float("nan")


def summary(p: Point) -> dict:
    sc = p.score
    q = {k: (float(np.median(v)), float(np.percentile(v, 90)), float(np.percentile(v, 99)), float(v.max()))
         for k, v in p.search_time.items() if len(v)}
    return {
        "pools": (p.n_search, p.n_check), "A": p.A, "lanes": p.lanes, "R": p.R, "n_cred": p.n_cred, "n_banks": p.n_banks, "catch_up": p.catch_up, "front": p.front, "blocks": p.blocks, "wall_s": round(p.wall_s, 1),
        "emitters": sc.emitters, "detected": sc.detected, "false_alarms": sc.false_alarms,
        "early_stops": sc.early_stops, "late": p.counts["late"], "dropped": p.counts["cap_dropped"],
        "timing_misses": p.timing_misses,
        "pd_above_10db": round(_pd_above(sc, 10.0), 4), "pd_above_10db_fixed": round(p.pd10_fixed, 4),
        "snr90_db": round(p.snr90_db, 2),
        "snr90_fixed_db": round(p.snr90_fixed_db, 2),
        "angle_err_med_deg": round(float(np.median(sc.angle_err_deg)), 2) if sc.angle_err_deg else None,
        "latency_med_p90_max": tuple(round(float(f(p.latency)), 0) for f in
                                     (np.median, lambda a: np.percentile(a, 90), np.max)),
        "search_time_med_p90_p99_max": {k: tuple(round(x) for x in v) for k, v in q.items()},
    }


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--blocks", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--A", type=int, default=8)
    ap.add_argument("--banks", type=int, default=4)
    ap.add_argument("--R", type=int, default=8, help="ring slots")
    ap.add_argument("--cred", type=int, default=16, help="notification credits")
    ap.add_argument("--lanes", type=int, default=None, help="the array's output lanes (default: A)")
    ap.add_argument("--front", default="per_bank", choices=["per_bank", "shared"],
                    help="the ring's windows each on a crossbar port, or behind one adaptor (the RTL's)")
    ap.add_argument("--catch-up", action="store_true", help="the capture's catch-up notifications")
    ap.add_argument("--no-pulse", action="store_true", help="the timing workload without pulsing episodes")
    ap.add_argument("--points", nargs="+", default=["1,1", "2,1", "2,2", "4,2"])
    a = ap.parse_args(argv)
    w = Workload(timing_workload(seed=a.seed, **({"p_pulse_enter": 0.0} if a.no_pulse else {})))
    blocks = list(w.blocks(a.blocks))
    truth = w.finish()
    for pt in a.points:
        ns, nc = (int(v) for v in pt.split(","))
        print(summary(run_point(ns, nc, a.A, blocks=blocks, truth=truth, seed=a.seed,
                                n_banks=a.banks, catch_up=a.catch_up, front=a.front,
                                lanes=a.lanes, R=a.R, n_cred=a.cred)), flush=True)


if __name__ == "__main__":
    main()
