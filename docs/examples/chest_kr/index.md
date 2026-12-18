---
title: A channel estimator for 5G NR uplink
parent: Examples
nav_order: 2
has_children: true
example_dir: examples/chest_kr
summary: "An OFDM channel estimator for 5G NR uplink DMRS pilots (100 MHz at 30 kHz, 4 antennas, the xczu48dr at 250 MHz), taken from a question in a chat to calibrated RTL with an agent: a brief, channels ray-traced with NVIDIA Sionna RT, a golden where the SNDR loss of an MMSE equalizer replaced the first answer's Gaussian kernel regression with a profile-aware Wiener filter (0.13-0.30 dB of loss against 0.4-2.3 dB), a timed pysim whose sweep picked 8 complex MACs a cycle for one slot of latency, and the RTL: 24 DSPs and 50 BRAM_18K (Vitis 2025.1; 44 DSPs before a baseline showed two cheaper products), word for word equal to pysim, pysim within 3 cycles of it. The design is fixed-rate, so it does not need Waveflow; it is the Get started design because every step shows."
---

# A channel estimator for 5G NR uplink

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside.

## The problem

A base station receiving a 5G NR uplink must know the channel on each of its 3,276 subcarriers and 4
antennas before it can equalize the data. The user sends known pilots, the DMRS, on every other
subcarrier of one symbol a slot. The estimator takes least squares on the pilots, interpolates between
them to every subcarrier, and hands the estimate to the equalizer within the slot's latency budget.

The question is what that takes in hardware: which interpolator keeps the equalizer's loss under a
quarter of a dB on real channels, how many multipliers keep up with 4 antennas at 100 MHz, and what the
latency costs.

> **This design does not need Waveflow.** The estimator is **fixed-rate**: every slot takes the same path
> in the same time, whatever the data. An untimed golden and one short RTL run would say what it costs and
> whether it keeps up. It is the [Get started](../../gettingstarted/) design because every step is quick to
> follow; what Waveflow is for -- timing that depends on the traffic -- is in the [Overview](../../overview/).

## What you will learn

1. **Choose the algorithm by the metric a receiver feels:** the SNDR loss of an MMSE equalizer on ray-traced
   channels, which replaced the first answer's interpolator ([the metric](golden.md#the-metric);
   `test_the_wiener_filter_meets_the_sndr_loss_target`).
