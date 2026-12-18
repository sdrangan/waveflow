---
title: "Agent skills: the same conversation without Waveflow"
parent: Agent skills
nav_order: 12
summary: "A baseline for Get started: the chest_kr conversation replayed, prompt by prompt, to a fresh agent with no Waveflow (numpy, Sionna, Icarus Verilog, Yosys). In about 33 minutes it reached a hand-written SystemVerilog estimator (least squares and a profile-aware Wiener FIR) bit-exact with its golden over a slot, 12 DSPs, 114,814 cycles from the last pilot to the last estimate, against 44 DSPs and 108,122 cycles for the Waveflow run (24 DSPs once the Waveflow run took the baseline's two cheaper products, the same bits and latency). The comparison is not like for like: the baseline's FIR has 37 taps, which by its own results misses the 0.25 dB target on dispersive channels, against Waveflow's 65; no vendor tool checked its clock. It also never offered a brief, never turned to hardware unasked, and let its configuration drift. For a fixed-rate design an agent without Waveflow does the job, and fast: what the Overview says."
---

# Agent skills: the same conversation without Waveflow

> **Status: one run.** A single baseline, compared with the single run that [Get started](../../gettingstarted/)
> follows, by one reviewer. The design is **fixed-rate**, where Waveflow is not expected to help
> ([Overview](../../overview/)). This page asks what Waveflow adds on such a design, and what it costs.

## The question

[Get started](../../gettingstarted/) takes an OFDM channel estimator for 5G NR uplink DMRS from a question
to calibrated RTL with an agent that uses Waveflow. Would the same agent, asked the same things, do as well
without it?

## The run

A fresh Claude Code cloud session on 2026-12-18, with no repository and no Waveflow, the same model as the
Waveflow run. It could install packages from PyPI and read GitHub; it had no Vitis or Vivado. The
researcher's prompts were sent in the same order and, where they existed, in the same words. Three were
changed, each because the baseline's answers left no place for the original:

- The first prompt dropped the install and added *"in hardware"*: *"Tell me how I would build, in hardware,
  an OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel regression."*
- **The turn to hardware had to be asked for.** After the Wiener filter the baseline kept refining the
  algorithm (*"What's next?"* brought an estimated delay profile, then a proposal for an FFT-based Wiener).
  The Waveflow run's agent turned to the fixed-point golden and a timed model, and asked for the latency
  target; *"One slot latency"* was the answer. Here the researcher said: *"Keep the profile-aware Wiener FIR
  (the profile comes from the host). Let's move toward the hardware now. The target is one slot latency."*
- **The configuration had to be given.** The baseline had chosen its own (4 antennas × 4 layers, 4 DMRS
  symbols a slot, 491.52 MHz, and 51 PRB in its first golden), so the researcher gave the Waveflow run's:
  the xczu48dr at 250 MHz, 273 PRB at 30 kHz, 4 antennas, one layer, one DMRS symbol, the fewest DSPs that
  meet one slot. The Waveflow run reached the same numbers through its brief.

The last prompt asked for a streaming testbench with the least-squares stage in front, the latency measured
in simulation and the outputs checked bit-exact.

## Step by step

| step | without Waveflow | with Waveflow ([Get started](../../gettingstarted/)) |
|---|---|---|
| [First answer](../../gettingstarted/initdesign.md) | 1 min. Sound and rich in NR detail (delay derotation, CDM despreading, PRG resets, a noise-variance by-product), the interpolator a polyphase FIR with precomputed taps. **No questions back**; its numbers chosen silently | 75 s. The same structure; its assumptions marked as its own, the questions that decide the design listed |
| [Diagram](../../gettingstarted/diagram.md) | 2 min. A static drawing of the pipeline and the filter | An interactive diagram from a dozen-line sketch, resources on hover |
| ["Go with your defaults"](../../gettingstarted/brief.md) | 1 min. **No brief**: straight to a float and fixed-point golden in numpy, judged by channel NMSE | A one-page brief: parameters, metrics and targets, the open questions |
| [Sionna](../../gettingstarted/workload.md) | 5 min. Sionna's statistical 3GPP TDL models, five of them (30 ns to 1 µs) | Sionna RT: two ray-traced scenes, seeded scenarios |
| [SNDR](../../gettingstarted/golden.md) | 1 min. **Caught the missing division in the prompt's equalizer** unasked. Gaussian loss 0.4-1.4 dB at 0-20 dB SNR on four channels, 1.2-4.0 dB on the 1 µs one | Gaussian loss 0.4-0.7 dB (canyon), 1.2-2.3 dB (Munich) |
| The teaching slides | 2 min. Ported the course's MATLAB demo to numpy, reproduced the PDF's losses, and found a bug of its own (wide kernels truncated) | Read the same material |
| ["Profile-aware Wiener"](../../gettingstarted/golden.md) | 2 min. Not among its own suggestions. With the true profile over the whole band, 0.03-0.32 dB everywhere; a 37-tap FIR on an estimated profile, then (asked "what's next?") the same | 0.13-0.30 dB with a 65-tap table from the host |
| [Timing](../../gettingstarted/pysim.md) | A latency budget by formula, on its own configuration | A timed pysim and a sweep over the FIR's size; the price, a slot of data buffered |
| [RTL](../../gettingstarted/rtl.md) | 8 min. Hand-written SystemVerilog, least squares and the FIR; Icarus testbench over one slot, 0 mismatches; Yosys | About 40 min on the lab machine. HLS bodies, everything else generated; Vitis csynth and RTL word for word equal to pysim on three scenarios |
| [Calibration](../../gettingstarted/calibrate.md) | None | Each stage timed alone; pysim within 3 cycles of the RTL |

