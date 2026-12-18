---
title: A channel sounder in a ray-traced street
parent: Examples
nav_order: 5
has_children: true
example_dir: examples/rt_sounder
summary: "The worked example for the RF environment: a street canyon traced with NVIDIA Sionna RT into a committed channel file, then sounded through the converter Waveflow already models. In channel mode a Zadoff-Chu sequence goes out of an Rfdc DAC, through RtChannel, back into the ADC, and a circular deconvolution recovers every ray-traced tap within 30 dB of the strongest, at its own lag, within 0.5 dB; only the declared loop latency passes. In source mode RtSignalSource feeds the RF loopback's pass-through, and its rendered bundle is replayed through that design's RTL word for word. The committed channel file needs only numpy; Sionna is needed only to trace the scene again."
---

# A channel sounder in a ray-traced street

A design that sits beside the RF converters is only as well tested as the signal it is tested on. This
example puts a real street between the transmitter and the receiver: a scene traced with
[NVIDIA Sionna RT](https://nvlabs.github.io/sionna/rt/), every path with its own delay and gain, applied
to the samples between a DAC edge and an ADC edge of the converter model. Then it sounds the channel,
the classic experiment: a known sequence goes out, what comes back is deconvolved, and the channel's
taps must be the ones Sionna traced.

**Why it is worth reading.** For a **user** it is how to test a receiver against multipath that comes
from geometry rather than from a statistical model, before any hardware exists, and how to replay the
same street through a design's RTL. For an **agent** it is the reference for the
[RF environment](../../guide/rf/rfenv/index.md): where `RtChannel` and `RtSignalSource` attach, how a
committed channel file keeps every test free of Sionna, how a loop's latency is declared rather than
guessed, and how a channel model is checked against its source.

The sounder's timing **does not depend on the data**: the converters run on a fixed grid, and the loop's
latency is declared, a converter block plus the interpolator's delay.

## What you will learn

- **Put a ray-traced channel between the converters** from a committed channel file, with no Sionna
  installed ([workload](workload.md), [architecture](architecture.md);
  `test_the_committed_channel_belongs_to_the_scene`, `test_channel_mode_the_loop_ran_clean`).
- **Check a channel model against its source by sounding it**: every tap within 30 dB of the strongest
  recovered at its lag within 0.5 dB, and no latency but the declared one passing
  ([pysim](pysim.md); `test_channel_mode_recovers_the_ray_traced_taps`,
  `test_channel_mode_only_the_declared_latency_passes_ac7`).
- **Choose the interpolator from the tap error it leaves** in the window that matters
  ([golden](golden.md#the-interpolator)).
- **Replay what a receiver hears through an existing design's RTL**, word for word, the source rendered
  to a bundle on the Python side and played by its XSI twin ([RTL](rtl.md);
  `test_source_mode_the_bundle_reads_back_as_the_sources_blocks`,
  `test_source_mode_replays_through_the_rtl_word_for_word`).

## Results

| metric | value | where |
|---|---|---|
| taps recovered, channel mode | every tap within 30 dB of the strongest, at its own lag, within 0.5 dB | pysim |
| the loop's latency | 384 samples: one block of 256 samples and the interpolator's `filt_len` / 2 = 128 samples; no other latency passes | pysim |
| the interpolator's own error, taps above the window | 0.125 dB with `filt_len` 256; 1.49 dB with the default 64 | numpy |
| source mode at RTL | every word that reaches the sink is the quantized source's, in order; the pass-through drops 169 of the 1024 words, in 9 gaps | xsim, the RF loopback's RTL |

Every number with its source is on [Results](results.md).

## The design

```mermaid
flowchart LR
  drv(["StreamDriver"]) --> rfdc_tx["Rfdc: DAC"]
  rfdc_tx -- "RFSampIF" --> ch["RtChannel (ray traced)"]
  ch -- "RFSampIF" --> rfdc_rx["Rfdc: ADC"]
  rfdc_rx --> sink(["StreamSink"])
```

Channel mode: a Zadoff-Chu sequence from a stream driver, out of the DAC, through `RtChannel`, back in
through the ADC to a sink; the deconvolution runs on what the sink captured. Source mode replaces the
DAC and the channel with `RtSignalSource` and puts the RF loopback's pass-through between ADC and DAC.
The [block diagram](diagram.html) is drawn from `RtSounderTB`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | sounding a channel by circular deconvolution, and why a declared latency makes it a check |
| [Workload](workload.md) | the street and its paths, the committed channel file, the sequence and the source's signal |
| [Golden](golden.md) | Sionna's exact taps, the window that is compared, the interpolator's length |
| [Architecture](architecture.md) | the two testbenches, the edges and the I/Q word, the latency budget |
| [pysim](pysim.md) | channel mode run, the tap table, the latency check; source mode in pysim |
| [RTL](rtl.md) | source mode through the RF loopback's RTL, word for word |
| [Results](results.md) | every number with its source; what is open |

## Run it

```bash
python -m examples.rt_sounder.rt_sounder                       # channel mode: the tap table
python -m pytest tests/examples/test_rt_sounder.py
python -m examples.rt_sounder.rt_sounder_build                 # trace the scene, if the file is stale (needs .[sionna])
```

With Vitis HLS and Vivado:

```bash
python -m examples.rf_loopback.rf_dut_build --through csynth   # the RF loopback's RTL
python -m pytest -m xsi -rs tests/examples/test_rt_sounder_xsi.py
```

## Where next

- [The RF environment](../../guide/rf/rfenv/index.md): the channel core, the nodes, live tracing.
- [A channel estimator for 5G NR uplink](../chest_kr/index.md): ray-traced channels as a design's workload.
- [Measuring a delay with an address](../rf_shot_loopback/index.md): the same loop with a bulk delay.
