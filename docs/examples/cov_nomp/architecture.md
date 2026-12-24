---
title: Architecture
parent: Interference covariance by Newtonized OMP
nav_order: 4
summary: "The device proposed before any code: one IP driven by a command ring and a doorbell. fetch reads each slot's descriptors; avg pools raw per-RB covariances over RBs and over time; a solver ring of shared stages estimates directions -- the grid spectrum by a direct matrix product on the systolic engine, detection with low-rank corrections, Newton steps with CORDIC steering vectors, the update and decision; score checks RBs against a model; retire puts the commands back in order behind a reorder buffer, writes their statuses and notifies the host. The policy -- what to pool, re-estimate and score -- is the host's. The rate check, and what the study varies: the device's sizes and the host's policy."
---

# Architecture

## What is the host's and what is the device's

The receiver writes every RB's raw covariance `R` into a ring in memory each slot. Forming `R` is not this
device's: its work depends only on the resource elements, not on the interference.

The **host** decides, each slot, what to do with them: which RBs to pool and with what weight on the past,
which pools to re-estimate and how hard, which RBs to check against which model. It writes one command a
decision into a ring and rings a doorbell. The **device** does the arithmetic and returns the results to
memory, in order. Policy in software is cheap to change and timed by the processor model; the decisions
cost one list and one interrupt a slot, not one interrupt a decision. The messages and records are on
[Interfaces](interfaces.md).

