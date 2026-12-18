---
title: The sounder's architecture
parent: A channel sounder in a ray-traced street
nav_order: 4
---

# Architecture

The **[block diagram](diagram.html)** is drawn from `RtSounderTB` itself: double-click a block to look
inside. The example has no kernel of its own: it is two testbenches around the converter model, one per
mode, and the DUT of the second is the [RF loopback](../rf_loopback/index.md)'s pass-through, imported.

## Channel mode: `RtSounderTB`

```mermaid
flowchart LR
  drv(["StreamDriver"]) -- "tx_streams[0]" --> rfdc_tx["Rfdc (DAC)"]
  rfdc_tx -- "tx_rf: RFSampIF" --> ch["RtChannel"]
  ch -- "rx_rf: RFSampIF" --> rfdc_rx["Rfdc (ADC)"]
  rfdc_rx -- "rx_streams[0]" --> snk(["StreamSink"])
```

Wired like [`rf_shot_loopback`](../rf_shot_loopback/index.md), with `RtChannel` in place of the bulk
delay. One `Rfdc` owns both directions and both epochs, so an ADC sample's index minus its DAC sample's
index is the loop's declared latency plus the path's own delay.

## Source mode: `RtSourceTB`

```mermaid
flowchart LR
  src(["RtSignalSource"]) -- "rx_rf: RFSampIF" --> rfdc_rx["Rfdc (ADC)"]
  rfdc_rx -- "rx_streams[0]" --> dut["RfSampPassThrough (the RF loopback's DUT)"]
  dut -- "tx_streams[0]" --> rfdc_tx["Rfdc (DAC)"]
  rfdc_tx -- "tx_rf: RFSampIF" --> sink(["RfDataSink"])
```

`examples/rf_loopback`'s testbench with `RtSignalSource` in place of its data source. The DUT's RTL is
word-agnostic, so the replay at RTL needs no RTL of this example's own ([RTL](rtl.md)).

## The edges

- **`RFSampIF`** between the converter and the air: complex-baseband samples a block at a time, on the
  converter's grid ([sampling](../../guide/rf/rfdc/sampling.md)).
- **The I/Q word** on the converter's streams: the RF loopback's I/Q gate's word (`XSI_IQ_WORD`), so
  both modes, and the RTL replay, read and write samples through the same `pack` / `unpack`.

## The latency budget

The deconvolution reads what the ADC captured against what the DAC sent a declared number of samples
earlier ([theory](theory.md#why-the-latency-must-be-declared)). Two terms, each counted once
(`RtSounderTB.loop_latency_samp`):

- the **converter hop**, one block of 256 samples: a block exists at its grid tick and crosses the next
  period (`loop_blk_latency`);
- **D**, the channel's interpolator delay, `filt_len` / 2 = 128 samples (`RtChannel.latency_samp`).

So one period of the capture is deconvolved by the same period of what the DAC sent, read 384 samples
earlier.
