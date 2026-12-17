---
title: Build with an agent
parent: Get started
grand_parent: Waveflow
nav_order: 2
summary: "How to design wireless or DSP hardware with Waveflow and an AI coding agent (Claude Code, VS Code chat): install Waveflow, run `waveflow init` in your own project folder to give the agent the Waveflow MCP server, skills and an AGENTS.md, then describe what you want in plain words. The agent picks an architecture, writes the specification (message formats, a bit-exact golden, test scenarios) and stops for your review, then builds the pysim model and the HLS and checks them against each other and against the RTL. What you get back, what it costs, and an example run."
---

# Build with an agent

Waveflow is meant to be used through an AI coding agent. You describe the hardware you want; the agent looks
Waveflow up, writes the design, simulates it and checks it. You review the decisions. This page is how to set
that up, the path a design takes, and what is ready.

> **What is ready.** The first step -- a question in your own words answered with a design, and that
> design drawn -- works on the questions we have tried ([Try it](./try.md),
> [First answers](../evaluation/agent_skills/first_answers.md)). The steps after it work, and each has been
> tested on its own ([Agent skills](../evaluation/agent_skills/index.md)), but taking one design through all
> of them with an agent is still being made smoother, one step at a time. Expect to steer.

## What you can ask for

Anything that processes samples or messages in an FPGA and talks to its neighbours over streams or memory.
For example, in your own words:

- *"An OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel regression."*
- *"A detector that watches eight channels and runs an angle-of-arrival search when a block's energy crosses
  a threshold. Two search units are shared by all channels. How deep must the buffers be to lose less than 1%
  of blocks?"*
- *"A filter, an FFT and a peak search as a pipeline, read from and written back to memory, started by a host
  over AXI."*

The last two are the kind of question Waveflow is for: the answer depends on timing under realistic traffic,
which the agent can measure in pysim over long traces ([Why Waveflow](../overview/motivation.md)).

## Set up

To ask and see a design drawn, a chat is enough ([Try it](./try.md)). To build one, use a coding agent
(Claude Code, or VS Code chat in Agent mode; other agents that speak MCP should work but are untested) on a
folder of your own. You need Python 3.10 or newer; Vitis HLS and Vivado 2025.1 only for synthesis and RTL
simulation.

1. **Install Waveflow** in a virtual environment. It changes often, so install the latest:

   ```bash
   pip install git+https://github.com/sdrangan/waveflow
   ```

   The package carries the guide and the reference examples the agent searches. To run the examples
   themselves, or to change Waveflow, install a clone instead (`pip install -e ".[dev]"`).

2. **Set up your project folder**, with the environment active:

   ```bash
   cd /path/to/my_project
   waveflow init
   ```

   This gives any agent in that folder the Waveflow **MCP server** (search over the guide and the examples,
   and a step-by-step process per kind of design), the Waveflow **skills**, and an `AGENTS.md` telling it how
   to look Waveflow up.

3. **Open the folder in your agent** and describe what you want.

The details, and how to check the connection, are in
[Installing the MCP server](../guide/ai_tooling/mcp_setup.md).

## The path a design takes, and what you review

Waveflow is recent, so the agent does not know it from training: the setup tells it to look every name up,
and gives it a process for each kind of design (one kernel, a pipeline, kernels on a bus, ...). The design
moves in steps, and each ends with something for you to check.

1. **The first answer and its diagram.** The design in Waveflow's terms, what it depends on, the questions
   that decide it -- and, if you ask, an interactive block diagram drawn from a short sketch. *Review:* the
   assumptions and the regime you are in. **Ready.**
2. **The specification.** The architecture and the closest reference example; the message formats; a
   bit-exact **golden** model in plain Python; the test scenarios with their expected outputs; the design
   decisions. Then the agent **stops for your review**. This is where your knowledge of the algorithm
   matters most.
3. **The simulation.** Each block's pysim model, tested alone against the golden, then the whole design, on
   traces as long as you like, with calibrated timing: lost blocks, delays, queue depths. *Review:* the
   counts and the timing against what you expected.
4. **The hardware.** The HLS body of each block, the generated tops, synthesis and RTL simulation, checked
   against pysim word for word. *Review:* resources and exact cycle counts.
5. **Exploration.** Change the parameters and re-run pysim, or let the agent search the design space within
   a budget of tool time ([Agentic design-space exploration](../evaluation/agentic_dse/index.md)).
   *Review:* which design is best, and by how much.

When Waveflow lacks something the right design needs (a block, an interface, an option), the agent is told to
say so and propose the extension, not to work around it.

## What you get back

- **A design that simulates in Python** on traces as long as you like, with the hardware's arithmetic and
  calibrated timing: lost blocks, delays, queue depths, beside a ray-traced channel if you want one.
- **HLS and RTL generated from it**, with resources from synthesis and exact cycle counts from RTL
  simulation, checked against the Python.
- **A design space to explore**: change the parameters and re-run pysim, or let the agent search it.

## What to expect

- **A small design takes minutes to reach simulation.** In a held-out test, an agent went from an empty
  folder to a passing pysim model of a shared-FFT design in 14 minutes
  ([Shared kernels](../evaluation/agent_skills/shared_kernel.md)). Synthesis and RTL simulation then take
  their usual minutes to hours.
- **Agents do well, and still miss things.** In the [agent-skills tests](../evaluation/agent_skills/index.md),
  runs scored at or near the ceiling on most tasks, and every run found something to fix in Waveflow's
  instructions. Review the specification stage carefully.
- **It is research software.** The MCP server and skills are experimental, and the board flow runs only simple accelerators so far
  ([Results and status](../overview/status.md)). Feedback is welcome: open an issue on
  [the repository](https://github.com/sdrangan/waveflow).
