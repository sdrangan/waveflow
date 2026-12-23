---
title: Architecture
parent: Interference covariance by Newtonized OMP
nav_order: 4
summary: "The architecture proposed before any code: a solver ring of shared stages -- admit, the grid spectrum by a direct matrix product (R G on the systolic engine, then an elementwise multiply-accumulate), detection with low-rank corrections, Newton steps with CORDIC steering vectors, the model update and the decision -- with several jobs in flight in slots, bounded by credits. R comes from the receiver upstream; the scope is R in, directions out. The rate check at one job per unused RB (up to 189 a slot), what a design must decide, and the variants the study searches."
---

# Architecture

## Scope: R in, directions out

The receiver already forms each RB's 16 x 16 covariance `R` for interference-rejection combining, so the
estimator takes `R` from memory and returns the directions and powers. Forming `R` (the Gram matrix of the
snapshots) is left out: its work depends only on how many resource elements are unused, not on the jobs, and
it would dominate a design that included it. What is left is the part whose work depends on the data: how
many jobs a slot brings, how many directions each holds, how many Newton steps each direction takes.

A job is one unused RB ([workload](workload.md)): 94 a slot at the median, 189 at most.

## The sketch

The stages of [the algorithm](theory.md), each a kernel shared by every job in flight. A job enters once,
then passes around the ring until its model is done:

| stage | does | runs per job |
|---|---|---|
| `admit` | takes a job and its `R`, claims a slot (a credit), hands `R` to the stages that keep it | once |
| `spec_mm` (`SystolicEngine`) | `R G`: `R` times the 16 x 128 grid of steering vectors | once |
| `spec_acc` | `a^H R a` on the grid: `conj(G)` times `R G`, summed down the 16 rows | once |
| `detect` | the GLRT statistic on the grid with the model's low-rank (Woodbury) corrections, the argmax, the threshold | once a direction found, and once to stop |
| `newton` (with `SinCos`) | Newton steps on `(u, v)`: the steering vector from two CORDIC rotations, `R a` and its derivatives, a 2 x 2 solve | 2 to 6 steps a direction, 2 more a refinement |
| `update` | the power fit, the Woodbury update of `W`, and the decision: another direction, a refinement, or done | once a pass |
| `route` (`StreamDemux`) | a pass back to `detect` or `newton`, or the report out | once a pass |

The grid spectrum is a direct matrix product rather than a 2-D FFT of `R`'s lag sums: it works for any
steering vectors, so a calibrated or non-uniform array changes only `G`. The FFT is a variant to measure.

A job's large data -- `R`, `R G`, the spectrum -- is delivered once to the stages that use it and kept there
in a slot; the passes around the ring carry only the slot number and the model (at most `K_max` = 3
directions and powers). Credits returned by `route` bound the jobs in flight to the slots there are
([sharing a kernel](../../guide/systems/shared_kernels.md)).

**[The sketch, drawn](sketch.html)** (double-click `dut`, then `solver` and `ring`). Redraw it with

```bash
waveflow diagram examples/cov_nomp/cov_nomp_sketch.yaml --no-price
```

## The rate check

A slot is 0.5 ms: 125,000 cycles at 250 MHz. My estimates of the ring's work, in complex MACs, for the
algebra above (the golden counts a dense version, several times more):

| stage | a job | the worst slot (189 jobs) | a cycle |
|---|---|---|---|
| `R G` | 32,768 | 6.2 million | about 50 |
| the elementwise multiply-accumulate | 2,048 | 0.4 million | about 3 |
| detection, per direction found | about 4,000 | 1.0 million (1.3 directions a job) | about 8 |
| Newton, per step | about 1,000 | 1.5 million (about 8 steps a job) | about 12 |

So `R G` sets the size of the systolic engine: about 50 complex MACs a cycle for the worst slot, 25 at the
median -- an 8 x 8 engine kept nearly busy, or a larger one with room for bursts. The rest is a quarter of
that and spread over three stages, so their copies and the slots matter more than their widths.

**Decisions.** A job makes about 3.4 decisions (`update`'s choice of the next pass): 640 thousand a second at
the median slot, 1.3 million at the worst -- one every 0.8 us, about 900 cycles of a 1.2 GHz Cortex-A53.
An interrupt per decision does not fit. In hardware the `update` stage keeps up easily; on the processor it
needs a queue it polls, decisions in batches, and the processor's timing model to say whether it keeps up
(`waveflow-performance`; [the processor model](../../guide/cpu/index.md)).

## What the study varies

| knob | values | trades |
|---|---|---|
| slots (jobs in flight) | 2 to 16 | BRAM against the stages kept busy |
| copies of a stage | 1 or 2 of `detect`, `newton`; a pool by `StreamDispatch` | resources against queueing at bursts |
| the systolic engine | its size | `R G`'s latency against DSP |
| arbitration at `merge` | oldest slot first, recirculating passes first, new jobs first | latency of a job against jobs started |
| caps | Newton steps, refinement rounds, `K_max` | regret against work ([metric](metric.md)) |
| the grid | 16 x 8 or coarser, with more Newton steps | the spectrum's work against Newton's |
| warm start | the previous slot's or the neighbouring RB's directions | fewer grid passes, if the interferers persist |
| `update` | in hardware, or on the processor | resources against decision rate |
| the spectrum | direct `R G`, or a 2-D FFT of `R`'s lag sums | calibration against work |

Each design is scored by its regret against the deadline over the scenario matrix
([metric](metric.md)): long timed simulations across scenes and loads, what pysim is for.

## Extensions it needs

None yet: `SystolicEngine`, `SinCos`, `StreamArbiter`, `StreamDemux` and `StreamDispatch` exist, and the
ring's own stages are kernels to write. A per-slot store shared by several stages -- one `R` read by both
`newton` and `update` -- is kept here as a copy in each; if a shared BRAM between kernels turns out cheaper,
that is the interface to add.
