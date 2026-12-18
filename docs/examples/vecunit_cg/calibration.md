---
title: CG on the vector unit, calibration
parent: CG as a vector program
nav_order: 9
---

# Calibration

## What was calibrated

The unit, not the example. The execute task's time is a sum of terms -- a pass's decode, a run's fill
and drain, its elements, a scalar run, a divide, a control instruction -- and `VecTiming` holds one
constant a term. They are fitted at RTL on the CG configuration's pre-registered `calib` jobs (random
jobs over every instruction form, then CG solves of varied `k`, `n` and `nit`) and filed on the
packaged platform, `waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/vecunit_timing/params.json`.
pysim reads them at import. How the fit is made, its terms and its scores across configurations are in
[the vector unit's timing](../../guide/dsp/vecunit/timing.md#the-calibrated-models).

Nothing in the example is calibrated on its own: the CG program is priced by the unit's model, as any
program would be.

## pysim against RTL

Held out -- jobs the fit never saw, scored once -- pysim's job intervals against the RTL's (Vitis HLS /
Vivado xsim 2025.1, xczu48dr, 4 ns):

| scenario | jobs | mean | worst |
|---|---|---|---|
| CG configuration: 6 fresh random jobs and 2 solves | 7 | 0.40% | 0.86% |
| the same jobs at `L` 8 | 7 | 0.81% | 1.95% |
| CG steady: nine workloads and builds (`8 × 32` solves; `k` 2, one and eight iterations, `n` 4, 128-bit words, `L` 2 and 8) | 27 | 0.00 to 0.35% | 0.35% |

Every CG scenario meets the targets of 3% mean and 6% worst. On the steady jobs, a job's interval in
pysim is 3,444.9 cycles against the RTL's 3,447, 0.06% short (`measured.json`, `cg_steady`).

**The first job.** A run's first job starts where the RTL's does: the execute task starts a job when its
program's first word arrives, as the RTL decodes instructions while they stream in. On the `L` 4 builds
the first job's status lands within 4 cycles of the RTL's, on `L` 2 within 23. On the `L` 8 build it
is 131 cycles late, which is not yet explained ([Results](results.md#what-is-open)).