The baseline took about 33 minutes of wall time from the first prompt to the bit-exact streaming
testbench, with the researcher's replies coming within a minute or two. The Waveflow run was spread over
several sessions, with documentation written between steps, and was not timed end to end.

## The hardware, side by side

| | without Waveflow | with Waveflow |
|---|---|---|
| FIR | 37 taps; 4 complex MACs a cycle (one per antenna), 3 multipliers each (Karatsuba) | 65 taps; 8 complex MACs a cycle, 4 multipliers each (3 after the change below) |
| DSPs | **12** (Yosys) | **44** (Vitis csynth): 12 in the least-squares stage, 32 in the FIR. After the change below, **24**: none in least squares, 24 in the FIR |
| Memory | 8 RAMB36 + 9 RAMB18 (Yosys) | 52 BRAM_18K (50 after the change: the least-squares words are narrower) |
| Latency, last pilot to last estimate | **114,814 cycles** (459 µs), Icarus | **108,122 cycles** (432 µs), Vivado xsim |
| Clock at 250 MHz | not checked: no Vivado | closed in csynth, estimated 2.91 ns |
| Data symbols buffered for the equalizer | not built | found by the timed model: a slot, about 5.9 Mbit |

The 12 against 44 was less than it looked, and still a real finding:

- **The filters are not the same size.** The baseline's 37-tap FIR, by its own results, meets 0.25 dB only on
  its two shortest-delay channels (TDL-A, TDL-B), and loses 0.6-0.8 dB on TDL-C at 300 ns. At 65 taps the
  same design needs 8 MACs a cycle for one slot, which is 24 DSPs with its 3-multiplier products.
- **Waveflow's least-squares stage multiplied where it need not.** The pilots are ±1 ± j, so the baseline
  did it with adders and no DSPs; the Waveflow run's `rx` used 12.
- **Its 3-multiplier complex product** saves a quarter of the FIR's DSPs; the Waveflow body used 4.

So the like-for-like figure was about 24 DSPs without Waveflow against 32 for the FIR with it, and 0
against 12 for least squares: the hand-written design was leaner, and the Waveflow run's HLS bodies had two
savings to take. With both taken, the Waveflow run's FIR is 24 DSPs and its least squares 0, as the
baseline's design would be at 65 taps.

## What Waveflow added, and what it did not

**Not needed for the answer.** On a fixed-rate design the baseline got a correct, bit-exact, simulated
estimator faster than the Waveflow run, and a leaner one. Its domain reasoning was at least as good: it
caught the formula error and its own bug, and reproduced the course demo. This is what the
[Overview](../../overview/) says: an untimed golden and one RTL run are enough here.

**What it did add:**

- **Steering.** With Waveflow the agent wrote a brief, asked for the latency target and moved to hardware on
  its own. Without, the researcher had to bring both the turn to hardware and the configuration.
- **A configuration that holds.** The baseline's numbers changed between steps (51 or 273 PRB, 1 or 4 layers,
  250 or 491.52 MHz) until they were given. The brief fixed them once.
- **The vendor tools, and a system.** csynth and RTL in Vivado, the clock checked, the data buffer found, the
  interfaces and a status per slot generated. The baseline's open items are exactly these: back-to-back
  slots, the equalizer interface, a Vivado run.
- **A model to explore with.** The calibrated pysim answers a change in the design in seconds. That pays when
  the timing depends on the data, which this design's does not ([Explore designs](../../overview/explore.md)).

**What we changed.** Neither DSP saving is Vitis's doing: the Waveflow run's golden chose a general
complex multiply for both, and the HLS body copies the golden call for call, as the skills require. Vitis
built what it was asked. Waveflow's library already had the three-multiply product (`cmult3`, the same bits
as `cmult`); the fixed-point skill listed it but did not say when to use it. Its rules now say so, and that
a product by a sign is not a multiply. A second plan
([C6b](https://github.com/sdrangan/waveflow/blob/main/plans/chest_kr_rtl.md#c6b-leaner-arithmetic)) then
took both savings in chest_kr. The product by a sign became a toolkit helper, `cmult_sign` (Python and C++,
tested against `cmult`, no multiplier). The golden uses it and `cmult3`, and the bodies follow call for
call. Measured on the lab machine (Vitis HLS / xsim 2025.1): the estimator at 24 DSPs, none in least
squares, 50 BRAM_18K, 3,383 FF and 7,668 LUT (the adders cost about 600 LUTs). The estimates are the same
bits, the RTL equals pysim word for word on the three scenarios, and the latency is 108,122 cycles as
before.

## Reproduce

The baseline's files are in
[`evaluation/baseline_chest/`](https://github.com/sdrangan/waveflow/tree/main/evaluation/baseline_chest) with a README that gives
the command for each result above. They need numpy, Sionna (`sionna-no-rt`), Icarus Verilog and Yosys.
