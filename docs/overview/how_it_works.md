---
title: How it works
parent: Overview
grand_parent: Waveflow
nav_order: 2
summary: "How Waveflow evaluates hardware designs fast: pysim, a discrete-event simulation of the whole design, bit-exact and timed by models calibrated once per block against its own RTL. Why that pays (synthesis adds up per block, RTL simulation multiplies per design: about 10 s against 0.7 hours a design), why its numbers can be trusted (golden, pysim and RTL compared word for word; per-block calibration composed with nothing fitted, giving the RTL's counts and block-error rates on whole designs; one Python source for the simulation, the generated HLS and the testbench), and what is built: pysim, csynth, RTL simulation under Vivado's simulator and a validated block design; on the board, the first accelerators run on an RFSoC4x2."
---

# How it works

[Why Waveflow](./motivation.md) ends on the problem: when timing depends on the data, only a simulation of
the whole design on long traces says whether it keeps up, and RTL simulation is far too slow to run on every
design. Waveflow's answer is one more model.

## A calibrated simulator in the loop

**pysim** is a discrete-event simulation of the whole design (in Python, on SimPy). It moves the real data,
bit for bit, through the same blocks, queues and memories as the hardware. Each block's timing and resources
come from **models calibrated against that block's own synthesis and RTL**, in short runs, once per block.
pysim then simulates every design on long traces in seconds.

![The AI agent writes the bit-exact model and RTL and explores every design in pysim; timing and resource models, calibrated once per block from short RTL runs in the vendor tools, feed pysim](figures/talk_waveflow2.png)

The vendor tools stay in the flow: to calibrate each block, and to confirm the few designs that matter at
the end. pysim also runs the hardware beside the rest of the system: a ray-traced channel
([the RF environment](../guide/rf/rfenv/index.md)), a host program, a [processor model](../guide/cpu/index.md).

## Why it pays: synthesis adds up, simulation multiplies

Synthesis and calibration are paid **once per block configuration**: every design reuses them. RTL
simulation is paid **once per design**, and the number of designs is the product of the choices.

![What each step costs on the detector: a block built once (a 16 by 16 search unit, 17 minutes), the whole design calibrated once (52 minutes), and one design simulated for 2,000 blocks in about 0.7 hours at RTL against about 10 seconds in pysim, about 250 times less](figures/talk_costs.png)

A search that simulates only some designs gains less: 2.4 to 3.4 times on the detector (provisional), because
synthesis, about 8 hours with or without pysim, is most of what is left ([Results and status](./status.md)).

## Why its numbers can be trusted

A fast model is only useful if it gives the hardware's answers. Three things make pysim's checkable rather
than assumed:

- **Every layer is compared, word for word.** A bit-exact golden (plain Python functions), pysim and the RTL
  are run on the same inputs. pysim must match the golden, and the RTL must match pysim word for word, on the
  real toolchain ([Functional verification](../guide/systems/verification.md)).
- **Timing is calibrated per block, then composed.** Each block's timing is declared as phases between
  handshakes at its own ports, and fitted against its RTL in a harness generated from those ports. A design's
  timing is composed from its blocks' records, with nothing fitted to the design, and checked against the
  whole design's RTL ([Timing and resources](../guide/systems/calibration.md)). When a composition misses,
  the miss names what is not yet modelled. On the detector, three reference designs of the study gave the RTL's
  counts, decisions and block-error rates exactly, and a delay p99 within 10 cycles.
- **One source.** Each block is described once in Python: its messages, its ports, its parameters and its
  behaviour. From that description come pysim, the message structs and the HLS top around the kernel's own
  HLS body, the RTL testbench and the calibration harness. There is no second model of the design to drift
  out of step ([Waveflow Architecture](../guide/systems/index.md)).

The building blocks for timing that depends on the data are part of the library, each with a bit-exact model,
a pysim model, an HLS body and tests: arbiters and demultiplexers for a shared unit, a dispatcher for a pool
of workers, credits that bound a loop, memory adaptors ([Shared kernels](../guide/systems/shared_kernels.md)).

## What is built

| target | what it gives | status |
|---|---|---|
| **pysim** | the whole design in Python: bit-exact data, calibrated (cycle-approximate) timing, beside a channel, a host or a processor | **built** |
| **csynth** | each HLS top synthesized by Vitis HLS: resources and clock | **built** |
| **RTL simulation** | the whole design's RTL under Vivado's simulator (XSI), every testbench part as its C++ twin: cycle-exact | **built** |
| **block design** | each device and memory packaged as IP and wired with AMD's crossbar in a validated Vivado block design: system resources | **built** (packaging and validation) |
| **bitstream and board** | an accelerator with the processor, PS DDR and DMA as an overlay on the RFSoC4x2 board, run from a PYNQ host | **started**: two accelerators run on the board ([Board packaging](../guide/flows/board_packaging.md)); larger blocks and the data converters next |

All of it is generated and run from Python, by a build graph whose steps (generate, simulate, synthesize,
compare) re-run only when their inputs change. The supported toolchain is Vitis HLS and Vivado 2025.1 on AMD
FPGAs and RFSoCs.

**Going deeper.** The guide is written for the agent that builds a design as much as for a person:
[Waveflow Architecture](../guide/systems/index.md) says what a design is made of, and the
[Flow Overview](../guide/systems/flow.md) walks one design through every step.
