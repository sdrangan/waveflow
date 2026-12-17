---
title: Results and status
parent: Overview
grand_parent: Waveflow
nav_order: 3
summary: "What Waveflow has measured and what it has not. Preliminary, on an emitter detector for a Sionna-traced three-sector site (Vitis HLS, Vivado and xsim 2025.1): pysim gives the RTL's answers on three reference designs of the study (every count, decision and block-error rate, the delay p99 within 10 cycles) for about a two-hundred-and-fiftieth of the cost per design; an optimizer finds the best design with 2.4 to 3.4 times less tool time (provisional); short RTL traces miss it; in 44 pilot runs every agent found the optimum, with pysim using 1.1 to 3.5 times less tool time. Agents did well without Waveflow's skills too. What is built but unmeasured, what is next (the scored agent study, larger designs on the board), and the long-term target, the SALSA array processor."
---

# Results and status

Waveflow is **early-stage research software**. The flow from Python to RTL is built and checked bit for bit
against the real toolchain on a growing set of designs. The results below are **preliminary**: they come from
one design, and the agent results from pilots.

## What has been measured

The test design is the [emitter detector](../examples/aoa_detect/index.md): twelve streams of a three-sector
site, ray-traced with NVIDIA Sionna RT, searched for arrivals and departures with an angle-of-arrival
estimate, on an AMD `xczu48dr` RFSoC at 250 MHz. Its timing depends on the data: the search units are shared,
and a block that waits too long is lost. Eight parameters give 648 designs, 516 of which fit the chip. The
study runs at load 0.75, the heaviest traffic at which the space's front has three steps. All measured numbers
are from Vitis HLS, Vivado and xsim 2025.1
([Agentic design-space exploration](../evaluation/agentic_dse/index.md),
[the site study](../examples/aoa_detect/site_study.md)).

- **pysim gives the RTL's answers.** Three reference designs of the study, at full load (1,000 blocks), with the
  search unit's engine an RTL systolic array: every notification, every decision and the block-error rate
  are identical to the RTL's, and the block delay p99 is within 10 cycles. At the study's load 0.75 these
  RTL runs are next.
- **For about a two-hundred-and-fiftieth of the cost.** About 10 s of pysim against about 0.7 hours of RTL
  simulation per design for 2,000 blocks. A block is built once (a search unit in 17 minutes) and the whole
  design calibrated once (52 minutes).
- **What the study finds.** The study's two reference designs at load 0.75: a pool of buffers at $R = 2$ has a block
  error of 1.64% at a delay p99 of 6,595 cycles in 28% of the part; a ring of slots at $R = 4$ 1.73%, 6,671
  cycles, 39%. A ring with the pool's memory has 9.12%: it needs twice the memory.
- **A search gains less.** The same black-box optimizer finds the best design with 2.4 to 3.4 times less tool
  time with pysim (15 to 16 hours against 37 to 57). Synthesis, about 8 hours in every arm, caps the gain.
  This is provisional: RTL simulation is charged at full load's xsim speed until load 0.75's is measured,
  which favours pysim slightly. Short RTL traces mislead: the best design at two of the three resource
  levels has a block error of 4.92% on 2,000 blocks but looks like 6.4 to 7.0% on 200 or 500, so an
  optimizer on short traces never finds it.
- **Agents use it.** In 44 pilot runs (Claude Opus 5.5 in Claude Code), every agent found the optimum. With
  pysim they needed 1.1 to 3.5 times less tool time, for $0.26 to $0.79 a run. The site pilots ran on the
  earlier tables (full load, model v7); the scored runs will use the rebuilt ones.

**What this does not show yet.** The agent results are one run per arm per objective, on a space small enough
that both arms reach the optimum: the traditional agent reasoned its way there from the units' costs. The front's fast end, two designs
without catch-up at 4.70% and 4.86%, sits just under the 5% bar and crosses it on one seed of three at
10,000 blocks: the rule's edge is sharp. Whether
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
  ([Build with an agent](../gettingstarted/agents.md)).

## What is next

- **The study's designs at RTL at load 0.75**, and xsim's speed at that load, which settles the replay.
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
