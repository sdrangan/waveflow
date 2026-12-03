---
title: Overview
parent: Waveflow
nav_order: 1
has_children: true
summary: "Waveflow in four pages, for wireless and DSP researchers and the agents they use: why (AI writes hardware quickly but synthesis and RTL simulation are no faster, and timing that depends on the data needs long simulations of every design), how it works (a bit-exact simulation of the whole design, calibrated per block against RTL and checked against it), what has been measured (preliminary results on a Sionna-traced emitter detector), and how to build a design with an AI agent."
---

# Overview

Waveflow is a **Python framework for wireless and DSP hardware design**. AI now writes hardware quickly, but
synthesis and RTL simulation, which say what a design costs and whether it is on time, are as slow as ever.
Waveflow adds a **fast, calibrated simulation of the whole design**, bit-exact and checked against the RTL, so
many designs can be evaluated on long, realistic traces, by a person or by an agent.

- **[Why Waveflow](./motivation.md)**: the hardware flow, what AI changed, and why the usual shortcut fails
  when timing depends on the data.
- **[How it works](./how_it_works.md)**: the calibrated simulator, why it pays, why its numbers can be
  trusted, and what is built.
- **[Results and status](./status.md)**: what has been measured (preliminary), what has not, and what is
  next.
- **[Build with an agent](./agents.md)**: how to set up an AI coding agent with Waveflow and what to expect.
