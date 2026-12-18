---
title: CG on the vector unit, workload
parent: CG as a vector program
nav_order: 2
---

# Workload

## Scenarios

`CgVecUnit.jobs(kind)` in `examples/vecunit_cg/cg_unit.py` returns a workload's jobs. Each solve's
problem is seeded (`problem(f, k, n, seed)`), so every level runs on the same operands.

| workload | jobs | what it tests |
|---|---|---|
| `test` | four solves: `8 × 32` at three iterations; `k` 5, `n` 13 at two (`L` does not divide `n`); one iteration; a zero column at four | the program at its corners, both divide guards |
| `steady` | four `8 × 32` solves of three iterations | the comparison with `CgVectorUnit`; one job's steady interval |
| `steady_k2`, `steady_nit1`, `steady_nit8`, `steady_n4` | the four solves with `k` 2, one or eight iterations, or one column group | each makes a different part of a job dominate ([Timing at RTL](timing.md)) |
| `calib`, `holdout2`, `holdout3` | the calibration's pre-registered jobs: random jobs over every instruction form, then CG solves (`waveflow/vecunit/calib.py`) | the unit's timing fit and its held-out check ([Calibration](calibration.md)) |
| `rhs_<n>` | one `8 × n` right-hand side as `n / 32` jobs, a column block each | simulation speed by problem size ([the evaluation](../../evaluation/sim_speed/vecunit_cg.md)) |

## Where the data comes from

`problem` draws a random Hermitian positive definite `A = (Hᴴ H + 0.1 I) / m` and `B = Hᴴ Y / m` from
complex Gaussian `H` and `Y` (`m = 8k`), quantized to the formats. Nothing is committed: each run
regenerates the problems from their seeds.

**The `S` matrices.** The unit needs, each iteration, `S = A P` on the `P` it just emitted -- the
systolic array's answer. A static testbench cannot compute it, so `cg_job` runs the job once on the
interpreter **closed-loop**: `waveflow.vecunit.model.run_job` calls back when the load program asks
for an `S` that has not arrived, and the callback computes `cg.mm_step(A, P)` on the last `P`. The
`S` matrices it fed become the job's stimulus, and the interpreter's outputs become its golden. The
stream then carries exactly what the loop would.

## What a scenario exercises

- **The guards.** A zero column of `B` makes `ps` and `rz` zero from the start, so both divides fire
  their guard every iteration and the column stays `X = 0` (`test_zero_guards`).
- **The shapes.** `k` and `n` at and below the maxima, `L` dividing `n` or not, one to eight iterations
  (`test_cg_program_equals_cg_solve`).
- **The bounds.** The `steady_*` variants each move the binding term: short vectors, one iteration
  (the most I/O a job), eight iterations, one column group.
