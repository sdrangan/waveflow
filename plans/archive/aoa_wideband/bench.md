---
title: The bench
parent: Wideband AoA detection study
grand_parent: Agentic design-space exploration
nav_order: 3
summary: "The evaluation bench both arms receive, run like a competition: the data generator and training scenes, the golden testbench, the scorer and two baselines; any arm submits designs and has them scored; the final grade is on held-out scenes. One scorer serves the floating-point golden, the bit-exact model and the RTL, which all produce the same parametric report. Baselines: B1, pooled deflation over a sliding window of bins; B2, the same pooled over the true intervals. Being built: this page states what it will contain."
---

# The bench

> **Status: being specified, 2026-12-20.** This page states what the bench will contain. It is the first
> thing to build, and it becomes the handout both arms receive.

The study is run like a competition. Every arm gets the same bench; any arm may submit a design and have it
scored as often as it likes on the validation scenes; the **final grade is on held-out scenes** neither arm
sees, scored once on each arm's final submission. The bench's purpose is to make the interfaces and the
metric unambiguous before any design work starts.

## What it contains

1. **The input contract**: the blank frame as the receiver gets it -- per sector, `n_fft` bins of 16
   elements; the sample format and scaling; the frame's rate.
2. **The output contract**: the [parametric report](problem.md#what-the-receiver-reports), a list of
   `(f1, f2, azimuth, elevation, p)` entries per sector and frame, its encoding and its maximum length.
3. **The data**: the scene generator (`studies/aoa_wideband/`) and a fixed set of training and validation
   scenes built from the [workload](workload.md), each with its truth.
4. **The scorer**: `d1` and `d2` of the [problem](problem.md#the-score), normalized by the empty report,
   with the parts reported beside them (by INR, by number of emitters, at band edges).
5. **The baselines**, on the leaderboard from the start (below).
6. **The harnesses**: the golden testbench in Python, and the RTL harness that drives a design with the
   same frames and reads back its report.

**One scorer for everything.** The floating-point golden, a bit-exact fixed-point model and the RTL all
produce the same report, so the metric does not change between the phases of the study and the loss from
each step (quantization, then the hardware) is measured rather than assumed. When time enters, the report
carries its commit time and a late report counts against the design.

## The baselines

Both report directions on a 2 x 2 degree grid and fit the powers by non-negative least squares to the
pooled sample covariance:

- **B1, pooled deflation.** Per bin, the sample covariance pooled over +-w bins; greedily, the grid direction
  that maximizes `a^H R a / N`, kept while above a threshold, then projected out; up to four directions.
- **B2, the same over the true intervals.** Pooled over each run of bins with the same active emitters: what
  knowing where `Q` is constant is worth. It uses the truth, so it is a reference, not a design.

Their scores on Denver are in [check 4](checks.md#4-the-large-scale-covariance-and-the-baselines): B1 about
0.55 in `d1` at three emitters, B2 0.40, the truth 0. Most of B2's remaining error is the grid: refining the
angles off the grid is worth about 0.25 of it.

## Rules to fix before the arms start

- Validation scenes are separate from the held-out test; the test is scored once.
- Splits by position, then by scene ([workload](workload.md#splits)).
- Submissions are a build script with pinned tools: the evaluator builds and runs the design, the arm never
  scores its own.
- The scorer and its version are frozen before the arms start; a later fix means rescoring everything.
