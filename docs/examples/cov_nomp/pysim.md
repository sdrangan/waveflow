---
title: pysim
parent: Interference covariance by Newtonized OMP
nav_order: 6
summary: "The solver ring as timed pysim, before any HLS body: admit, a StreamBroadcast to loaders that keep each job's data beside its stage, spec, detect and newton pipelined over several jobs, update, and a StreamDemux as route; jobs in slots bounded by credits. Each stage computes with the golden's own steps, so every model is the golden's exactly; the timing is a plan seeded from each body's structure. Swept over slots, contexts and MACs a cycle: pipelining two jobs through detect and newton is worth as much as doubling their MACs, slots pay up to 8, and the work a slot varies about 2.5 times."
---

# pysim

The first part of the device in pysim is its core, the **solver ring** of
[the architecture](architecture.md#the-sketch): `examples/cov_nomp/solver.py`. The device around it -- fetch,
averaging, scoring, retire, the memory adaptors -- and the host come next.

## The ring

| stage | in pysim | in the build |
|---|---|---|
| `inbox` | takes each job as the host writes it, into memory | the command ring and `fetch` (the device's) |
| `admit` | takes a job when a slot is free; writes its `R` once | a kernel |
| `bcast` | the library's `StreamBroadcast`: `R` to the two loaders and `spec` | the same |
| loaders | beside `detect`, `newton`, `update`: write a job's data into the stage's slot store as it comes, so the stage computes meanwhile | a task each, and a BRAM it shares with its stage |
| `spec` | `R G`, once a job, timed as `spec_macs` complex MACs a cycle; then the job's first pass | the library's `SystolicEngine` (`MUL`), once the formats are chosen |
| `detect` | the grid statistic against the job's model, the argmax, the threshold; pipelined over `detect_contexts` passes | a kernel |
| `newton` | Newton steps on one direction against the others; pipelined over `newton_contexts` passes, a step of each in flight | a kernel, its steering vectors from the library's `SinCos` |
| `update` | the powers, the model and the schedule of `Nomp.run`; the job done (OK, or LATE past its deadline) frees its slot | a kernel |
| `route` | the library's `StreamDemux`, by the pass's first field | the same |

A job is a `JobHdr` and its `R` (256 complex64); its result is a `Pass` of kind `RESULT` carrying the model.
Each stage computes with the golden's own steps (`Nomp._model`, `_newton_step`, `_x_and_power`), so a job's
model is exactly `Nomp.run` on the same `R`: `tests/examples/test_cov_nomp_solver.py` checks it on every job,
with every job answered once and every slot returned.

**Pipelined stages.** A job's Newton steps follow each other -- each needs the last's `(u, v)` -- but other
jobs' steps can fill the pipeline: a step holds the stage's MACs for its issue cycles, and its result is out
a pipeline depth later. With `contexts` = P, up to P jobs are in the stage, one step of each in flight, the
oldest job issued first; P = 1 is a stage that takes one job at a time. `detect` overlaps the same way, the
next job's statistic starting while this one's argmax and threshold finish.

## The timing is a plan

No body exists, so each stage waits for the cycles its body's structure implies: its complex MACs (the ring's
algebra, [architecture](architecture.md#the-rate-check)) over its MACs a cycle, plus a pipeline depth. The
links move a word a cycle -- 64 bits for passes, 128 for `R`, 256 for `R` and `R G` into `detect`'s loader.
Every number is assumed and listed in `solver.SEEDS`; when the bodies exist each stage is calibrated in its
own harness and the seeds go.

| stage | issue cycles (assumed) | depth (assumed) |
|---|---|---|
| `spec`, a job | `16 x 16 x 128 / spec_macs` | 40 |
| `detect`, a pass, model of `k` | `(128 (32k + 4) + 256k) / detect_macs + 128` | 60 |
| `newton`, a pass's setup, `k` others | `(256k + 32k^2) / newton_macs` | |
| `newton`, a step, `k` others | `(768 + 96k + 64) / newton_macs` | 60 |
| `update`, a power, `k` others | `(256 + 64k) / update_macs + 40`; a decision `4` | |

## A sweep

`python -m examples.cov_nomp.ring_sweep`: Denver with three persistent interferers, 20 slots. Each slot,
the uniform policy pools the unused RBs of `B` equal intervals into `B` jobs, released when the slot's
covariances land. `spec_macs` 64 throughout; `detect`, `newton` and `update` at the MACs a cycle shown, `P`
the contexts of `detect` and `newton`. Latencies in slots, from release to the last result of the slot:

| `B` | slots in flight | MACs a cycle | P | a slot's last result, median | worst | `newton` busy |
|---|---|---|---|---|---|---|
| 64 | 4 | 8 | 1 | 1.60 | 2.36 | 63% |
| 64 | 4 | 8 | 2 | 0.79 | 1.17 | 63% |
| 64 | 8 | 8 | 2 | 0.70 | 1.04 | 63% |
| 64 | 8 | 16 | 1 | 0.67 | 0.99 | 32% |
| 64 | 8 | 16 | 2 | 0.44 | 0.60 | 32% |
| 64 | 16 | 16 | 4 | 0.42 | 0.59 | 32% |
| 32 | 8 | 8 | 2 | 0.46 | 0.61 | 41% |
| 32 | 8 | 16 | 2 | 0.28 | 0.36 | 21% |

What the plan says, so far:

- **Pipelining two jobs is worth about as much as doubling the MACs.** With one job at a time, a step's
  pipeline depth is idle; two jobs fill it. At 8 MACs a cycle, P = 2 halves a slot's latency; P = 4 adds
  nothing more, the MACs being busy.
- **Slots pay up to about 8**, enough to keep the pipelined stages fed; beyond that, nothing changes.
- **Newton is the busiest stage**, then `detect`; `spec` and `update` are a fraction.
- **The work a slot varies about 2.5 times** -- 315 to 836 Newton steps a slot at `B` = 64 -- with what the
  intervals hold, so no single number of searches fits every slot.

An earlier run showed more slots making a slot later. That was the testbench, not the design: the job source
was a stream the ring could hold back, so when the ring stalled its input, every later job's release slipped
with it. The jobs now wait in memory (`inbox`), as they do in the device.

## Not yet modelled

- The device around the ring: fetch from the command ring, **averaging**, scoring, in-order retire, the
  memory readers and writers and their contention, the register bank and queues. The uniform policy's
  pooling is done in Python before the jobs are written.
- The host: building each slot's lists on the processor model, the interrupts, publishing.
- Stage copies, other orders of service, warm starts and link widths as parameters.
