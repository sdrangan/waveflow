"""ring_sweep.py -- the solver ring's timed pysim on the workload, swept over its build parameters.

The host's simplest policy (the uniform baseline): each slot, the 273 RBs in ``B`` equal intervals; each
interval's unused RBs pooled (their raw ``R`` averaged, ``L_eff = 168 n``) into one job, released when the
slot's covariances land (the end of the slot).  For each design the run gives each job's latency (release to
its result) and each slot's (release to its last result), in slots, and the work behind them -- passes and
Newton steps, which depend on what each interval holds.  The timing is the ring's plan (``solver.SEEDS``), not
a measurement::

    python -m examples.cov_nomp.ring_sweep [--slots=20] [--scene=denver] [--persist=3]
"""
from __future__ import annotations

import itertools
import sys

import numpy as np

from examples.cov_nomp import solver as sv
from examples.cov_nomp.bench import workload as wl
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation

L1 = wl.SC * wl.SYM


def uniform_jobs(jobs, n_slots: int, B: int, k_max=3, niter=6, refine=1):
    """The uniform policy's jobs: ``(release cycle, JobHdr, R, slot)`` per non-empty interval."""
    edges = np.linspace(0, wl.N_RB, B + 1).round().astype(int)
    by = {}
    for j in jobs:
        by.setdefault((j.slot, int(np.searchsorted(edges, j.sb, side="right") - 1)), []).append(j)
    out, tx = [], 0
    for s in range(n_slots):
        for b in range(B):
            grp = by.get((s, b))
            if not grp:
                continue
            R = np.mean([j.R for j in grp], axis=0)
            hdr = sv.JobHdr(tx_id=tx % 65536, l_eff=L1 * len(grp), k_max=k_max, niter=niter, refine=refine,
                            deadline=0)
            out.append(((s + 1) * sv.SLOT_CYCLES, hdr, R, s))
            tx += 1
    return out


def run(stim, **design):
    ring = sv.SolverRing(name="ring", sim=Simulation(), stim=[(t, h, R) for t, h, R, _s in stim], **design)
    sysm = harness(ring, workload="test")
    sysm.run()
    log = {tx: (t, code, npass, nst, len(m[0])) for tx, t, code, npass, nst, m in sysm.dut().update.done_log}
    if len(log) != len(stim):
        raise RuntimeError(f"{len(stim) - len(log)} jobs never finished")
    dut = sysm.dut()
    end = max(t for t, *_ in log.values())
    start = min(t for t, *_ in stim)
    util = {n: getattr(dut, n).busy / (end - start) for n in ("spec", "detect", "newton", "update")}
    rows = []
    for i, (rel, hdr, _R, s) in enumerate(stim):
        t, code, npass, nst, k = log[int(hdr.tx_id)]
        rows.append((s, (t - rel) / sv.SLOT_CYCLES, npass, nst, k))
    return np.array(rows), util


def summarize(rows, n_slots):
    lat = rows[:, 1]
    per_slot = [rows[rows[:, 0] == s, 1].max() for s in range(n_slots) if (rows[:, 0] == s).any()]
    steps = [rows[rows[:, 0] == s, 3].sum() for s in range(n_slots)]
    return dict(lat_med=np.median(lat), lat_p90=np.quantile(lat, 0.9), slot_last_med=np.median(per_slot),
                slot_last_max=max(per_slot), slot_last_end=per_slot[-1], steps_lo=min(steps), steps_hi=max(steps))


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    n_slots = int(args.get("slots", 20))
    cfg = wl.NrConfig(scene=args.get("scene", "denver"), n_persist=int(args.get("persist", 3)))
    _, _, jobs = wl.generate(cfg, n_slots, 1)
    print(f"{cfg.scene}, {cfg.n_persist} persistent interferers, {n_slots} slots; uniform intervals; "
          "latencies in slots (the timing plan, solver.SEEDS)")
    print(f"{'B':>3} {'slots':>5} {'MACs':>4} {'P':>2} | {'job med':>7} {'job p90':>7} | "
          f"{'slot med':>8} {'slot max':>8} {'last':>6} | steps a slot | busy: spec detect newton update")
    for B in (32, 64):
        stim = uniform_jobs(jobs, n_slots, B)
        for macs, slots, P in itertools.product((8, 16), (4, 8, 16), (1, 2, 4)):
            if P > slots:
                continue
            rows, util = run(stim, slots=slots, newton_macs=macs, detect_macs=macs, update_macs=macs,
                             newton_contexts=P, detect_contexts=P)
            r = summarize(rows, n_slots)
            busy = " ".join(f"{k[0]}{100 * v:.0f}" for k, v in util.items())
            print(f"{B:>3} {slots:>5} {macs:>4} {P:>2} | {r['lat_med']:7.2f} {r['lat_p90']:7.2f} | "
                  f"{r['slot_last_med']:8.2f} {r['slot_last_max']:8.2f} {r['slot_last_end']:6.2f} | "
                  f"{r['steps_lo']:.0f}-{r['steps_hi']:.0f} | busy % {busy}", flush=True)


if __name__ == "__main__":
    main()
