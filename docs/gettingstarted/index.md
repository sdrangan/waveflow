---
title: Get started
parent: Waveflow
nav_order: 2
has_children: true
summary: "How to build a Waveflow model, from a chat, for a wireless or DSP researcher with no hardware background. To show the steps it takes a simple case, an OFDM channel estimator: a fixed-rate design for which Waveflow is not needed (an untimed golden and a short RTL run would do), chosen because it is quick to follow. An AI assistant installs Waveflow and walks from a question in your own words to an architecture and its block diagram (Try it), then a brief, a seeded workload, a float and a fixed-point golden, a timed pysim, and the HLS, RTL and calibration (Build with an agent, and the worked example)."
---

# Get started

You do not need to know hardware, or Waveflow's API, to begin: an AI assistant installs Waveflow and reads
its guide for you. This section shows how a Waveflow model is built, a step at a time, all from a chat.

> **A simple case, on purpose.** The worked example is an OFDM channel estimator for one user: a fixed-rate
> design, where an untimed golden and a short RTL run already say what it costs and whether it keeps up. So
> Waveflow is **not needed** for it ([Overview](../overview/)). It is here because it is quick to follow, and
> the steps -- a brief, a seeded workload, the golden in floating and fixed point, a timed simulation, the
> RTL and the calibration -- are the
> same ones a design whose timing depends on the data needs, where Waveflow is the point
> ([Explore designs](../overview/explore.md)).

- **[Try it](./try.md)**: a first conversation, from a question in your own words to an
  architecture and a block diagram, in a few minutes. Ready now.
- **[Build with an agent](./agents.md)**: set up an AI coding agent with Waveflow, the path a
  design takes and what you review at each step.
- **[From a question to RTL](../examples/chest_kr/index.md)**: the Try-it question carried a step at a
  time, with every decision recorded: a brief, a seeded workload, the golden in floating and fixed point,
  a timed pysim, then HLS bodies, csynth and RTL, word for word against pysim, and the pysim calibrated to
  within 3 cycles of the RTL.

What Waveflow is for, and the results so far, are in the [Overview](../overview/); the measurements under
[Evaluation](../evaluation/); the [Reference](../guide/) is written for agents and Waveflow developers.
