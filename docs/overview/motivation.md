---
title: Motivation
parent: Overview
grand_parent: Waveflow
nav_order: 1
---

# Motivation

Waveflow is written for wireless and signal-processing researchers who want to know what their algorithm
costs in hardware, and to explore that cost the way they already explore an algorithm: by simulation, over
many designs and long traces. This page says what problem it addresses, what it does about it, and what has
been measured so far.

## How hardware is designed today

A wireless algorithm reaches a chip in five steps, usually split between two teams:

![The five steps from algorithm to chip, split between a systems team and a hardware team, with the number each step gives: performance from the bit-exact model, resources from synthesis, timing from RTL simulation](figures/talk_flow.png)

*Times from the [emitter-detection example](../examples/aoa_detect/index.md): Vitis HLS, Vivado and xsim
2025.1, AMD xczu48dr RFSoC at 250 MHz.*

- **Performance** (rate, SNR, BLER, MSE, ...) comes from the floating-point model and then the **bit-exact**
  model: the hardware's exact arithmetic, fast enough for long traces. This is where tools such as
  [Sionna](https://nvlabs.github.io/sionna/) live.
- **Resources** (does it fit the chip?) come from **synthesis**: minutes to an hour a block.
- **Timing** (is every answer on time?) comes from **RTL simulation**, every clock cycle of the whole design:
  about 40 minutes for 17 ms of signal in the example.

## What AI changed, and what it did not

AI agents now write a large part of this: the models, and the hardware code itself (HLS C++ or Verilog). In
our experience they are good at it, and we do not claim they fail on large designs. But the vendor tools
still take as long as they did. An agent can write a design in minutes and then waits hours to learn what it
costs and whether it is on time.

![An AI agent writes the algorithm, the bit-exact model and the RTL, then calls the vendor tools and waits: design is much faster with AI, synthesis and RTL simulation are no faster](figures/talk_ai.png)

So the step that limits design is no longer writing hardware. It is **evaluating** it. The faster agents
write designs, the more designs there are to evaluate.

## The usual shortcut, and when it fails

Teams avoid simulating every design at RTL with a shortcut: take each number from its cheapest source.
Performance from the bit-exact model on the long trace; resources by synthesizing each block once; timing
from a short RTL run, reading off each block's latency and assuming it holds. That is right when the latency
is fixed: an FFT, a FIR filter, a matrix multiply of fixed size.

It fails when **timing depends on the data**. The [emitter detector](../examples/aoa_detect/index.md) watches
twelve streams of a three-sector site, traced with Sionna RT, and runs an angle-of-arrival search only when a
block's energy crosses a threshold: the work follows the emitters.

![The detector's blocks with its three sources of timing: buffer overflow in the capture memory, contention for the shared search units and memory port, and the computation delay of a search](figures/talk_timing.png)

Twelve streams share one to four search units. A block that waits too long for one is overwritten in memory,
and its answer is lost. How often that happens depends on where the emitters are, how long they stay and how
many sectors one lights up at once. No short run, and no per-block latency, answers it: the only way to know
is to simulate the whole design on long, realistic traces. For hardware that answers in real time, a late
answer is a wrong answer.

## Waveflow: a calibrated simulator in the loop

Waveflow adds one model the usual flow lacks: **pysim**, a discrete-event simulation of the whole design
that is bit-exact *and* timed. Each block's timing and resource model is **calibrated** against its own
synthesis and RTL, in short runs, once per block. pysim then simulates every design on long traces in
seconds.

![The AI agent writes the bit-exact model and RTL and explores every design in pysim; timing and resource models, calibrated once per block from short RTL runs in the vendor tools, feed pysim](figures/talk_waveflow2.png)

This pays because the two tool costs grow differently. Synthesis and calibration are paid **once per block
configuration**: every design reuses them. RTL simulation is paid **once per design**, and the number of
designs is the product of the choices.

![67 block configurations against 516 designs: to evaluate every design takes about 360 hours with the traditional flow and about 18 hours with Waveflow](figures/talk_costs.png)

Three things make the simulator practical rather than one more model to maintain:

- **It is checked, not trusted.** pysim, the bit-exact golden and the RTL are compared word for word, and
  pysim's timing against the RTL's ([Functional verification](../guide/systems/verification.md)).
- **Calibration is automatic.** Each block is measured in a harness generated from its ports, and a system's
  timing is composed from its blocks' records, with nothing fitted to the system
  ([Timing and resources](../guide/systems/calibration.md)).
- **It comes from the same source as the hardware.** One Python description of each block, its messages and
  how blocks connect (pipelines, shared units, crossbars, memories) gives pysim, the generated HLS around the
  kernel, and the RTL testbench. There is no second model to keep in step.

## What has been measured

On the emitter detector ([Agentic design-space exploration](../evaluation/agentic_dse/index.md), preliminary):

- **pysim gives the RTL's answers.** On 5 of 7 whole designs at full load, every detection, every decision and
  the block-error rate are identical to the RTL's, and the block delay p99 is within 10 cycles.
- **Evaluating every design** costs about 18 tool-hours against about 360 (computed from measured per-run
  costs, Vitis HLS, Vivado and xsim 2025.1).
- **A search is cheaper, by less.** A black-box optimizer that simulates only some designs finds the best one
  with 2.1 to 3.1 times less tool time. Synthesis, the same in both arms, caps the gain.
- **Agents use it.** In 44 pilot runs every agent found the optimum; those with pysim used 1.1 to 3.5 times
  less tool time, for under a dollar a run.

The agent results are pilots, one run per arm per objective, on a design space small enough that both arms
reach the optimum. The [evaluation page](../evaluation/agentic_dse/index.md#what-this-does-not-show-yet) lists
what they do not show yet. There is also a [15-minute talk](https://sdrangan.github.io/waveflow/presentations/agentic_dse/)
that walks through this page for a wireless audience.

## What else Waveflow offers, not yet measured

These are built, but their value has not been measured. We state them as hypotheses:

- **Composing complex topologies.** Shared units, arbiters, credit loops and memories are blocks with
  tested models and HLS, so a design is assembled rather than written. Whether that shortens design time
  against writing HLS directly is an open question.
- **One source for the systems and hardware teams.** The golden, pysim, the HLS around each kernel and the
  testbench come from one Python description, instead of two teams exchanging test vectors.
- **Simulation with the rest of the system.** pysim runs the hardware beside a ray-traced channel
  ([the RF environment](../guide/rf/rfenv/index.md)), a host and a [processor model](../guide/cpu/index.md),
  so a question about the whole radio can be asked in one simulation.
- **AI tooling.** An [MCP server](../guide/ai_tooling/index.md) and skills give an agent the guide, the
  reference examples and a process for each kind of design. In our tests, agents did well without them
  too ([Agent skills](../evaluation/agent_skills/index.md)); their effect was mostly on cost and on a
  weaker model.

## Who it is for

- **Wireless and DSP researchers** who want the hardware cost of an algorithm (resources, latency, lost
  blocks) measured on realistic traffic, not estimated.
- **Hardware architects** exploring the structure of a design (buffering, sharing, scheduling) before
  committing to one.
- **Researchers in AI for hardware design**, who need an evaluation fast enough to put inside an agent's
  loop.

Next: [the AI loop](./aiharness.md).
