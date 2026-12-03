---
title: The AI loop
parent: Overview
grand_parent: Waveflow
nav_order: 5
---

# Waveflow and AI: a fast loop for the agent

AI agents already write hardware well: the algorithm, the bit-exact model and the HLS or Verilog. What they
cannot do is make the vendor tools faster. An agent that explores a design space spends most of its time
waiting for synthesis and RTL simulation, and the hard questions -- does this design lose blocks under load?
is this answer on time? -- need the longest simulations ([Motivation](./motivation.md)).

Waveflow's part in this is an evaluation the agent can afford to run inside its loop: **pysim**, a simulation
of the whole design that gives the RTL's answers in seconds, and that is checked against the RTL rather than
trusted. The agent still uses the vendor tools, but once per block to calibrate and at the end to confirm,
not once per design.

## What is measured

On the [emitter detector](../examples/aoa_detect/index.md), the same agent (Claude Code, Claude Opus 5.5)
explored the design space twice, once with the traditional tools and once with pysim besides
([Agentic design-space exploration](../evaluation/agentic_dse/index.md), preliminary):

- in 44 pilot runs, **every agent found the optimum** in both arms;
- with pysim it needed **1.1 to 3.5 times less tool time**, for under a dollar a run;
- in the site pilot, the Waveflow agent ran pysim on all 648 designs and then checked the best four at RTL;
  the traditional agent reasoned from the units' costs and reached the same designs with twice the tool time.

That the traditional agent also found the optimum is itself a result: on a space this size, a capable agent
reasons its way there. Whether pysim changes *what* an agent finds, on larger spaces and tighter budgets, is
the next study.

## Do agents need Waveflow's structure?

Less than we expected. The [agent-skills evaluation](../evaluation/agent_skills/index.md) gave agents design
tasks with and without Waveflow's skills, and found most tasks at or near the ceiling in both arms: the guide
and the worked examples already carry a capable model. The skills helped most on a weaker model, on details no
example shows, and on cost (up to 55% fewer turns).

So we do not claim that Waveflow is what makes AI work for hardware. We claim something narrower: whatever
writes the design, a person or an agent, needs a fast and trustworthy way to evaluate it, and that is what
Waveflow provides.

## AI in Waveflow

- **AI-assisted design.** An agent writes one module at a time -- its Python model and its HLS body --
  against the generated message structs and ports, with the golden and the RTL comparison to check it
  ([Defining the kernel in Python and HLS](../guide/systems/hwmodule.md)). **Built, experimental**: the
  [MCP server](../guide/ai_tooling/index.md) and the skills give an assistant the guide, the reference
  examples and [frames](../guide/ai_tooling/frames.md) -- a process per system shape -- and
  [blind tests](../guide/ai_tooling/blind.md) run a fresh agent from a spec to a verified build.
- **Agentic design-space exploration.** An agent explores a design's parameters through a service that
  charges each tool its measured time ([Agentic DSE](../guide/dse/index.md)). **Built for the studies**: the
  service and the replay that answers from measured tables; exploration as a general framework tool is not.
- **The code generators are deterministic.** The structs, the tops, the testbenches and the `hwgen` body
  extractor are ordinary code, not an LLM, so what the agent writes is checked against a fixed reference.

These map onto [the Waveflow flow](./flow.md): the agent writes at **codegen** and explores in the **inner
loop**; the vendor tools stay in the **outer loop**, calibrating and confirming.
