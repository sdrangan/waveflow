---
title: Candidate architectures
parent: Wideband AoA detection study
grand_parent: Agentic design-space exploration
nav_order: 4
summary: "The shared pool of candidate architectures both arms realize, described in tool-neutral terms: dataflow, blocks, algorithm steps, rates. Empty until the floating-point exploration produces it. How the pool is made: a proposer that uses neither arm's tools, run several times; the pool frozen from the union, sampled rather than curated."
---

# Candidate architectures

> **Status: empty, 2026-12-20.** The pool is produced by the floating-point exploration (the plan's L0)
> once the bench exists.

Both arms realize the **same candidates**, so each comparison between them is paired: the randomness in
proposing architectures, large from run to run and something Waveflow does not help with, cancels out of
the comparison. Each arm still chooses its final design from the pool, with its own predictions; the
held-out evaluation scores every candidate of both arms, so how well each arm ranks them is measured as
well as which it chose.

How the pool is made:

- **Without either arm's tools.** The proposer works from floating-point quality and the shared high-level
  estimates only; screening with Waveflow's models, or with the other arm's, would tilt the pool.
- **Run several times.** How much the proposals vary is itself a finding; the pool is the union.
- **Sampled, not curated.** Keeping only promising candidates removes the borderline ones, where accurate
  prediction matters most.
- **Frozen before the arms start**, and described here in tool-neutral terms: the dataflow, the blocks
  (an FFT, pooled Gram matrices, a deflation loop, per-direction refinement, a processor for the irregular
  parts), the algorithm steps and their rates.

A smaller secondary run lets each arm propose freely, to see whether the result holds when proposing is
part of the task.
