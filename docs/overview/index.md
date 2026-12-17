---
title: Overview
parent: Waveflow
nav_order: 1
has_children: true
summary: "What Waveflow is for, against the usual baseline. Today a design is checked with an untimed golden model in Python and a short RTL run for its cost and timing; that is enough when the flow is fixed-rate (a filter, a corrector, one user's estimator), and Waveflow adds little there. It is not enough when timing depends on the data (shared units, queues, bursts of traffic, software in the loop): then only a long simulation of the whole design answers, and RTL is too slow to do it for many designs. Waveflow adds a fast, calibrated, bit-exact simulation of the whole design, checked against the RTL. Preliminary results on a Sionna-traced emitter detector; why, how it works, the results and how it compares with other tools."
---

# Overview

Waveflow is a **Python framework for wireless and DSP hardware design**. This page says what it is for, and
when you do not need it.

## The baseline today

A wireless researcher who wants a block in hardware, with or without an AI agent, usually works like this:

1. an **untimed golden model** in Python, first in floating point and then bit-exact in fixed point, which
   says how well the algorithm performs;
2. the **hardware** (HLS or RTL), checked against the golden on test vectors;
3. **one short RTL run** and a synthesis, which say what it costs and whether it keeps up.

AI agents now write all three quickly. Synthesis and RTL simulation are no faster than before.

## Where the baseline works

When the flow is **fixed-rate** -- a filter, a frequency corrector, a channel estimator for one user, an
FFT -- every sample or block takes the same path in the same time. The latency is a formula, the short RTL
run measures its constants, and the golden says the rest. Waveflow works for these designs (one Python
source for the golden, the hardware and its tests), but it is not the reason to use it: expect it to take a
little longer than writing the golden and the RTL by hand.

## Where it does not

When **timing depends on the data** -- units shared among channels or users, queues, bursts of traffic, work
that varies with what is detected, software in the loop -- whether a design is on time is a property of the
whole design over a long, realistic trace: a tail, a loss rate, a buffer that overflows once in a thousand
blocks. The golden has no time. A short RTL run sees a few hundred blocks and misleads; a long one takes most
of an hour per design, and choosing a design means trying many.

**Waveflow adds a fast, calibrated simulation of the whole design** (pysim): bit-exact with the golden,
each block's timing calibrated against its RTL, and the whole checked against the RTL at chosen points. So a
person or an agent can evaluate many designs on long traces, and run the RTL only to confirm. Waveflow is not
another way to generate RTL; it is a way to evaluate designs, written by people or by agents
([Why Waveflow](./motivation.md)).

## Initial results (preliminary)

On an [emitter detector](../examples/aoa_detect/index.md) for a three-sector site traced with NVIDIA Sionna RT,
whose search units are shared and whose blocks are lost if they wait too long (Vitis HLS, Vivado and xsim
2025.1; [Results and status](./status.md)):

- pysim gives the RTL's answers on three reference designs (every count, decision and block-error rate, the
  delay p99 within 10 cycles), in about 10 s against about 0.7 hours of RTL simulation per design;
- short RTL traces mislead: the best design's block error of 4.92% on 2,000 blocks looks like 6.4 to 7.0% on
  200 or 500, so an optimizer on short traces never finds it;
- the same optimizer finds the best design with 2.4 to 3.4 times less tool time (provisional), and agents in
  44 pilot runs with 1.1 to 3.5 times less.

These come from one design, and the agent results from pilots. Whether pysim changes *what* an agent finds,
on larger spaces, is the next study.

## In this section

- **[Why Waveflow](./motivation.md)**: the hardware flow, what AI changed, and why the usual shortcut fails
  when timing depends on the data.
- **[How it works](./how_it_works.md)**: the calibrated simulator, why it pays, why its numbers can be
  trusted, and what is built.
- **[Explore designs](./explore.md)**: design-space exploration on the emitter detector: the simulator
  against the RTL, the search made cheaper, and agents using it.
- **[Results and status](./status.md)**: what has been measured (preliminary), what has not, and what is
  next.
- **[Waveflow and other tools](./compare.md)**: Sionna, MATLAB HDL Coder, Vitis HLS, SystemC, Chisel and
  PyMTL, gem5, GNU Radio: where Waveflow fits, and where it is weaker.
