---
title: Measuring a delay with an address
parent: Reference examples
nav_order: 19
has_children: true
audience: python
example_dir: examples/rf_shot_loopback
summary: "The RfShotTx / RfShotRx pair closed through one converter with absolute indexing on, a bulk delay (RfSampDelay) on a node between them: the channel delay is a difference of memory addresses, read off a window header and one sample value, with no timestamps and no correlator. A sample sent from mem[j] arrives at mem[(j + D) mod depth]. Every one of 4576 captured samples reads 160 = the 96-sample path plus the 64-sample declared loop latency. Covers why the reading aliases at one buffer, why an address cannot tell a path delay from an epoch offset, and why two loads must be spaced more than a pass apart. pysim only: each buffer is RTL-gated in its own example."
---

# Measuring a delay with an address

## Learning objectives

1. **Read a channel delay as a difference of memory addresses**: both shot buffers built with
   `absolute_index = 1` on one converter, and the declared loop latency subtracted
   ([Driving it](#driving-it); `test_the_channel_delay_is_an_address_difference`,
   `test_the_loop_latency_is_declared_rather_than_fitted`).
2. **Choose the buffer against the delay measured**: the reading is known only modulo one buffer
   ([Estimating](#estimating-a-configuration-not-measured); `test_the_reading_aliases_at_one_buffer`,
   `test_the_geometry_is_chosen_against_the_delay_being_shown`).
3. **Tell a path delay from an epoch offset**, which an address cannot: tie both epochs to one converter
   (`test_an_epoch_offset_moves_the_reading_exactly_as_a_path_delay_does`,
   `test_the_epochs_are_tied_by_the_converter_and_not_by_the_testbench`).
4. **Space two loads more than a pass apart** under absolute indexing, or the first waveform never plays
   while both are answered `SHOT_LOADED` (`test_the_first_waveform_is_lost_when_the_loads_are_too_close`,
   `test_both_waveforms_reach_the_air_because_the_loads_are_spaced`).

## What it computes

[`RfShotTx`](../../guide/rf/rfshotbuf/tx.md) and [`RfShotRx`](../../guide/rf/rfshotbuf/rx.md), both built
with [`absolute_index = 1`](../../guide/rf/rfshotbuf/tx_options.md#absolute-indexing--absolute_index),
closed through one `Rfdc` carrying both directions, with a bulk delay between them:

```mermaid
flowchart LR
  tx["RfShotTx (absolute)"] --> rfdc_tx["Rfdc.tx_rf"]
  rfdc_tx -- "RFSampIF" --> dly["RfSampDelay (96 samples)"]
  dly -- "RFSampIF" --> rfdc_rx["Rfdc.rx_rf"]
  rfdc_rx --> rx["RfShotRx (absolute)"]
```

A sample sent from `mem[j]` arrives at `mem[(j + D) mod depth]`: **the channel delay is a difference of
memory addresses.** The figure has no time axis; both panels are one address axis, one buffer wide, and
the waveform sits at `a` on top and `a + 160` below.

![The transmitter's memory and the receiver's memory, on one address axis](./images/address_delay.svg)

| parameter | value | why |
|---|---|---|
| one buffer | 64 words = 256 samples | larger than the delay measured: the reading aliases at one buffer |
| the path, `RfSampDelay.delay_samp` | 96 samples | not a multiple of the 64-sample block nor of the 128-sample window, so a right reading cannot come from a block or window index; a multiple of `samp_per_word`, since an address is a word |
| the waveform | a ramp of 256 codes from 1000 | `code - base` is the address it was sent from; a non-zero start, because `FILLER` is zero |

The [block diagram](diagram.html) is drawn from the example's testbench, `RfShotLoopbackTB`.

## Driving it

1. **Send.** The transmitter is loaded with the ramp and told `SHOT_LOOP`. Built absolute, sample *j* is
   written at `mem[j]` and played there: the read pointer counts every word emitted since reset.
2. **Close the loop.** `Rfdc.tx_rf` → `RfSampDelay` → `Rfdc.rx_rf`. The delay is on a **node**, never on
   an edge: an edge only records a quantity, and a path delay must stay a different thing from an epoch
   offset. It is a bulk delay in whole samples, no interpolation.
3. **Capture and read.** The receiver writes what arrives at `mem[k mod depth]`. Each window carries its
   `base_addr`, and
   [`window_abs_index()`](../../guide/rf/rfshotbuf/rx.md#absolute_index--when-a-drop-is-a-hole-rather-than-a-shift)
   turns it into an absolute position. For every captured sample, the sent address is its code minus the
   base, the arrival address is `window_abs_index(...) × samp_per_word + offset`, and the delay is the
   difference modulo one buffer.

**One converter carries both directions.** `Rfdc` holds `n_rx` and `n_tx` in one module because the TX
and RX sample counters must hold a fixed relation; two converters would be two epochs, and a difference
of addresses on two unrelated counters would mean nothing. One node sets `t0` on every interface it
binds; `RFSampIF.set_t0` refuses a second, different owner.

**The two terms of the reading.** The raw difference is the path plus the loop's latency:

| term | samples | what it is |
|---|---|---|
| the path | 96 | `RfSampDelay.delay_samp`: what is measured |
| the loop | 64 | one converter block, **declared** by the graph (`RfShotLoopbackTB.loop_blk_latency`): a block is collected at its grid tick and sent across the following period |
| raw address difference | 160 | what the capture carries |

**An epoch offset reads as a path delay.** Starting the transmit tile one block late, path untouched,
moves the reading 160 → 224, as a longer path would. Multi-tile synchronization pins `t0_tx ≡ t0_rx` so
that what is left is the path; the example sets both epochs explicitly. The gate moves `t0_tx`: a later
receive tile only cancels latency the loop already has, then a block waits in a queue.

**Space the loads.** Under absolute indexing a playout is deferred to the next buffer boundary, and a
load arriving inside that window cancels the arm outright yet is still answered `SHOT_LOADED`; only the
capture shows it. The two loads here are separated by eight refused frames whose payloads must drain:
four is the threshold at this geometry.

## Measured

pysim only (`tests/examples/test_rf_shot_loopback.py`; no toolchain). The build's `pysim` rung files
what it measured in `results/rf_shot_loopback_pysim.json`.

| measurement | value | asserted by |
|---|---|---|
| the address difference, every captured sample | 160 on all 4576 samples | `test_the_channel_delay_is_an_address_difference` |
| the same with the path at zero | 64: the loop latency alone | `test_the_loop_latency_is_declared_rather_than_fitted` |
| a path of 96 + 256 = 352 samples | reads 96: aliased at one buffer | `test_the_reading_aliases_at_one_buffer` |
| the transmit tile one block late | 160 → 224 | `test_an_epoch_offset_moves_the_reading_exactly_as_a_path_delay_does` |
| loads separated by zero or two refused frames | the first waveform never reaches the air | `test_the_first_waveform_is_lost_when_the_loads_are_too_close` |
| words lost anywhere on the loop | 0 | `test_the_run_loses_nothing_anywhere_on_the_loop` |

There is no RTL rung: both buffers are synthesized and RTL-gated at `absolute_index = 1` in their own
examples, and closing the loop at RTL would need a second locked memory in one kernel and a C++ twin of
the path's delay. A fractional delay is not modelled.

<!-- records:begin -->
**Records:** none in the ledger yet: the numbers above are on these pages only, and an estimate starts from them.
<!-- records:end -->

## Estimating a configuration not measured

The reading is `(path + loop latency) mod (depth × samp_per_word)`, where the loop latency is what the
graph declares (one converter block here, plus whatever the nodes on the path declare). Choose `depth` so
that one buffer is longer than the largest path delay plus the loop latency; the delay resolves to a
word, `samp_per_word` samples. Space consecutive loads by more than one pass of the buffer.

## Using it

Copy `examples/rf_shot_loopback/rf_shot_loopback.py`'s testbench (`RfShotLoopbackTB`): import
`RfShotTx` from `waveflow.hw.rf_shot_tx`, `RfShotRx` from `waveflow.hw.rf_shot_rx`, `RfSampDelay` from `waveflow.simulation.rf_tb`, one `Rfdc`
with `n_rx = n_tx = 1`, both buffers with `absolute_index = 1`. A loopback cannot isolate a TX defect from
an RX one, so keep [`rf_shot_tx`](../rf_shot_tx/index.md) and [`rf_shot_rx`](../rf_shot_rx/index.md) as
the per-design contracts (`test_the_two_standalone_examples_are_untouched`).

## The pages

| page | answers |
|---|---|
| [Running it](run.md) | the build rungs, what `pysim` files and why, why there is no codegen rung, the gates |

## Run it

```bash
cd examples/rf_shot_loopback
python rf_shot_loopback_build.py --through pysim      # the measurement
python rf_shot_loopback_build.py                      # through the figure
```
