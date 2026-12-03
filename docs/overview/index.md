---
title: Overview
parent: Waveflow
nav_order: 1
has_children: true
---

# Overview

Waveflow is a **Python-native framework for algorithm and hardware co-design**, written first for wireless.
AI now writes hardware quickly, but synthesis and RTL simulation, which say what a design costs and whether it
is on time, are as slow as ever. Waveflow adds a **fast, calibrated simulation of the whole design**,
bit-exact and checked against the RTL, so many designs can be evaluated on long, realistic traces. The
simulation and the hardware are generated from one Python description of each block and how the blocks
connect.

This section covers the *why*, the *what*, and the *how* — plus the concrete system that motivates
Waveflow and an honest status:

- **[Motivation](./motivation.md)** — the problem (AI writes hardware fast, the tools that evaluate it are
  slow), Waveflow's calibrated simulator, what has been measured, and who it's for.
- **[The Python model](./pymodel.md)** — what a Waveflow module *is*: schemas, interfaces,
  parameters, and a behavior.
- **[The Waveflow flow](./flow.md)** — the two levels of simulation and the two-loop design
  methodology, end to end.
- **[The AI loop](./aiharness.md)** — what an agent gains from a fast evaluation, what the pilots
  measured, and what we no longer claim.
- **[SALSA](./salsa.md)** — the reconfigurable wireless system Waveflow was built for.
- **[Project status](./status.md)** — what works today, what's next, and the current milestone.

New to the project? The guide's [Waveflow Architecture](../guide/systems/index.md) says what is built,
and its [Flow Overview](../guide/systems/flow.md) walks one design — the
[free-running polynomial](../examples/stream_kernel/index.md) — through the whole flow, a page per
step. For the data types alone, the [basic vectorization example](../examples/basic_vec/index.md) is one
multiply-accumulate, bit-exact from Python to Vitis.
