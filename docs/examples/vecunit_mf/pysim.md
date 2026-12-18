---
title: The matched filter in pysim
parent: A matched filter as a vector program
nav_order: 6
---

# pysim

## The modules

`MfVecUnit` (`examples/vecunit_mf/mf_unit.py`) is a `VecUnit` whose configuration comes from the three
formats and whose scenarios are frames: `frames(kind)` names them, `jobs(kind)` turns each into its
three programs and its data, and the unit's `workload` and `golden` make the bursts the harness plays
and expects. Its load, execute and store tasks are the library's; the execute task calls the unit's
bit-exact interpreter (`waveflow.vecunit.model`) for each pass.

## The system

The unit is the DUT of its own harness (`examples/vecunit_mf/harness.py`), every stream driven or
recorded by a stand-in. `test_pysim_unit_equals_the_interpreter` runs the `test` and `steady`
workloads at 64- and 128-bit words and checks every output burst and status against the interpreter's,
counting the bursts: four statuses, four frames. `test_frame_workload_is_exact` does the same for a
single long frame.

## Timing

pysim's cycles come from the vector unit's calibrated timing (`VecTiming`, filed on the packaged
platform `xczu48dr_250mhz_vitis2025_1`), charged per pass, per run and per instruction from the
program. The matched filter has no timing of its own to fit: how far the unit's timing carries to this
build is on [Calibration](calibration.md).

## A run

The [timeline](timeline.html) is the `steady` workload in pysim: four frames of 256 samples at eight
antennas, `VLMAX 64`. Each lane is one stream or queue -- the three program streams, `s_in0`, the
input queues `qi0` (`X`) and `qi1` (`R`), the output queue `qo0`, `s_out0`, `m_status` -- and each task's
firings. Zoom into a frame to see the loader land a chunk's `X` and `R` while the execute task works on
the chunk before, and the store send `Y` a chunk behind. The statuses come every **1,509 cycles**, the
frame's pysim time ([RTL](rtl.md#rtl-against-pysim) has 1,464).

```bash
python -m examples.vecunit_mf.mf_timeline        # writes docs/examples/vecunit_mf/timeline.html
```

## Sweeps

The sweep over antennas, `VLMAX`, lanes and word width is measured at RTL, where pysim and the RTL are
both recorded: [Timing at RTL](timing.md).
