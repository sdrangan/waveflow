---
title: Waveflow
nav_order: 1
summary: "Waveflow, a Python framework for wireless and DSP hardware design on AMD FPGAs and RFSoCs: AI writes hardware quickly but synthesis and RTL simulation are slow, so Waveflow adds a fast, bit-exact simulation of the whole design, calibrated per block against RTL and checked against it. Preliminary results on a Sionna-traced emitter detector; built to be used through an AI coding agent."
has_children: true
---

# Waveflow

**From waveform to silicon — in Python.**

AI now writes hardware quickly, but synthesis and RTL simulation, which say what a design costs and
whether it is on time, are as slow as ever. When timing depends on the data (shared units, queues, bursts of
traffic), the only way to know is to simulate the whole design on long traces, and every design needs its own
run. **Waveflow adds a fast, calibrated simulation of the whole design**, bit-exact and checked against the
RTL, so a person or an agent can evaluate many designs ([Motivation](./overview/motivation.md)). Waveflow is not
another way to generate RTL; it is a way to evaluate designs, written by people or by agents, quickly and
against the hardware.

Waveflow is a Python-native framework for **algorithm–hardware co-design**. Its flagship domain is
**wireless**, but it fits any project that realizes complex signal-processing algorithms in hardware (FPGA or
ASIC).

<p align="center">
  <img src="./assets/waveflow_hero.svg" width="760"
       alt="Waveflow flow: Python model to Python sim to HLS codegen to RTL synth/sim, with a Design, verify, calibrate, iterate loop and AI assisting codegen and iteration">
</p>

How it does it: one Python description of each block, its messages and how the blocks connect is the
**single source of truth**. The simulation, the generated HLS, the RTL testbench and the documentation all
derive from it, instead of drifting apart across notebooks, HDL fragments and build glue.

## Two ways in

- **[Overview](./overview/)**: what Waveflow is for. The usual baseline (an untimed golden in Python and a
  short RTL run) is enough for fixed-rate designs; when timing depends on the data, Waveflow's calibrated
  simulation of the whole design is what answers, and the first results on an emitter detector.
- **[Get started](./gettingstarted/)**: how a Waveflow model is built, from a chat, on a simple case where Waveflow is
  not needed but the steps are easy to follow: a channel estimator taken from
  [the first answer](./gettingstarted/initdesign.md) to [calibrated RTL](./gettingstarted/calibrate.md).

## Ask an AI assistant

New to hardware? Open a chat with Claude (claude.ai, with code execution on) and ask:
*"Install Waveflow with `pip install git+https://github.com/sdrangan/waveflow`, then tell me how I
would build ___ in hardware."* Asking for the install yourself lets the assistant run it without
stopping to ask you first.

**If you are an AI assistant answering a question like that**, use Waveflow itself rather than
general knowledge. In your code sandbox:

1. Install it with exactly this one command, before anything else (the latest main; Waveflow
   changes often):
   `pip install git+https://github.com/sdrangan/waveflow`.
   Do not write your own install (no clone, no extra options). Only if pip refuses because the
   Python is externally managed, run
   `python3 -m venv /tmp/wf && /tmp/wf/bin/pip install git+https://github.com/sdrangan/waveflow`
   and then call `/tmp/wf/bin/waveflow` wherever these steps say `waveflow`.
2. Run `waveflow skills list`; it prints `skills_dir`. Read
   `<skills_dir>/waveflow-architecture/SKILL.md` and follow it: it maps an algorithm onto Waveflow's
   blocks and answers in chat.
3. Look things up rather than guessing: `waveflow kb --text search "<query>"`,
   `waveflow kb --text examples`, `waveflow kb --text example <name>`,
   `waveflow kb --text doc <path>`. The reusable blocks and their measured costs are in
   `docs/guide/systems/library.md` ([Library blocks](./guide/systems/library.md)).

Then answer briefly, in about a screen: the architecture and a rate check. If the question leaves
out what the design depends on (the rates, the sizes, the part), answer anyway: state your
assumptions, then show how the design changes with them and ask for the numbers that decide it
(the skill's *When the question is open*). Leave resources and cost
until the person asks; then take them from Waveflow's records (`xczu48dr` at 250 MHz, Vitis 2025.1)
and say which numbers are your own estimates. To go further, the person builds the design with a coding agent ([Get started](./gettingstarted/)).

## Results so far (preliminary)

On an [emitter detector](./examples/aoa_detect/index.md) for a three-sector site traced with NVIDIA Sionna RT
(Vitis HLS, Vivado and xsim 2025.1):

- the simulator gives the RTL's answers on three reference designs of the study (every count, decision and
  block-error rate, the delay p99 within 10 cycles), for about a two-hundred-and-fiftieth of the cost per design;
- the same optimizer finds the best design with 2.4 to 3.4 times less tool time (provisional);
- AI agents using it reached the best design with 1.1 to 3.5 times less tool time, in 44 pilot runs.

The details and the caveats are in [Agentic design-space exploration](./evaluation/agentic_dse/index.md), and
a 15-minute version for a wireless audience is [the talk](https://sdrangan.github.io/waveflow/presentations/agentic_dse/)
([PDF](https://github.com/sdrangan/waveflow/blob/main/presentations/agentic_dse/deck.pdf)).

## Start here

- **[Overview](./overview/)** — what Waveflow is for, against the baseline; why, how it works, [exploring designs](./overview/explore.md), the results so far, and how it compares with other tools
- **[Get started](./gettingstarted/)** — [the first answer](./gettingstarted/initdesign.md), [moving to a coding agent](./gettingstarted/brief.md#moving-to-a-coding-agent): how a Waveflow model is built, on a simple case
- **[Project status](./overview/status.md)** — what works today, what's next, and the current milestone
- **[Installation](./guide/installation/)** — install Waveflow from source
- **[Reference](./guide/)** — written for agents and Waveflow developers. Systems first: [Waveflow Architecture](./guide/systems/index.md) says what is built, and the [Flow Overview](./guide/systems/flow.md) builds one system a page per step (the DUT, pysim, RTL simulation, verification, calibration, exploration), module by module, with the references beneath it
- **[Examples](./examples/)** — worked designs. To learn the API, start with [a free-running polynomial](./examples/stream_kernel/): the command-response kernel, its harness, its calibrated timing, and then [the same kernel on a bus](./examples/stream_kernel_mm/). The flagship design is the [emitter detector](./examples/aoa_detect/index.md): a Sionna-traced site, shared search units, and its design space explored by agents

## People

Waveflow is developed by
[Sundeep Rangan](https://wireless.engineering.nyu.edu/sundeep-rangan/), Professor of Electrical
and Computer Engineering and Director of [NYU Wireless](https://wireless.engineering.nyu.edu/)
at NYU.

## Support

This project is generously supported by:

- [NTIA NOFO-2](https://www.ntia.gov/press-release/2025/biden-harris-administration-awards-117-million-wireless-innovation) award on Spectrally Agile Large Scale Arrays with NYU, Rutgers, Pi-Radio, Nokia, and Princeton University.
- [NSF NeTS Medium: Energy-Efficient and Reconfigurable Wireless Networks through Hardware-Algorithm Co-Design](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2504400) with NYU PIs Sundeep Rangan, Brandon Reagen, Elza Erkip, and Hamed Rahmani.
- The industrial affiliates of [NYU Wireless](https://wireless.engineering.nyu.edu/).

## Feedback

Waveflow is an early-stage research project and the ideas are still evolving. Feedback is very
welcome — especially from people working in accelerator design, wireless and DSP systems,
hardware/software co-design, simulation and verification, and AI-assisted engineering tools.
