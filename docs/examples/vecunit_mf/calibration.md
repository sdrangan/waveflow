---
title: The matched filter's calibration
parent: A matched filter as a vector program
nav_order: 9
---

# Calibration

## What was calibrated

Nothing here: the matched filter is a program, and its cycles come from the vector unit's timing.
`waveflow.vecunit.calib` fits `VecTiming` by non-negative least squares on the RTL runs of the **CG
build** (Vitis HLS / Vivado xsim 2025.1), and files it on the packaged platform
(`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/vecunit_timing/params.json`); pysim reads
it at import ([the guide's calibrated models](../../guide/dsp/vecunit/timing.md#the-calibrated-models)).
The matched filter's runs were held out of the fit and scored once: `MF_JOBS["holdout3"]` (random jobs
and two frames) and the steady workloads of five builds (`waveflow.vecunit.calib.TIMING3_HOLDOUT`).

## pysim against RTL

Each frame's interval, pysim against the RTL (`examples/vecunit_mf/measured.json`):

| build, workload | RTL | pysim | pysim − RTL | binds |
|---|---|---|---|---|
| `VLMAX 64`, `L 4`, 8 antennas | 1,464 | 1,509 | +3.1% | execute |
| `VLMAX 16`, `L 4`, 8 antennas | 888 | 938 | +5.6% | execute |
| `VLMAX 64`, `L 8`, 8 antennas | 1,327 | 1,187 | −10.6% | load |
| `VLMAX 256`, `L 4`, 8 antennas | 5,167 | 4,608 | −10.8% | load |

Over the guide's whole held-out set the matched filter's frames score 3.05 to 10.82% (steady) and 6.25%
mean, 14.84% worst (random jobs and frames), against 0.00 to 0.35% for CG's own builds.

**Why.** Two things differ from the build the timing was fitted on:

- **The execute task's schedule.** csynth schedules `DELIVER` at II 1, depth 3 in this build against
  II 3, depth 7 in CG's, so the fitted per-pass cost overcharges these chunks: pysim runs long where
  the execute task binds.
- **The loader.** The fit's jobs kept blocks to at most 8 columns, so the loader never bound there. Where
  it binds here, pysim's frames come out under the loader's own bound from `job_bounds` (1,304 cycles at
  `L 8`, 5,144 at `VLMAX 256`): pysim's loader is cheaper than the RTL's, which lands `X`'s
  single-column block a value a cycle, and the fit could not see it. pysim runs short.

The model's form, its fit and the next step for builds whose loop schedules differ are in
[the guide](../../guide/dsp/vecunit/timing.md#the-calibrated-models). For this example, the rule is:
trust pysim's exactness everywhere, and its cycles to a few percent where the execute task binds; take
cycles near the loader's bound from the RTL.
