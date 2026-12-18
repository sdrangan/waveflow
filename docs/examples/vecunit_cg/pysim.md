---
title: CG on the vector unit in pysim
parent: CG as a vector program
nav_order: 6
---

# pysim

## The modules

The unit is the library's `VecUnit`: `VecLoad`, `VecExec` and `VecStore`, each a `FreeRunMod` that
fires once a job, joined by stream-of-blocks queues. The execute task's arithmetic is the
interpreter's (`waveflow.vecunit.model.Machine`), so pysim adds the timing and the queues, not new
arithmetic. The example adds one class, `CgVecUnit` (`examples/vecunit_cg/cg_unit.py`): it builds the
configuration from a `CgFormats` and supplies the jobs; it overrides nothing the unit does.

## The system

The unit runs in its own harness (`waveflow.hw.harness`), driven by the workload's stimulus: the three
programs, `B` and the `S` matrices of each job. `examples/vecunit_cg/harness.py` builds it through the
build DAG (`waveflow.vecunit.build.build_dag`):

```bash
python -m examples.vecunit_cg.harness --root /tmp/vu_cg --through golden     # pysim and the golden
```

`test_pysim_unit_equals_the_interpreter` runs the `test` and `steady` workloads at 64- and 128-bit
data words and compares every burst on every output -- each `VecResp`, `P`, `X` and status -- with the
interpreter's, counting them. `test_rhs_workload_is_exact` does the same for the wider right-hand
sides, and checks the interpreter's `X` against `cg_solve` on the whole `B`.

## Timing

The execute task charges each item it runs -- a pass's decode, a run's fill and drain, its elements, a
scalar run, a control instruction -- from `VecTiming`, the unit's timing fitted at RTL and filed on the
packaged platform ([Calibration](calibration.md)). The loader and the store move a word a cycle. A job
then takes the longest of the three tasks; on CG it is always the execute task
([Timing at RTL](timing.md#the-jobs-against-their-bounds)).

`python -m waveflow.vecunit.report <root>` prints each job's three bounds and which binds, from pysim's
records or from a traced RTL run.
