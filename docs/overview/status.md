---
title: Results and status
parent: Overview
grand_parent: Waveflow
nav_order: 3
summary: "What Waveflow has measured and what it has not. Preliminary, on an emitter detector for a Sionna-traced three-sector site (Vitis HLS, Vivado and xsim 2025.1): pysim gives the RTL's answers on 5 of 7 whole designs for about a two-hundredth of the cost; evaluating all 516 designs takes about 18 against 360 tool-hours; an optimizer finds the best design with 2.1 to 3.1 times less tool time; in 44 pilot runs every agent found the optimum, with pysim using 1.1 to 3.5 times less tool time. Agents did well without Waveflow's skills too. What is built but unmeasured, what is next (the scored agent study, larger designs on the board), and the long-term target, the SALSA array processor."
---

# Results and status

Waveflow is **early-stage research software**. The flow from Python to RTL is built and checked bit for bit
against the real toolchain on a growing set of designs. The results below are **preliminary**: they come from
one design, and the agent results from pilots.

## What has been measured

The test design is the [emitter detector](../examples/aoa_detect/index.md): twelve streams of a three-sector
site, ray-traced with NVIDIA Sionna RT, searched for arrivals and departures with an angle-of-arrival
estimate, on an AMD `xczu48dr` RFSoC at 250 MHz. Its timing depends on the data: the search units are shared,
and a block that waits too long is lost. Eight parameters give 648 designs, 516 of which fit the chip. All
numbers are from Vitis HLS, Vivado and xsim 2025.1
([Agentic design-space exploration](../evaluation/agentic_dse/index.md)).

- **pysim gives the RTL's answers.** On 5 of 7 whole designs at full load (1,000 blocks), every detection,
  every decision and the block-error rate are identical to the RTL's, and the block delay p99 is within 10
  cycles. The other 2 differ by 1 or 2 notifications in 900, on a cycle-level knife edge.
- **For about a two-hundredth of the cost.** About 12 s of pysim against about 0.7 hours of RTL simulation
  per design for 2,000 blocks. Evaluating all 516 designs takes about 18 tool-hours against about 360,
  computed from measured per-run costs.
- **A search gains less.** The same black-box optimizer finds the best design with 2.1 to 3.1 times less tool
  time with pysim (16 to 19 hours against 34 to 59). Synthesis, about 9 hours in both arms, caps the gain. A
  cheaper RTL proxy, 200-block runs, misleads: it found the best design in only 3% and 7% of runs at two of
  the three resource levels.
- **Agents use it.** In 44 pilot runs (Claude Opus 5.5 in Claude Code), every agent found the optimum. With
  pysim they needed 1.1 to 3.5 times less tool time, for $0.26 to $0.79 a run.

**What this does not show yet.** The agent results are one run per arm per objective, on a space small enough
that both arms reach the optimum: the traditional agent reasoned its way there from the units' costs. Whether
pysim changes *what* an agent finds, on larger spaces and tighter budgets, is the next study. The replay that
answers an agent's tool calls from measured tables makes that study cheap: no FPGA tools, minutes and under
a dollar a run.

## Do agents need Waveflow's structure?

Less than we expected. The [agent-skills evaluation](../evaluation/agent_skills/index.md) gave agents design
tasks with and without Waveflow's skills, and most tasks were at or near the ceiling in both arms: the guide
and the worked examples already carry a capable model. The skills helped most on a weaker model, on details
no example shows, and on cost (up to 55% fewer turns). In a held-out test, an agent went from an empty folder
to a passing simulation of a shared-kernel design in 14 minutes, and found four gaps in the framework, since
fixed ([Shared kernels](../evaluation/agent_skills/shared_kernel.md)).

So we do not claim Waveflow is what makes AI work for hardware. The claim is narrower: whatever writes the
design, it needs a fast and trustworthy evaluation, and that is what Waveflow provides.

## Built, but not yet measured

These exist and are tested, but their value has not been measured. We state them as hypotheses:

- **Assembling designs with complex topologies.** Shared units, arbiters, credit loops and memories are
  library blocks with models and HLS, so a design is assembled rather than written. Whether that shortens
  design time against writing HLS directly is open.
- **One source for the systems and hardware teams.** The golden, pysim, the HLS around each kernel and the
  testbench come from one Python description, instead of two teams exchanging test vectors.
- **The whole radio in one simulation.** pysim runs the hardware beside a ray-traced channel, a host program
  and a calibrated [processor model](../guide/cpu/index.md) (a Cortex-A53 measured on gem5).
- **AI tooling.** An [MCP server](../guide/ai_tooling/index.md), skills and a process per kind of design
  ([Build with an agent](./agents.md)).

## What is next

- **The scored agent study**, pre-registered, then a scaled one: many runs, larger spaces, tighter budgets.
- **The board.** Board packaging has started: two accelerators, one controlled over AXI-Lite and one fed by
  DMA from the processor's DDR, build to overlays and run on an RFSoC4x2 from a PYNQ host, returning the
  expected results ([Board packaging](../guide/flows/board_packaging.md)). More complex blocks, whole systems and the data
  converters come next.
- **More of the system modelled**, such as memory traffic under contention
  ([Model calibration](../guide/calib/index.md)).
- **Comparisons with other flows** on design time and result quality.

**Earlier work.** Before the detector, a [conjugate-gradient MIMO detector](../examples/mimo_cg/detector.md)
built from the [linear-algebra modules](../guide/dsp/linalg_common.md) matched its bit-exact model at RTL and
was explored with calibrated cost models against a 1,440-build brute force (Vitis 2024.1).

## The long-term target

Waveflow was started for [SALSA](./salsa.md) (Spectrally Agile Large-Scale Arrays), an NTIA-funded NYU
project building 1,000-plus-element arrays for the FR3 band (6 to 24 GHz). Its processor is an array of tiles
whose processing elements are shared by several concurrent, reconfigurable flows (communication, sensing,
angle of arrival, nulling), so its timing depends on the workload everywhere. The emitter detector is a
small instance of that problem.

> verified foundation → the CG detector → the emitter detector and its agent pilots **(here)** → the scored
> and scaled studies → SALSA tiles → the full reconfigurable system
