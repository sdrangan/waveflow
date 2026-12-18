---
title: The matched filter's workload
parent: A matched filter as a vector program
nav_order: 2
---

# Workload

## Scenarios

`MfVecUnit.frames(kind)` (`examples/vecunit_mf/mf_unit.py`) gives each workload's frames as
`(nsamp, nrx, seed)`; `MfVecUnit.jobs(kind)` turns each into a job, its three programs and its data.

| workload | frames | what it tests |
|---|---|---|
| `test` | `(2·VLMAX, nrx_max)`, `(VLMAX + 5, nrx_max − 1)`, `(VLMAX, L)`, `(7, 1)` | antenna counts below, at and above `L`; whole and short last chunks |
| `steady` | four frames of `4·VLMAX` samples at `nrx_max` | the input floor's measurement: frames back to back |
| `steady_nrx<n>` | the four steady frames at `n` antennas | the sweep over antennas ([timing at RTL](timing.md)) |
| `frame_<nsamp>` | one frame of `nsamp` samples at `nrx_max` | the simulation-speed sizes, 256 to 16,384 |
| `calib`, `holdout2`, `holdout3` | random jobs over every instruction form, then frames | the timing calibration's fit and held-out sets (`waveflow.vecunit.calib.MF_JOBS`) |

## Where the data comes from

The data is generated: `MfVecUnit.frame(nsamp, nrx, seed)` draws `X` and `R` as uniform random 16-bit
stored integers from `numpy.random.default_rng(seed)`, a seed per frame. Nothing is committed; every
run regenerates the frames from their seeds.

## What a scenario exercises

- **Exactness.** Every output of every job, in pysim and at RTL, equals the interpreter's and so the
  golden's (`test_pysim_unit_equals_the_interpreter` on `test` and `steady`).
- **Saturation.** Full-scale inputs make `Re Y = 2 x_r r_r` saturate; `test_saturation_is_exercised`
  checks it does, and still matches.
- **The rate.** `steady` runs four frames back to back, so every interval after the first is a frame
  in steady state.