2. **Split the work between host and hardware:** the host computes each user's table from its delay
   profile; the hardware is one FIR that applies whatever table it is loaded with
   ([what the host computes](theory.md#the-brief)).
3. **Size a datapath from a latency target** with a timed sweep, and find where its price is paid: 8 complex
   MACs a cycle meet one slot, and the equalizer buffers a slot of data ([sweeps](pysim.md#sweeps);
   `test_the_estimate_is_out_within_a_slot_at_p8`).
4. **Take it to RTL that equals pysim word for word**, each stage calibrated alone, so pysim stands within
   3 cycles of the RTL ([calibration](calibration.md); `test_pysim_is_three_cycles_early_of_the_rtl`).

## Results

| metric | value | part, clock | tool |
|---|---|---|---|
| SNDR loss of the estimate, 0-20 dB SNR | 0.13-0.18 dB street canyon, 0.21-0.30 dB Munich (target 0.25 dB); the first answer's Gaussian kernel regression 0.4-2.3 dB | | numpy |
| fixed point's own loss | 0.001 dB | | numpy |
| complex MACs a cycle | P = 8: a subcarrier every 33 cycles | xczu48dr, 250 MHz | pysim |
| latency, the DMRS's last pilot to the estimate's last word | 108,122 cycles (0.43 ms; target one slot, 124,996) | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| resources, the estimator at P = 8 | 24 DSP, 50 BRAM_18K, 3,383 FF, 7,668 LUT | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 |
| RTL against pysim | word for word on three scenarios; calibrated pysim 3 cycles early a slot | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| the equalizer's buffer, the price of a slot of latency | 5.9 Mbit (about 20 UltraRAM) | xczu48dr | estimated |

Every number with its source is on [Results](results.md).

## The design

![SNDR loss against SNR for linear interpolation, Gaussian kernel regression, the profile-aware Wiener filter and the genie bound](sndr_loss.png)

Two free-running kernels. `rx` takes each symbol from the FFTs as it arrives, computes least squares on
the DMRS symbol's pilots and sends them to `fir`, passing the 13 data symbols on to the equalizer. `fir`
applies the slot's table -- 130 rows of 65 complex taps, computed by the host from the user's delay
profile -- at 8 complex multiply-accumulates a cycle, and answers each slot with a `Resp`, the estimate
and a `Status`. The [diagram](diagram.html) is drawn from `ChestEst`; the [sketch](sketch.html) is the
architecture as first proposed.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | the estimator's math, the brief's parameters, the metric and its target, what the host computes |
| [Workload](workload.md) | the ray-traced channels, the seeded scenarios, the error case |
| [Golden](golden.md) | floating point, the SNDR loss curves that changed the algorithm, the fixed-point formats |
| [Architecture](architecture.md) | the sketch, the rate check, the built design against the sketch |
| [Interfaces](interfaces.md) | the messages on each port, command-response, `BAD_TABLE` |
| [pysim](pysim.md) | each stage in its harness, the timed phases, a run's timeline, the sweep over P |
| [RTL](rtl.md) | the HLS bodies, synthesis, RTL word for word against pysim, two faults only RTL found |
| [Calibration](calibration.md) | each stage calibrated alone, pysim against RTL to 3 cycles |
| [Results](results.md) | every number with its part, clock and tool version; what is open |

## Run it

```bash
python -m pytest tests/examples/test_chest_kr_workload.py tests/examples/test_chest_kr_golden.py tests/examples/test_chest_kr_pysim.py -m "not sionna"
python -m examples.chest_kr.curves       # the SNDR curves (a few minutes)
python -m examples.chest_kr.timeline     # the P sweep and the timelines
python -m examples.chest_kr.rt_channels  # retrace the channels (needs pip install -e ".[sionna]")
```

With Vitis HLS and Vivado 2025.1:

```bash
python -m examples.chest_kr.chest_build --through compare             # csynth, RTL, word for word against pysim
python -m examples.chest_kr.chest_build --through fir_calib_phases    # a stage calibrated alone (rx_calib_phases too)
python -m examples.chest_kr.chest_build --through trace_activity      # the traced run the RTL timeline reads
python -m pytest tests/examples/test_chest_kr_xsi.py -m xsi
```

## How it was built

As a conversation with an agent, a step a page; [Get started](../../gettingstarted/) has each prompt and
what came back. The prompts, as typed:

| step | the prompt | what came back |
|---|---|---|
| [the first answer](../../gettingstarted/initdesign.md) | *"Using Waveflow, how would I build an OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel regression?"* | the architecture, what the host precomputes, the open questions |
| [a diagram](../../gettingstarted/diagram.md) | *"Can you draw it?"* | the [sketch](sketch.html) and a rate check |
| [the brief](../../gettingstarted/brief.md) | *"Looks good. I don't have firm numbers; go with your defaults. What's next?"* | [`brief.md`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md) |
| [the workload](../../gettingstarted/workload.md) | *"Can we generate a few environments in Sionna? Sionna is the way the whole community is moving."* | two ray-traced scenes, seeded scenarios |
| [the golden](../../gettingstarted/golden.md) | the SNDR as the metric, then *"Profile-aware Wiener"* | the algorithm changed; fixed point bit-exact |
| [the timed model](../../gettingstarted/pysim.md) | *"One slot latency"*, *"Keep P 8 one slot"* | the sweep over P, the timeline, the price in memory |
| [the RTL](../../gettingstarted/rtl.md) and [calibration](../../gettingstarted/calibrate.md) | *"git pull, then follow plans/chest_kr_rtl.md: take examples/chest_kr to RTL."* | the HLS bodies, csynth, RTL equal to pysim, the calibration |

The decisions and their dates are in the brief.
