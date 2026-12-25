"""sense_ring.py -- the solver ring's timed pysim at symbol rate, on the scored policy's jobs.

The scored policy (sense_policy.run_scored) on the sensing workload chooses ``E`` intervals a symbol and hands
each averaged covariance to the device; here those jobs, each released when its symbol's data lands (a symbol is
~8,930 cycles at 250 MHz), run through the ring (solver.SolverRing) for each design.  The untimed policy assumed
a job's model is published one symbol after its data; the run says which designs keep that promise -- the
fraction of jobs done within a symbol -- and how late the rest are.  The timing is the ring's plan (solver.SEEDS).

    python -m examples.cov_nomp.sense_ring [--symbols=300] [--scene=denver]
"""
from __future__ import annotations

import itertools
import sys

import numpy as np

from examples.cov_nomp import sense_policy as sp
from examples.cov_nomp import solver as sv
from examples.cov_nomp.bench import sensing as se
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation

SYM_CYCLES = int(round(se.SYMBOL_S * sv.CLOCK_HZ))


def policy_jobs(cfg, n_scored: int, E: int, warm=False):
    n = sp.WARMUP + n_scored
    best = sp.collect_best(cfg, n)
    r = sp.run_scored((cfg, n, 64, 0.9, E, warm, 4.0, 32.0, 0, best, 8.0, True))
    stim = []
    for i, (s, R, L, _res) in enumerate(r["jobs"]):
        rel = (s - sp.WARMUP + 1) * SYM_CYCLES
        stim.append((rel, sv.JobHdr(tx_id=i % 65536, l_eff=L, k_max=3, niter=6, refine=1, deadline=0), R))
    return stim, r


def run(stim, **design):
    ring = sv.SolverRing(name="ring", sim=Simulation(), stim=stim, **design)
    sysm = harness(ring, workload="test")
    sysm.run()
    done = {tx: t for tx, t, *_ in sysm.dut().update.done_log}
    if len(done) != len(stim):
        raise RuntimeError(f"{len(stim) - len(done)} jobs never finished")
    lat = np.array([(done[int(h.tx_id)] - rel) / SYM_CYCLES for rel, h, _R in stim])
    dut = sysm.dut()
    span = max(done.values()) - stim[0][0]
    util = {k: getattr(dut, k).busy / span for k in ("spec", "detect", "newton", "update")}
    return lat, util


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    n = int(args.get("symbols", 300))
    cfg = se.SenseConfig(scene=args.get("scene", "denver"))
    print(f"{cfg.scene}; {n} symbols of the scored policy's jobs (64 intervals, cold); a symbol = {SYM_CYCLES} cycles; "
          "latency in symbols from the data landing (the plan's timing)")
    print(f"{'E':>2} {'spec':>4} {'MACs':>4} {'P':>2} {'slots':>5} | {'<=1 sym':>7} {'median':>6} {'p90':>6} {'max':>6} | busy")
    for E in (2, 8):
        stim, _ = policy_jobs(cfg, n, E)
        for spec, macs, P, slots in itertools.product((64, 256), (8, 16, 32), (1, 2), (4, 8)):
            if E == 2 and (spec, slots) != (64, 4):
                continue
            lat, util = run(stim, slots=slots, spec_macs=spec, newton_macs=macs, detect_macs=macs, update_macs=macs,
                            newton_contexts=P, detect_contexts=P)
            busy = " ".join(f"{k[0]}{100 * v:.0f}" for k, v in util.items())
            print(f"{E:>2} {spec:>4} {macs:>4} {P:>2} {slots:>5} | {np.mean(lat <= 1):7.2f} {np.median(lat):6.2f} "
                  f"{np.quantile(lat, 0.9):6.2f} {lat.max():6.2f} | {busy}", flush=True)


if __name__ == "__main__":
    main()
