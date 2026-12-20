---
title: CG on the vector unit, results
parent: CG as a vector program
nav_order: 10
---

# Results

Every number the example quotes, with where it comes from. Measured numbers are on the xczu48dr at
250 MHz (4 ns), with Vitis HLS and Vivado xsim 2025.1, from `examples/vecunit_cg/measured.json`
(written by `python -m examples.vecunit_cg.cg_measure`). Numbers from an earlier tool version are on
[History](history.md).

## Exactness

| | value | source |
|---|---|---|
| the program against `cg_solve` | every `P` and `X`, four format sets, one to eight iterations, five shapes, both orders | interpreter; `test_cg_program_equals_cg_solve`, `test_element_major_passes_and_the_full_last_iteration` |
| the guards | a zero column stays `X = 0`; a converged column freezes | `test_zero_guards` |
| pysim against the interpreter | every output burst, 64- and 128-bit words | `test_pysim_unit_equals_the_interpreter` |
| RTL against pysim | word for word, fifteen runs over four builds | xsim; `test_xsi_cg_unit` (128-bit: recorded, gated until 2026-12-20) |

## Cycles

| | value | source |
|---|---|---|
| an `8 × 32` solve of three iterations, `L` 4 | 3,447 cycles a job | xsim, `cg_steady` |
| the same on `CgVectorUnit` | 3,581 cycles a job | xsim, `cg_vector_unit` |
| the same at `L` 2, `L` 8 | 6,854, 2,191 cycles | xsim, `cg_l2_steady`, `cg_l8_steady` |
| the same at 128-bit words | 3,447 cycles | xsim, `cg_w128_steady` |
| `k` 2, one iteration, eight iterations, one column group | 2,919, 1,439, 8,467, 1,305 cycles | xsim |
| decoding passes, share of a steady job | 1,500 of 3,444 cycles (44%), about 17 a pass | `VecTiming` split, [Timing at RTL](timing.md) |
| a steady job's program | 233 instruction words: 88 passes in 11 runs, 5 scalar runs of 8 divides | `test_the_program_counts` |

## Resources

| | LUT | FF | DSP | BRAM_18K | source |
|---|---|---|---|---|---|
| the unit, `L` 4, 64-bit | 82,960 | 61,310 | 53 | 40 | csynth |
| `CgVectorUnit` | 21,464 | 11,914 | 52 | 0 | csynth, four tasks summed |
| the unit, `L` 2 / `L` 8 | 55,009 / 131,778 | 30,493 / 107,612 | 29 / 101 | 24 / 44 | csynth |

## pysim against RTL

| | value | source |
|---|---|---|
| CG steady, nine workloads and builds | 0.00 to 0.35% a job interval | held out; [Calibration](calibration.md) |
| CG configuration, fresh random jobs and solves | 0.40% mean, 0.86% worst | held out |

## What is open

- **A pysim timeline** of a job, lane by task and queue, is not drawn yet. The traced RTL run's per-task
  summary (`report.trace_report`) is on [Timing at RTL](timing.md#the-jobs-against-their-bounds).
- **The decode.** About 17 cycles a pass, 44% of a job: a decode stage running ahead of execution would
  hide most of it. Not built.
- **The first job at `L` 8** starts 131 cycles later in pysim than at RTL; not explained.
- **A system with the systolic array.** The harness plays the array; CG with both blocks in one design is
  not built.
- The resources are csynth's estimates; the build runs no implementation.
