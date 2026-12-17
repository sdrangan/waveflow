---
title: What next
parent: Get started
grand_parent: Waveflow
nav_order: 9
summary: "Step 9 of the Get started conversation: where to go from the channel estimator. Exploring designs, where Waveflow's calibrated simulation earns its keep (the emitter detector, 648 designs); larger reference examples (shared units, memory, a host, a CPU, ray-traced RF); and a design of your own, starting from the same first prompt."
---

# What next

The channel estimator went from a question to calibrated RTL. It is fixed-rate, so the timed model only
confirmed a formula. The next steps are the ones where it does more.

## Explore designs

A design has choices: how many units, how deep a buffer, what is shared. When the timing depends on the
data, the best choice shows only in a simulation of the whole design under realistic traffic, and that is
what Waveflow is for. [Explore designs](../overview/explore.md) shows it on a Sionna-traced emitter
detector: 648 designs, the calibrated simulation giving the RTL's answers in seconds, and an agent finding
the best design with less tool time. The study is in
[Agentic design-space exploration](../evaluation/agentic_dse/index.md).

For the estimator, a prompt to try (a suggestion, not one from the run):

> **You:** Now the cell is loaded: several users, each with its own allocation, sharing one filter. What
> does it take to keep up, and how much buffering?

## Larger examples

Each has a page that says what it shows; the code is in `examples/`. A few to start from:

| example | what it adds |
|---|---|
| [Free-running polynomial](../examples/stream_kernel/index.md) | the smallest kernel: the API, one piece at a time |
| [An FFT correlator](../examples/fft_corr/index.md) | library FFTs as blocks in your own design |
| [One FFT shared by every channel](../examples/os_filterbank/index.md) | a shared unit, an arbiter, results routed back |
| [Histogram with shared memory](../examples/shared_mem/index.md) | the payload in memory, buffers by address |
| [Emitter detection and AoA](../examples/aoa_detect/index.md) | timing that depends on the data; the design-space study above |
| [A channel sounder in a ray-traced street](../examples/rt_sounder/index.md) | a Sionna-traced channel between the converters |
| [Micro-scheduler on a CPU](../examples/cpu_sched/index.md) | software on a calibrated processor, beside the hardware |
| [CG as a vector program](../examples/vecunit_cg/index.md) | an algorithm as a program on the programmable vector unit |

All of them: [Examples](../examples/index.md).

## A design of your own

Start where this section did: the [first prompt](initdesign.md), with your own algorithm. Two of the
other prompts on that page, CFO estimation and a channelizer, were each taken to a timed model by a fresh
agent; [From a question to a model](../evaluation/agent_skills/question_to_model.md) reports how
long it took and where the agent went wrong.

When you move to a coding agent, make a folder of your own outside this repository and run
`waveflow init` in it ([the brief](brief.md) says how). The [guide](../guide/) is what the agent reads; you
can read it too, starting from the [architecture](../guide/systems/index.md).

## Where Waveflow helps, and where it does not

The [Overview](../overview/) says it plainly: for a fixed-rate design, an untimed golden and one RTL run
are enough. Waveflow adds a calibrated, timed model of the whole design, which pays when timing depends on
the data and there are many designs to compare.
