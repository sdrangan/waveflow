---
title: Get started
parent: Waveflow
nav_order: 2
has_children: true
summary: "One design followed from a question in a chat to RTL, as a conversation with an AI agent: an OFDM channel estimator for 5G NR uplink DMRS pilots. Each page shows what was typed and what came back: the first answer, a block diagram, a brief, ray-traced channels from NVIDIA Sionna, the golden in floating and fixed point (where the metric changed the algorithm), a timed pysim, the HLS and RTL, and pysim calibrated against the RTL to within 3 cycles. The design is fixed-rate, so Waveflow is not needed for it: it was chosen because every step shows and is quick to follow."
---

# Get started: one design, from a chat to RTL

This section follows one design the whole way, as a conversation with an AI agent: what was typed at each
step, and what came back. You need no hardware background, and no knowledge of Waveflow's API: the agent
installs Waveflow and reads its guide for you.

## The design

An **OFDM channel estimator for 5G NR uplink DMRS pilots**: least squares on the pilots, an interpolator
between them, for 4 receive antennas at 100 MHz, on an AMD RFSoC at 250 MHz. A wireless researcher knows
the algorithm; the question is what it takes in hardware.

> **Waveflow is not needed for this design, and we chose it anyway.** A channel estimator for one user is
> **fixed-rate**: every slot takes the same path in the same time, so an untimed golden model and one short
> RTL run already say what it costs and whether it keeps up. Waveflow's simulation earns its keep when
> timing depends on the data -- shared units, queues, bursts of traffic -- and that is what the
> [Overview](../overview/) is about. This design was chosen because it is **quick to follow and every step
> shows**: a brief, a workload, a golden, a timed model, the RTL and the calibration, all on one small,
> familiar algorithm. The steps are the same on a design where Waveflow is the point.

## The conversation

| page | what you type | what comes back |
|---|---|---|
| [The first answer](initdesign.md) | *"Install Waveflow ..., then tell me how I would build an OFDM channel estimator ..."* | the architecture, its assumptions, what the host precomputes, the questions that decide it |
| [A block diagram](diagram.md) | *"Can you draw it?"* | an interactive diagram from a dozen-line sketch, and a rate check |
| [The brief](brief.md) | *"Go with your defaults. What's next?"* | one page fixing the parameters, the metrics and their targets; the move to a coding agent |
| [The workload](workload.md) | *"Can we generate a few environments in Sionna?"* | channels ray-traced in two scenes, seeded scenarios every later step reuses |
| [The golden](golden.md) | the metric you care about, then *"Profile-aware Wiener"* | floating point, then bit-exact fixed point; the metric changes the algorithm |
| [A timed model](pysim.md) | *"One slot latency"*, *"Keep P 8 one slot"* | the timed pysim, a sweep over the FIR's size, a timeline of a run, the price in memory |
| [The RTL](rtl.md) | *"Can you draft a plan ...?"*, then on a machine with Vitis: *"follow plans/chest_kr_rtl.md"* | HLS bodies, synthesis, RTL equal to pysim word for word, two faults only RTL found |
| [Calibration](calibrate.md) | the same plan, its last steps | the assumed timing replaced by measured; pysim within 3 cycles of the RTL |
| [What next](next.md) | | exploring designs, larger examples, a design of your own |

Your prompts are quoted as typed, trimmed with [...]. The agent's lines are paraphrased and its answers
summarized, with links to what it produced. Where a prompt is a suggestion rather than one from the run,
the page says so. Yours will differ in the details.

## What you need

- **To start**, either a chat ([claude.ai](https://claude.ai) with code execution on; fast, nothing to
  install) or a coding agent on a project folder of your own (Claude Code, or VS Code chat in Agent mode,
  with Python 3.10 or newer). [The first answer](initdesign.md#two-ways-to-start) gives the setup and the
  first prompt for each.
- **From the brief on**, the project folder: a chat is enough only for the first two pages.
- **For the RTL and calibration**, Vitis HLS and Vivado 2025.1. Without them, read those two pages for what
  happened.

Everything produced is in the repository: the code in
[`examples/chest_kr/`](https://github.com/sdrangan/waveflow/tree/main/examples/chest_kr), the technical
summary in [A channel estimator for 5G NR uplink](../examples/chest_kr/index.md), and the decisions in its
[brief](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md).
