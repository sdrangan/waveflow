---
title: The sounder's architecture
parent: A channel sounder in a ray-traced street
nav_order: 4
---

# Architecture

The **[block diagram](diagram.html)** is drawn from `RtSounderTB` itself: double-click a block to look
inside. The example has no kernel of its own: the design is the two library shot buffers, and the rest
is the converter model, the air and the host.

## `RtSounderTB`

```mermaid
flowchart LR
  drv(["StreamDriver (host)"]) -- "cmd" --> tx["RfShotTx"]
  tx -- "resp" --> rsnk(["StreamSink (host)"])
  tx -- "dac" --> dac["Rfdc (DAC)"]
  dac -- "tx_rf: RFSampIF" --> ch["RtChannel"]
  ch -- "rx_rf: RFSampIF" --> adc["Rfdc (ADC)"]
  adc -- "adc" --> rx["RfShotRx"]
  rx -- "win" --> wsnk(["StreamSink (host)"])
```

| block | what it is | role |
|---|---|---|
| `RfShotTx` | the transmit shot buffer: load a waveform, then play it out of the DAC | design |
| `RfShotRx` | the receive shot buffer: capture the ADC into regions, announce each as a window | design |
| `Rfdc` | the converter model, both directions | the part |
| `RtChannel` | the street, on the node between the DAC edge and the ADC edge | the air |
| `StreamDriver`, two `StreamSink`s | the host: one load out, the response and the windows back | testbench |

Wired like [`rf_shot_loopback`](../rf_shot_loopback/index.md), with `RtChannel` in place of its bulk
delay. One `Rfdc` owns both directions and both epochs, so an ADC sample's index minus its DAC sample's
index is the loop's declared latency plus the path's own delay.

Both buffers are built with `for_word` from the converter's word, at the same depth, with absolute
indexing. The window sink's queue holds several windows: a host that stalled mid-window would make the
receiver drop a window, and that would measure the testbench, not the design.

## The edges

- **`RFSampIF`** between the converter and the air: complex-baseband samples a block at a time, on the
  converter's grid ([sampling](../../guide/rf/rfdc/sampling.md)).
- **The I/Q word** on the converter's streams: `Rfsoc4x2SampWord` in I/Q mode, two complex samples a
  word. The buffers store words; the host packs and unpacks samples only through the word's `pack` /
  `unpack` and the re-layout's `to_dense` / `to_slots`.

## The latency budget

The deconvolution reads what the ADC captured against what the DAC sent a declared number of samples
earlier ([theory](theory.md#why-the-latency-must-be-declared)). Two terms, each counted once
(`RtSounderTB.loop_latency_samp`):

- the **converter hop**, one block of 256 samples: a block exists at its grid tick and crosses the next
  period (`loop_blk_latency`);
- **D**, the channel's interpolator delay, `filt_len` / 2 = 128 samples (`RtChannel.latency_samp`).

So one period of the capture is deconvolved by the same period of what the DAC sent, read 384 samples
earlier. The buffers add nothing to it: under absolute indexing a memory index is a timestamp, so where
a sample waited in memory does not move it.
