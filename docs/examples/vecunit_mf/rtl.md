---
title: The matched filter at RTL
parent: A matched filter as a vector program
nav_order: 7
---

# RTL

Every number on this page is measured with Vitis HLS 2025.1 and Vivado xsim 2025.1 on the xczu48dr at
4 ns, from `examples/vecunit_mf/measured.json`.

## The HLS bodies

None is written for the example. The unit's HLS is generated from its configuration by
`waveflow.vecunit.hls` on the template `waveflow/build/vecunit_core.h`: one header a build
(`wf_vecunit_<hash>.h`), the same template as CG with the matched filter's parameters. The programs are
data, so the same RTL runs any frame shape up to the build's `VLMAX` and `nrx_max`.

## Synthesis

csynth's estimate of the whole unit at the default build (`VLMAX 64`, `L 4`, 64-bit words):

| | |
|---|---|
| resources | 53 DSP, 40 BRAM_18K, 45,053 FF, 71,809 LUT |
| clock | estimated 3.124 ns against 4 ns |
| the execute loops | decode (`RUNG`) II 14, depth 24; `DELIVER` II 1, depth 3 |

The other builds of the sweep are on [Timing at RTL](timing.md#resources).

## RTL against pysim

`test_xsi_matched_filter_unit` runs the unit in its harness at RTL and compares every output word and
status with pysim's: bit-exact at 64-bit words (and at 128, recorded when `test_xsi_matched_filter_unit_128`
gated it, until 2026-12-20). Every run of
the sweep is exact too (`"exact": true` in `measured.json`).

| `steady`, `VLMAX 64`, `L 4`, 8 antennas | RTL | pysim |
|---|---|---|
| cycles a frame | 1,464 | 1,509 (+3.1%) |
| the whole run, four frames | 6,254 | 6,433 |

## Which task binds

A frame's time is set by the slowest of the unit's three tasks. `waveflow.vecunit.report.job_bounds`
gives each from the program alone (`test_job_bounds`):

- the **input floor**, the frame's input words at one a cycle: per chunk `X` (64 values, 32 words at two
  complex values a 64-bit word) and `R` (512 values, 256 words), **1,152 words a frame**;
- the **loader**, 1,304 cycles: `X`'s single-column block lands a value a cycle (`L` does not divide
  `n` = 1), 64 cycles for its 32 words;
- the **store**, 1,028 cycles;
- the **execute** task, 1,508 cycles by its calibrated timing.

The RTL's 1,464 cycles are 1.27 times the floor: the execute task binds, at about 366 cycles a chunk,
with the loader close behind. The gap to the floor is the price of programmability on a stream: each
chunk pays the execute task's decode and two runs' pipeline fill, which a dedicated kernel would not.
`report.trace_report` on a traced run agrees: the loader waits on the execute task to free an `X`
block on 11 of 16 commits, and the input port is busy 81% of the run.

## What only RTL found

The calibrated timing was fitted on the CG build, whose execute task csynth schedules differently:
`DELIVER` at II 3, depth 7 there against II 1, depth 3 here. Only the RTL of this build shows it, as a
pysim that is a few percent long where the execute task binds and about 11% short where the loader
does ([Calibration](calibration.md)).
