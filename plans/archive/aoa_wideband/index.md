---
title: Wideband AoA detection study
parent: Agentic design-space exploration
grand_parent: Evaluation
nav_order: 1
has_children: true
summary: "The second agentic design-space study, being built. A sector array listens to a blank frame and must report, per frequency interval, the directions and powers of the emitters it hears -- a wideband, multi-emitter successor to the site study's detector. Scored against the large-scale spatial covariance by a log-eigenvalue distance, so a miss, a phantom and an angle error all cost what they distort. Run like a competition: both arms get the same bench, data, metric and candidate architectures; the final grade is on held-out scenes neither sees. Status 2026-12-20: the problem and metric are settled; the bench is next."
---

# Wideband AoA detection study

> **Status: being built, 2026-12-20.** The problem, the truth and the metric are settled and checked in
> floating point on one scene ([checks](checks.md)). The bench -- the data generator, the scorer and the
> baselines as a package both arms receive -- is the next step. Nothing here is a result about Waveflow yet.

**The question** is the same as the [site study's](../index.md): does an agent explore a hardware design
space better with Waveflow than with the traditional tools alone? The site study's design space has a
regular structure and both arms reached its optimum in the pilots. This study is chosen to be harder to
explore: the work depends on the data (how many emitters, over which bands, how precisely each must be
refined), and simple designs are far from the best achievable ([checks](checks.md)).

**The problem** ([problem](problem.md)). A three-sector site's 4 x 4 array measures a **blank frame**:
interference only, no scheduled user. For each frequency bin the receiver must report the emitters it hears
-- each a direction and a power -- as a list of intervals. The truth is the **large-scale spatial covariance**
`Q(f)`, the sum over the paths of the active emitters of `P a(theta) a(theta)^H`; the report is turned into
`Qhat(f)` the same way and scored by the distance between the two, summed over the bins.

**The data** ([workload](workload.md)) are ray-traced: Sionna RT paths for the Denver scene of the site
study, emitters with random counts, bands and powers, and further scenes with richer multipath to follow.

**Run like a competition** ([bench](bench.md)). Both arms get the same bench: the data generator and
training scenes, the golden testbench, the metric and the baselines. Any arm may submit designs and have
them scored; the final grade is on **held-out scenes** neither arm sees. The point of the bench is to make
the interfaces and the metric unambiguous before any design work starts.

## How the study is arranged

- **The candidate architectures are shared** ([candidates](candidates.md)). Proposing architectures is
  something Waveflow does not help with, and proposals vary a great deal from run to run; if each arm
  proposed its own, that variance would hide the effect being measured. So the candidates are produced
  once, described in tool-neutral terms and given to both arms, and each comparison is paired. A smaller
  secondary run lets each arm explore freely.
- **What differs is the realization**: fixed-point formats, the HLS or RTL, parallelism, the prediction of
  timing and resources, and the choice among the candidates within a budget. That is where the study
  expects Waveflow to help, and what it measures.
- **Both arms see the same pages.** Everything in this section goes to both arms alike, and nothing about
  the held-out scenes is written here. These pages are outside what `waveflow kb` indexes, so the Waveflow
  arm gets nothing extra from them through search. A finished design becomes a curated example only after
  the study.

## Where things are

| what | where |
|---|---|
| the working plan | [`plans/aoa_wideband.md`](https://github.com/sdrangan/waveflow/blob/main/plans/aoa_wideband.md) |
| the floating-point checks | [`studies/aoa_wideband/checks/`](https://github.com/sdrangan/waveflow/tree/main/studies/aoa_wideband/checks) |
| the bench (to come) | `studies/aoa_wideband/` |
| the scene pool | [`examples/aoa_detect/data/denver_pool.npz`](https://github.com/sdrangan/waveflow/tree/main/examples/aoa_detect/data), traced by `examples/aoa_detect/rt_pool.py` |
