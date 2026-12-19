---
title: A channel sounder in a ray-traced street
parent: Examples
nav_order: 5
has_children: true
example_dir: examples/rt_sounder
summary: "The worked example for the RF environment and the shot buffers: a street canyon traced with NVIDIA Sionna RT into a committed channel file, sounded through the converter Waveflow models. The host loads a Zadoff-Chu sequence into RfShotTx, which plays it out of the DAC period after period; RtChannel carries it through the street; RfShotRx captures the ADC into windows whose headers are timestamps; a circular deconvolution of one settled period recovers every ray-traced tap within 30 dB of the strongest, at its own lag, within 0.5 dB, and only the declared loop latency passes. The committed channel file needs only numpy; Sionna is needed only to trace the scene again."
---

# A channel sounder in a ray-traced street

A design that sits beside the RF converters is only as well tested as the signal it is tested on. This
example puts a real street between the transmitter and the receiver: a scene traced with
[NVIDIA Sionna RT](https://nvlabs.github.io/sionna/rt/), every path with its own delay and gain, applied
to the samples between a DAC edge and an ADC edge of the converter model. Then it sounds the channel,
the classic experiment: a known sequence goes out, what comes back is deconvolved, and the channel's
taps must be the ones Sionna traced.

The sounder is built the way a sounder on an RFSoC is: the sequence is loaded once into a
**transmit shot buffer** and played from memory, and the ADC is captured into a **receive shot buffer**
that hands the host whole windows. Neither end streams samples through the host at the converter's
rate.

**Why it is worth reading.** For a **user** it is how to test a receiver against multipath that comes
from geometry rather than from a statistical model, before any hardware exists. For an **agent** it is
the reference for the [RF environment](../../guide/rf/rfenv/index.md) and for the
[shot buffers](../../guide/rf/rfshotbuf/index.md) used together: where `RtChannel` attaches, how
`RfShotTx` and `RfShotRx` turn a memory index into a timestamp, how a committed channel file keeps every
test free of Sionna, and how a loop's latency is declared rather than guessed.

The sounder's timing **does not depend on the data**: the converters run on a fixed grid, and the loop's
latency is declared, a converter block plus the interpolator's delay.

## What you will learn

- **Put a ray-traced channel between the converters** from a committed channel file, with no Sionna
  installed ([workload](workload.md), [architecture](architecture.md);
  `test_the_committed_channel_belongs_to_the_scene`, `test_the_loop_ran_clean`).
- **Play a waveform from memory and capture into memory** with the shot buffers, and place every
  captured sample by its window's header alone ([interfaces](interfaces.md), [pysim](pysim.md);
  `test_the_load_is_answered_and_played`, `test_a_whole_settled_period_reaches_the_host`).
- **Check a channel model against its source by sounding it**: every tap within 30 dB of the strongest
  recovered at its lag within 0.5 dB, and no latency but the declared one passing
  ([pysim](pysim.md); `test_the_sounder_recovers_the_ray_traced_taps`,
  `test_only_the_declared_latency_passes_ac7`).
- **Choose the interpolator from the tap error it leaves** in the window that matters
  ([golden](golden.md#the-interpolator)).

## Results

| metric | value | where |
|---|---|---|
| taps recovered | every tap within 30 dB of the strongest, at its own lag, within 0.5 dB | pysim |
| the loop's latency | 384 samples: one block of 256 samples and the interpolator's `filt_len` / 2 = 128 samples; no other latency passes | pysim |
| the interpolator's own error, taps above the window | 0.125 dB with `filt_len` 256; 1.49 dB with the default 64 | numpy |
| the buffers | 512 words of memory at each end, 1024 complex samples; nothing dropped | pysim |

Every number with its source is on [Results](results.md). The sounder runs in pysim; each shot buffer
is gated at RTL in its own example ([RTL](rtl.md)).

## The design

```mermaid
flowchart LR
  host(["host: load"]) -- "ShotTxHdr + ZC" --> tx["RfShotTx"]
  tx -- "resp" --> resp(["host: response"])
  tx --> dac["Rfdc: DAC"]
  dac -- "RFSampIF" --> ch["RtChannel (ray traced)"]
  ch -- "RFSampIF" --> adc["Rfdc: ADC"]
  adc --> rx["RfShotRx"]
  rx -- "windows" --> win(["host: windows"])
```

The host sends one command, a load that loops; the transmitter answers it and plays the sequence round
and round; the receiver announces each completed region as a window; the host deconvolves the last
settled period. The [block diagram](diagram.html) is drawn from `RtSounderTB`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | sounding a channel by circular deconvolution, and why a declared latency makes it a check |
| [Workload](workload.md) | the street and its paths, the committed channel file, the sequence |
| [Golden](golden.md) | Sionna's exact taps, the window that is compared, the interpolator's length |
| [Architecture](architecture.md) | the testbench, the two buffers and the converter, the latency budget |
| [Interfaces](interfaces.md) | the load, its response, the capture windows, and how a window becomes sample indices |
| [pysim](pysim.md) | the run, the tap table, the latency check |
| [RTL](rtl.md) | what is gated at RTL, and the system run still to come |
| [Results](results.md) | every number with its source; what is open |

## Run it

```bash
python -m examples.rt_sounder.rt_sounder                       # the tap table
python -m pytest tests/examples/test_rt_sounder.py
python -m examples.rt_sounder.rt_sounder_build                 # trace the scene, if the file is stale (needs .[sionna])
```

## Where next

- [The RF environment](../../guide/rf/rfenv/index.md): the channel core, the nodes, live tracing.
- [The shot buffers](../../guide/rf/rfshotbuf/index.md): load-then-play and capture-then-read.
- [Measuring a delay with an address](../rf_shot_loopback/index.md): the same two buffers around a bulk delay.
- [A channel estimator for 5G NR uplink](../chest_kr/index.md): ray-traced channels as a design's workload.
