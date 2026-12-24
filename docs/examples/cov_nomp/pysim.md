---
title: pysim
parent: Interference covariance by Newtonized OMP
nav_order: 6
summary: "The solver ring as timed pysim, before any HLS body: admit, spec, detect, newton, update and the library's StreamDemux as route, jobs in slots bounded by credits. Each stage computes with the golden's own steps, so every model is the golden's exactly; the timing is a plan seeded from each body's structure. Driven by the uniform policy on the workload, swept over slots in flight and MACs a cycle: Newton is the busiest stage, more slots in flight make a slot's results later rather than sooner, and the work a slot varies about 2.5 times."
---

# pysim

The first part of the device in pysim is its core, the **solver ring** of
[the architecture](architecture.md#the-sketch): `examples/cov_nomp/solver.py`. The device around it -- fetch,
averaging, scoring, retire, the memory adaptors -- and the host come next.

## The ring

| stage | in pysim | in the build |
|---|---|---|
| `admit` | takes a job when a slot is free; its `R` to `spec`, `newton`, `update`; jobs not yet admitted wait in memory | a kernel |
| `spec` | `R G`, once a job, timed as `spec_macs` complex MACs a cycle | the library's `SystolicEngine` (`MUL`), once the formats are chosen |
| `detect` | the grid statistic against the job's model, the argmax, the threshold | a kernel |
| `newton` | Newton steps on one direction against the others | a kernel, its steering vectors from the library's `SinCos` |
| `update` | the powers, the model and the schedule of `Nomp.run`; the job done (OK, or LATE past its deadline) frees its slot | a kernel |
| `route` | the library's `StreamDemux`, by the pass's first field | the same |

A job is a `JobHdr` and its `R` (256 complex64); its result is a `Pass` of kind `RESULT` carrying the model.
Each stage computes with the golden's own steps (`Nomp._model`, `_newton`, `_x_and_power`), so a job's model
is exactly `Nomp.run` on the same `R`: `tests/examples/test_cov_nomp_solver.py` checks it on every job, with
every job answered once and every slot returned.

## The timing is a plan

No body exists, so each stage waits for the cycles its body's structure implies: its complex MACs (the ring's
algebra, [architecture](architecture.md#the-rate-check)) over its MACs a cycle, plus a pipeline depth. The
links move a word a cycle -- 64 bits for passes, 128 for `R`, 256 for `R` and `R G` into `detect`. Every
number is assumed and listed in `solver.SEEDS`; when the bodies exist each stage is calibrated in its own
harness and the seeds go.

| stage | cycles (assumed) |
|---|---|
| `spec`, a job | `16 x 16 x 128 / spec_macs + 40` |
| `detect`, a pass, model of `k` | `(128 (32k + 4) + 256k) / detect_macs + 128 + 60` |
| `newton`, a step, `k` others | `(768 + 96k + 64) / newton_macs + 60` |
| `update`, a power, `k` others | `(256 + 64k) / update_macs + 40`; a decision `4` |

## A sweep

`python -m examples.cov_nomp.ring_sweep`: Denver with three persistent interferers, 20 slots. Each slot,
the uniform policy pools the unused RBs of `B` equal intervals into `B` jobs, released when the slot's
covariances land. `spec_macs` 64 throughout; `detect`, `newton` and `update` at the MACs a cycle shown.
Latencies in slots, from release to the last result of the slot:

| `B` | slots in flight | MACs a cycle | a slot's last result, median | worst | busiest stage |
|---|---|---|---|---|---|
| 16 | 4 | 4 | 0.70 | 0.86 | `newton` 54% |
| 16 | 4 | 16 | 0.39 | 0.48 | `newton` 22% |
| 16 | 16 | 16 | 0.92 | 1.52 | `newton` 21% |
| 32 | 4 | 4 | 1.01 | 1.37 | `newton` 83% |
| 32 | 2 | 16 | 0.58 | 0.73 | `newton` 34% |
| 32 | 4 | 16 | 0.55 | 0.70 | `newton` 34% |
| 32 | 16 | 16 | 1.67 | 2.74 | `newton` 31% |
| 64 | 4 | 4 | 6.95 | 9.05 | `newton` 92%: falls behind |
| 64 | 4 | 16 | 0.81 | 1.07 | `newton` 52% |
| 64 | 16 | 16 | 2.20 | 3.43 | `newton` 46% |

What the plan says, so far:

- **Newton is the busiest stage** at every point, then `detect`; `spec` and `update` are a fraction.
- **More slots in flight make a slot later, not sooner.** From 4 to 16 slots the stages are no busier, but a
  slot's last result comes two to three times later: the next slot's jobs are admitted while this slot's are
  still in the ring and share its stages, and admitting a job -- three copies of `R`, then `R G` into
  `detect` -- takes the stages' links. The order of service, not only the MACs, sets the latency: which
  pass a stage takes first, and how many jobs are let in, are knobs the study must search.
- **The work a slot varies about 2.5 times** -- 315 to 836 Newton steps a slot at `B` = 64 -- with what the
  intervals hold, so no single number of searches fits every slot.

## Not yet modelled

- The device around the ring: fetch from the command ring, averaging, scoring, in-order retire, the memory
  readers and writers and their contention, the register bank and queues.
- The host: building each slot's lists on the processor model, the interrupts, publishing.
- Stage copies, other arbitration (oldest first), warm starts and link widths as parameters.
