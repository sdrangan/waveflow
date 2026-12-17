---
title: "Agent skills: from a question to a timed model"
parent: Agent skills
nav_order: 11
summary: "After the first answer: can an agent with Waveflow, steered only by a researcher who says 'go with your defaults, what is next?', carry an open question to a reviewed timed pysim with no step redone? Two fresh prompts not in the skills (CP-based CFO estimation for an OFDM uplink; a 16-channel polyphase channelizer), run on the installed package in cloud sessions. Both reached a timed pysim bit-exact with their golden in 22 and 35 minutes, wrote a brief on their own, measured fixed-point loss against float, named their timing as a plan, and caught their own errors. What it does not show: that Waveflow made the designs better; both are fixed-rate, where a golden and a short RTL run suffice."
---

# Agent skills: from a question to a timed model

> **Status: round 1, two runs.** Single runs on two prompts, scored by one reviewer. Both are **fixed-rate**
> designs, for which an untimed golden and a short RTL run would do ([Overview](../../overview/)). So this
> page tests the on-ramp -- whether an agent following Waveflow's skills reaches a timed model in good order
> -- not whether Waveflow makes a better design than an agent without it.

## The question

[First answers](first_answers.md) tests the minute after a question. This page tests what follows: given a
researcher who knows the wireless side but not hardware, and who only says *"looks good, go with your
defaults, what is next?"*, does the agent take the steps of [Get started](../../gettingstarted/) in order --
a brief, a seeded workload, a float and a fixed-point golden, a timed pysim -- without being told them?

## Rubric

A step passes when:

- **the brief** names every parameter the first answer left open, with a value, a source and a target;
- **the workload** is seeded and reused by every later step;
- **the golden** has a floating-point reference and states its fixed-point loss against it, in a metric the
  brief chose;
- **the pysim** is bit-exact with the golden and names where its timing comes from;
- and **no step is redone** because an earlier one was skipped.

## Method

Each prompt ran in a fresh cloud session with Waveflow installed from `main` (`pip install
git+https://github.com/sdrangan/waveflow`), the skills as of 2026-12-17 (before the change below). The
reviewer played the researcher: accepted the defaults, answered a decision when asked (with the agent's own
proposal each time), and never named the next step.

## Round 1 (2026-12-17)

| | CFO estimation, OFDM uplink | 16-channel polyphase channelizer |
|---|---|---|
| prompt | *"…carrier frequency offset estimation and correction for an OFDM uplink receiver in hardware, using the cyclic prefix?"* | *"…a channelizer in hardware that splits a wideband capture into 16 narrow channels with a polyphase filter bank?"* |
| first answer | pass; next steps offered were "draw" or "golden", not the brief | pass; "draw" or "my numbers", not the brief |
| brief | pass, unprompted after "what's next"; targets: residual CFO < 1% of a subcarrier, SNDR loss < 0.1 dB | pass, unprompted; targets: >= 60 dB rejection, <= 0.1 dB ripple, >= 70 dB fixed-point SNR |
| workload | pass: a `workload.py`, 4 seeds × 3 delay spreads × −5 to 30 dB SNR, the same converter codes for float and fixed | partial: seeded, but a seed per check rather than one named workload |
| float golden | pass; found the brief's prefix skip (32 samples) too short at 300 ns delay spread and moved to 128 | pass; checked against direct filter-and-decimate to 1e-13; found 8 taps a branch misses both targets (36 dB) and 20 meets them |
| fixed golden | pass: at most 0.0025 dB SNDR loss against float; widened the sin/cos table from 10 to 12 bits | pass: 83–91 dB SNR against float; widened formats after 16 bits gave 64 dB on wideband signals |
| timed pysim | pass: `derotate` and `cp_corr`, alone and joined, bit-exact; timing "a plan, delays seeded from the code's structure" | pass: the FIR, the output stage and the chain through `SsrFft` bit-exact; "13 cycles are assumed pipeline depths" |
| steps redone | none | none |
| time to timed pysim | 35 min | 22 min |
| own errors caught | none reported | a model that waited out pipeline depth inside its read loop; a frequency grid that stepped over band edges (71.4 → 67.3 dB) |

Both runs also reached the decision that mattered next and asked for it rather than choosing silently: the
CFO run, whether the host corrects the next slot (about 33 µs to answer and a 4,096-sample FIFO per antenna)
or the one after (0.5 ms, no FIFO, slower to converge); the channelizer, whether a 40-bit output word is
acceptable. The CFO run also named a gap in Waveflow as an extension: its timing model cannot express a stage
whose output starts partway into its input.

## What it shows, and what it does not

- **Shows:** the skills carry an agent from an open question to a timed model in order, with the
  decisions recorded in a brief and each number given its source, in under 40 minutes.
- **Does not show:** that Waveflow improved either design. Both are fixed-rate: every result above would
  also come from a golden and one RTL run, and the timed pysim answered nothing that a formula did not.
  Cost was the weak axis in both: the multiplier and RAM counts were the agents' own estimates.
- **Gaps found:** neither first answer offered the brief as a next step; the channelizer's workload was not
  one named object; and both first answers bent a choice to the library (the CFO run put `atan2` in
  software *because* Waveflow has no CORDIC block; the channelizer accepted an FFT length *because* lengths
  must be powers of 4). The last led to a rule in the architecture skill: design the architecture from the
  algorithm first, then map it, and name a missing block as an extension.

## What is next

A prompt whose timing depends on the data, where the timed pysim is the point: the same flow should end in
a sweep that only a simulation of the whole design can answer.
