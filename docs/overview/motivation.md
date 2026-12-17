---
title: Why Waveflow
parent: Overview
grand_parent: Waveflow
nav_order: 1
summary: "The problem Waveflow addresses, for wireless and DSP hardware: AI agents now write the models and the hardware code quickly, but synthesis and RTL simulation are no faster, and when timing depends on the data (shared units, queues, bursts of traffic) the usual shortcut of a bit-exact model plus a short RTL run cannot say whether a design keeps up. Illustrated on an emitter detector for a Sionna-traced three-sector site."
---

# Why Waveflow

Waveflow is for wireless and signal-processing researchers who want to know what their algorithm costs in
hardware, and to explore that cost the way they already explore an algorithm: by simulation, over many
designs and long traces. This page is the problem; [How it works](./how_it_works.md) is Waveflow's answer.

## How hardware is designed today

A wireless algorithm reaches a chip in five steps, usually split between two teams:

![The five steps from algorithm to chip, split between a systems team and a hardware team, with the number each step gives: performance from the bit-exact model, resources from synthesis, timing from RTL simulation](figures/talk_flow.png)

*Times from the [emitter-detection example](../examples/aoa_detect/index.md): Vitis HLS, Vivado and xsim
2025.1, AMD xczu48dr RFSoC at 250 MHz.*

- **Performance** (rate, SNR, BLER, MSE, ...) comes from the floating-point model and then the **bit-exact**
  model: the hardware's exact arithmetic, fast enough for long traces. This is where tools such as
  [Sionna](https://nvlabs.github.io/sionna/) live.
- **Resources** (does it fit the chip?) come from **synthesis**: minutes a block (3 to 17 in the example).
- **Timing** (is every answer on time?) comes from **RTL simulation**, every clock cycle of the whole design:
  about 40 minutes for 17 ms of signal in the example.

## What AI changed, and what it did not

AI agents now write a large part of this: the models, and the hardware code itself (HLS C++ or Verilog). In
our experience they are good at it, and we do not claim they fail on large designs. But the vendor tools
still take as long as they did. An agent can write a design in minutes and then waits hours to learn what it
costs and whether it is on time.

![An AI agent writes the algorithm, the bit-exact model and the RTL, then calls the vendor tools and waits: design is much faster with AI, synthesis and RTL simulation are no faster](figures/talk_ai.png)

So the step that limits design is no longer writing hardware. It is **evaluating** it. The faster agents
write designs, the more designs there are to evaluate. That is why Waveflow is not another engine from
specification to RTL: good tools exist for that, and agents now write hardware well. It addresses the step
after: evaluating what was written.

## The usual shortcut, and when it fails

Teams avoid simulating every design at RTL with a shortcut: take each number from its cheapest source.
Performance from the bit-exact model on the long trace; resources by synthesizing each block once; timing
from a short RTL run, reading off each block's latency and assuming it holds. That is right when the latency
is fixed: an FFT, a FIR filter, a matrix multiply of fixed size.

It fails when **timing depends on the data**. The [emitter detector](../examples/aoa_detect/index.md) watches
twelve streams of a three-sector site, traced with NVIDIA Sionna RT, and runs an angle-of-arrival search only
when a block's energy crosses a threshold: the work follows the emitters.

![The detector's blocks with its three sources of timing: buffer overflow in the capture memory, contention for the shared search units and memory port, and the computation delay of a search](figures/talk_timing.png)

Twelve streams share one to four search units. A block that waits too long for one is overwritten in memory,
and its answer is lost. How often that happens depends on where the emitters are, how long they stay and how
many sectors one lights up at once. No short run, and no per-block latency, answers it: the only way to know
is to simulate the whole design on long, realistic traces, and every design needs its own run. For hardware
that answers in real time, a late answer is a wrong answer.

The same holds for most of what makes modern radios interesting: shared accelerators, schedulers, queues,
reconfigurable dataflows, bursty traffic.

## Waveflow's answer

A fast, **calibrated** simulation of the whole design: bit-exact, timed by models measured on each block's
own RTL, and checked against the RTL of whole designs. It runs every design on long traces in seconds, and the
vendor tools are needed once per block rather than once per design.
[How it works](./how_it_works.md) explains it; [Results and status](./status.md) says what has been measured;
[Build with an agent](../gettingstarted/agents.md) is how to use it.

## Who it is for

- **Wireless and DSP researchers** who want the hardware cost of an algorithm (resources, latency, lost
  blocks) measured on realistic traffic, not estimated.
- **Hardware architects** exploring the structure of a design (buffering, sharing, scheduling) before
  committing to one.
- **Researchers in AI for hardware design**, who need an evaluation fast enough to put inside an agent's
  loop.