The models' user is the **downstream task** (interference-rejection combining), a stand-in beside the
receiver that scores what it holds at its own times ([Metric](metric.md#at-the-time-of-use-the-downstream-task)).
A model reaches it by message once complete: from the host through the task's mailbox, after the
notification, or from `retire` directly on a stream out of the device.

## The sketch

One device, its stages joined by streams, memory reached through readers and writers:

| stage | does | per command |
|---|---|---|
| `fetch` | per doorbell, reads the descriptors through `rd_ring`; checks `tx_id`; holds a `FENCE`; takes a credit a job | once |
| `avg` | reads the raw `R` of `avg_mask`, the prior and the model through `rd_cov`; `w Prev + (1 - w) C` and `L_eff`; writes the average through `wr_avg` | `AVG`: 256 complex adds an RB |
| the solver | the ring below: the N-OMP on the average | `EST` |
| `score` | for each RB of `score_mask`, reads its raw `R` through `rd_score`; `U^H R U` and `tr R` against the model; writes the scores through `wr_score` | `SCORE`: about 1,000 MACs an RB |
| `retire` | a reorder buffer: a command retires once all before it have and the writers have echoed its writes; writes its status through `wr_status`; notifies on `IRQ`; sends the model to the downstream task on `PUBLISH`; returns the credit | once |
| `regs`, `doorbell`, `notify` | the register bank, the queue in and the queue out on the bus | |

The solver is the ring of shared stages, as before; a job enters once and circulates until its model is
done:

| stage | does | runs per job |
|---|---|---|
| `admit` | claims a slot; hands `R` to the stages that keep it; sends a `WARM` model straight to `newton` | once |
| `spec_mm` (`SystolicEngine`) | `R G`: `R` times the 16 x 128 grid of steering vectors | once |
| `spec_acc` | `a^H R a` on the grid: `conj(G)` times `R G`, summed down the 16 rows | once |
| `detect` | the GLRT on the grid with the model's low-rank (Woodbury) corrections; the argmax; the threshold from `L_eff` | once a direction found, and once to stop |
| `newton` (with `SinCos`) | Newton steps on `(u, v)`: the steering vector from two CORDIC rotations, `R a` and its derivatives, a 2 x 2 solve | up to `niter` a direction, more a refinement |
| `update` | the powers, the Woodbury update, and the decision: another direction, a refinement, done -- or stop, at the deadline | once a pass |
| `route` (`StreamDemux`) | a pass back to `detect` or `newton`, or the model out to `wr_model` and `score` | once a pass |

A job's large data -- `R`, `R G`, the spectrum -- is delivered once to the stages that use it and kept there
in a slot; the passes carry the slot number and the model. Two credit loops bound what is in flight: the
solver's slots (`route` to `admit`) and the reorder buffer (`retire` to `fetch`). The grid spectrum is a
direct product rather than a 2-D FFT of `R`'s lag sums: it works for any steering vectors, so a calibrated
array changes only `G`.

**[The sketch, drawn](sketch.html)** (double-click `dut`, then `cov`, then `solver`). Redraw it with

```bash
waveflow diagram examples/cov_nomp/cov_nomp_sketch.yaml --no-price
```

## Order

The device may finish commands out of order -- one job takes two passes, the next ten -- but retires them in
order, so a notification for command `n` means every command up to `n` is done and in memory. `retire`
holds what finishes early in a reorder buffer, as many entries as jobs may be in flight. A command is
done when the memory writers have echoed each of its writes; only then is its status written, and only
when that write is echoed is the notification pushed.

Dependencies between commands are the host's to arrange: inside a command the steps run in order (average,
estimate, score); a prior average or model from an earlier slot is complete by its notification; and a
command with `FENCE` is not begun until everything before it has retired.

## The rate check

A slot is 0.5 ms: 125,000 cycles at 250 MHz. My estimates, in complex MACs, of the work per command type
(the golden counts a dense version of the estimate, several times more):

| step | per command | a slot, at the budget shown | a cycle |
|---|---|---|---|
| `R G` | 32,768 an estimate | 189 estimates (one per unused RB, the worst slot) | about 50 |
| the rest of an estimate | about 15,000 on average (1.3 directions, 8 Newton steps) | 189 estimates | about 23 |
| scoring | about 1,000 an RB | all 273 RBs | about 2 |
| averaging | 256 adds an RB | all 273 RBs, and a prior each | under 1 |

So the estimates set the size: `R G` an 8 x 8 systolic engine kept busy if the host asks for an estimate on
every unused RB each slot. The [residual check](workload.md#persistent-interferers) suggests it need not:
pooling, then re-estimating the third of RBs that score worst, came within a few percent of re-estimating
everything with persistent interferers. That trade -- estimates against error -- is the host policy's, and
the device's size should follow from it.

**Memory.** A raw `R` is 2 KB: reading every RB of a slot once is 0.55 MB, 1.1 GB/s; priors, averages,
models and scores add a fraction of that. A pooled average is read once and written once.

**Decisions** are now the host's, once a slot: building a list of a few hundred commands, about a
microsecond each on a Cortex-A53, and one notification to read -- to be timed on the processor model.

## What the study varies

The device:

| knob | values | trades |
|---|---|---|
| solver slots (jobs in flight) | 2 to 16 | BRAM against the stages kept busy |
| copies of a stage | 1 or 2 of `detect`, `newton`; a pool by `StreamDispatch` | resources against queueing in bursts |
| the systolic engine | its size | `R G`'s latency against DSP |
| arbitration at `merge` | first passes first, recirculating first, oldest first | a job's latency against jobs started |
| the grid | 16 x 8, or coarser with more Newton steps | the spectrum's work against Newton's |
| the spectrum | direct `R G`, or a 2-D FFT of `R`'s lag sums | calibration against work |
| the reorder buffer | its depth | BRAM against how far a slow job holds the rest back |
| memory ports | a reader and a writer per stage, or shared through an arbiter | ports against contention |

The host's policy, as parameters of its command lists:

| knob | values | trades |
|---|---|---|
| pooling in frequency | fixed groups, or split and merged on the scores | noise against blending different interferers |
| pooling in time | `w`, fixed or reset when an RB's score jumps | noise against staleness |
| what to re-estimate | all, the worst-scoring fraction, or above a score | estimates against error |
| caps | `k_max`, `niter`, `refine`, `tol` | error against work |
| warm start | from the RB's last model or none | passes against sticking to an old model |
| deadlines | none, or the slot the estimate is needed in | late estimates kept against estimates finished |
| who publishes | the host after the notification, or the device on retire | the host's last word against the round trip |
| load-dependent caps | tighter caps when the list is long | error at peak against error on average |

Each design -- a device and a policy -- is scored by its regret against the deadline over the scenario matrix
([metric](metric.md)): long timed simulations across scenes, loads and interference mixes, what pysim is
for.

## Extensions it needs

`SystolicEngine`, `SinCos`, `StreamArbiter`, `StreamDemux`, `StreamDispatch`, the memory readers and writers,
and the register bank, queue in and queue out exist. The stages here -- `fetch`, `avg`, the solver's,
`score`, `retire` -- are kernels to write. Two of them are general enough to become library blocks if a second
design wants them: a **descriptor-ring fetch** (doorbell in, descriptors out, credits back) and an
**in-order retire** (a reorder buffer over write echoes, a status record and a notification per command).
