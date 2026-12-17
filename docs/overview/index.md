---
title: Overview
parent: Waveflow
nav_order: 1
has_children: true
summary: "Waveflow in four pages, for wireless and DSP researchers and the agents they use: why (AI writes hardware quickly but synthesis and RTL simulation are no faster, and timing that depends on the data needs long simulations of every design), how it works (a bit-exact simulation of the whole design, calibrated per block against RTL and checked against it), what has been measured (preliminary results on a Sionna-traced emitter detector), how to build a design with an AI agent, and how it compares with other tools."
---

# Overview

Waveflow is a **Python framework for wireless and DSP hardware design**. AI now writes hardware quickly, but
synthesis and RTL simulation, which say what a design costs and whether it is on time, are as slow as ever.
Waveflow adds a **fast, calibrated simulation of the whole design**, bit-exact and checked against the RTL, so
many designs can be evaluated on long, realistic traces, by a person or by an agent.

- **[Try it](./try.md)**: a first conversation with an AI assistant that uses Waveflow, from a
  question in your own words to a block diagram, in a few minutes.
- **[Why Waveflow](./motivation.md)**: the hardware flow, what AI changed, and why the usual shortcut fails
  when timing depends on the data.
- **[How it works](./how_it_works.md)**: the calibrated simulator, why it pays, why its numbers can be
  trusted, and what is built.
- **[Explore designs](./explore.md)**: design-space exploration, what Waveflow is for, on an example:
  the simulator against the RTL, the search made cheaper, and agents using it.
- **[Results and status](./status.md)**: what has been measured (preliminary), what has not, and what is
  next.
- **[Build with an agent](./agents.md)**: how to set up an AI coding agent with Waveflow and what to expect.
- **[Waveflow and other tools](./compare.md)**: Sionna, MATLAB HDL Coder, Vitis HLS, SystemC, Chisel and
  PyMTL, gem5, GNU Radio: where Waveflow fits, and where it is weaker.
