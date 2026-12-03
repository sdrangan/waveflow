---
title: Project status
parent: Overview
grand_parent: Waveflow
nav_order: 7
---

# Project status

Waveflow is **early-stage research software**. The foundation — the type system, the simulator, the build graph, and the codegen path to Vitis HLS — is built and works end to end, and is validated **bit-for-bit
against the real toolchain** on a growing set of modules and on the first multi-module systems. What does
*not* exist yet is a design on a board or a head-to-head comparison against existing frameworks. This page is an
honest snapshot of where that line currently sits.

## What works today

While the project is early, the **core of the Waveflow framework is developed and validated end to end**:

- A rich set of [data schemas](../guide/schema/)
are already supported.  These schemas 
include fixed and floating point [fields](../guide/schema/python/fields.md), and [data lists](../guide/schema/python/datalists.md), [data unions](../guide/schema/python/dataunion.md), [data arrays](../guide/schema/python/dataarrays.md) with full numpy [vectorization](../guide/vectorization/).
Users can auto-generate the corresponding Vitis code, verified to match the Python model bit-exact.
- Core [interfaces](../guide/interface/) such as HLS stream, AXI memory-mapped, and other memory interfaces are also in place.  Users can create [hardware modules](../guide/flows/modules.md) with the interfaces, auto-generate Vitis HLS code implementing core transactions including block and pipelined reads of raw data and schemas.  These have also been verified as functionally correct and cycle approximate.  Hardware modules support [parameterization](../guide/flows/parametrization.md).
- A SimPy-based discrete-event simulator (DES) has also been developed, enabling cycle-approximate timing of processing and interface transactions of the hardware modules.
- A [build DAG](../guide/build/)
has been developed that provides pre-built steps for the [system flow](../guide/systems/flow.md): DES simulation, code generation, csynth, RTL simulation under Vivado's simulator (XSI), and the comparison of the RTL against the DES.  Tools are available for timing and resource extraction, [calibration](../guide/systems/calibration.md) and visualization enabling closed-loop functional and timing verification.  (The older Vitis C-simulation / co-simulation path is kept under [Legacy flows](../guide/legacy/index.md).)
- The framework has been validated **end to end**
on a set of [examples](../examples/), from individual kernels over a variety of interfaces to multi-module systems: a three-stage pipeline ([block_eq](../examples/block_eq/index.md)), two kernels, a memory and a host on a bus ([markov](../examples/markov/index.md)), and a CG detector composed from two linear-algebra modules ([mimo_cg](../examples/mimo_cg/detector.md)).  The validation demonstrated bit-exact match and near exact timing match with proper calibration ([Timing and resources](../guide/systems/calibration.md)).
- An [MCP server](../guide/ai_tooling/index.md) gives an AI assistant the guide, the reference examples and a process per system shape (experimental).




## What is coming next?

Several new core modules and capabilities are on the horizon.

- **More complex modules**.  The Vitis L1 SSR FFT is already wrapped as a module ([vitis_fft](../examples/vitis_fft/index.md), with Waveflow's own [SSR FFT](../examples/ssr_fft/index.md) beside it); more Vitis L1 DSP blocks will follow.
- **Larger integrated systems.** Composing the individually-verified modules into working subsystems — [block_eq](../examples/block_eq/index.md), [markov](../examples/markov/index.md), the conjugate-gradient detector and the emitter detector below are the first.
- **Agentic DSE at scale.** The [agent studies](../evaluation/agentic_dse/index.md) so far are pilots; the scored study and larger design spaces come next. The [MCP developer tooling](../guide/ai_tooling/index.md) is built (experimental).
- **Model calibration tools.** Timing and resource models are already fitted from measured data, per module, and composed ([Model calibration](../guide/calib/index.md)); more of the system — such as memory traffic under contention — remains to be modeled.
- **Comparative benchmarks.** Measuring Waveflow against PyMTL / Chisel / HLS on design productivity and result quality (simulation speed is measured first, in [Evaluation](../evaluation/index.md)).
- **The board.** IP packaging and a validated block design are built; the processor in the block design, the board and the bitstream come next ([Toward the board](../guide/flows/bitstream_ipi.md)).
- **The full [SALSA](./salsa.md) machine** — the long-term target the whole foundation is building toward.

## The current milestone: an emitter detector, explored by agents

The current system-level result is the [emitter detector](../examples/aoa_detect/index.md): twelve streams of
a three-sector site, ray-traced with NVIDIA Sionna RT, searched for arrivals and departures with an
angle-of-arrival estimate, on an `xczu48dr` RFSoC at 250 MHz. Its timing depends on the data -- the search
units are shared, and a block that waits too long is lost -- which is the case the usual shortcut cannot
answer ([Motivation](./motivation.md)).

Measured with Vitis HLS, Vivado and xsim 2025.1 ([Agentic design-space exploration](../evaluation/agentic_dse/index.md),
preliminary):

- pysim gives the RTL's answers on 5 of 7 whole designs at full load (every count identical, the delay p99
  within 10 cycles), for about a two-hundredth of the cost per design;
- a black-box optimizer finds the best design with 2.1 to 3.1 times less tool time with pysim;
- in 44 pilot runs every agent found the optimum, and those with pysim used 1.1 to 3.5 times less tool time.

What it does not show yet: the agent results are pilots on a space small enough that both arms reach the
optimum. The pre-registered study, and the larger one the replay makes cheap, are next.

**The earlier step** was a [conjugate-gradient MIMO detector](../examples/mimo_cg/detector.md) composed from
the [linear-algebra modules](../guide/dsp/linalg_common.md), matched to its bit-exact model at RTL and explored
with calibrated cost models against a 1,440-build brute force (Vitis 2024.1). Its agentic study is paused while
its architecture is reworked.

## Trajectory

> verified foundation → the CG demonstrator → the emitter detector and its agentic study **(here)** → the
> scored and scaled studies → additional [SALSA](./salsa.md) tiles → the full reconfigurable system

The foundation is built; the question now is how much the fast simulator is worth, measured on real designs.
