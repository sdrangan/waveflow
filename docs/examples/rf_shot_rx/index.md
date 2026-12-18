---
title: Capturing without losing anything
parent: Reference examples
nav_order: 18
has_children: true
audience: python
example_dir: examples/rf_shot_rx
summary: "RfShotRx, the receive half of the RF shot buffers, in a harness: a real ADC plays a ramp into a BRAM split into two regions, the capture fills one while the reader drains the other, and every completed region goes out as a frame whose header says what was lost (n_dropped, CAP_OK / CAP_LOST). There is no command stream. The scenario is the gate: a ramp makes a dropped block a step in the numbers. At RTL, 640 ADC words over 40 blocks, none dropped; both memory ports live together for 140 cycles and never in the same region."
---

# Capturing without losing anything

## Learning objectives

1. **Capture a converter that cannot be told to wait** with `RfShotRx`: two regions, one filling while a
   reader drains the other, no command stream, every window a frame with a header
   ([What it computes](#what-it-computes); `test_the_converter_never_had_a_word_refused`,
   `test_the_windows_alternate_between_the_two_halves`).
2. **Make the scenario the gate**: play a ramp, so a dropped block is a visible step, and assert the
   header's counters agree with it ([Driving it](#driving-it); `test_the_rtl_captures_the_ramp_with_no_gap`,
   `test_every_window_carries_CAP_OK_and_zero_lost`).
3. **Measure a two-region claim on the memory's own pins**: both ports live together, never in the same
   region ([Taking it to RTL](rtl.md); `test_both_ports_are_live_together_and_never_in_the_same_region`,
   `test_the_memorys_own_predicate_also_finds_nothing`).

## What it computes

[`RfShotRx`](../../guide/rf/rfshotbuf/rx.md) (`waveflow/hw/rf_shot_rx.py`) captures an ADC's samples into a
BRAM split into two regions and hands out each completed region as one frame: a header (`n_dropped`, the
status), then the samples. What the two regions, the `rdy` announcement, `n_dropped` and `CAP_LOST` each
answer is [the guide's](../../guide/rf/rfshotbuf/rx.md).

```mermaid
flowchart LR
  src(["RfDataSource (a ramp)"]) -- "RFSampIF" --> rfdc["Rfdc (ADC only)"]
  rfdc -- "rx_streams[0]" --> rx["RfShotRx"]
  rx -- "w_out: one frame a window" --> sink(["StreamSink"])
```

| parameter | value here | what it is |
|---|---|---|
| `depth` | 256 words | the memory, split into `N_REGION = 2`; a power of two, since the wrap is a mask |
| region | 128 words | one window, `depth / 2` |
| `blk_words` | 16 | words a converter block: the chunk, the poll period and the output burst, one quantum |
| `samp_rate` | 256 MSa/s | the ADC's grid |
| run | 40 blocks | enough to fill several regions and hand out several windows |

The [block diagram](diagram.html) is drawn from the example's system.

## Driving it

- **The converter is in the graph** (`Rfdc`, `n_rx=1, n_tx=0`): the claim is that a window read-out never
  makes the ADC wait, so the ADC cannot be modelled away.
- **No command stream.** The design announces when a region is ready and answers every window with a
  header a host can act on. A reader that must choose which window it wants needs a command layer
  ([choosing a sample buffer](../../guide/rf/choosing.md)).
- **The scenario is the gate.** The source plays a ramp of converter codes, so the windows the host
  receives must concatenate into a contiguous ramp; a dropped block is a step whether or not anything
  counted it. The header's `n_dropped` and status are asserted too: the two agreeing says the design knows
  what it lost.

The system is `rf_shot_rx_system(dut_cls)` in `examples/rf_shot_rx/rf_shot_rx.py`, an
`HwSystem(sim, dut)` built from `wire_rf_shot_rx(sim, ...)`; the DUT is the wrapper `rf_shot_rx_top`, the
kernel and its `bram_t2p` memory ([Running it](run.md)).

## Measured

The `-m xsi` gates (`tests/examples/test_rf_shot_rx_xsi.py`), the geometry above; Vitis HLS and xsim
2025.1. Each number is an exact gate.

| measurement | value | asserted by |
|---|---|---|
| ADC words captured | 640 | `test_the_converter_never_had_a_word_refused` |
| words dropped | 0 | *same*, and `test_every_window_carries_CAP_OK_and_zero_lost` |
| converter blocks | 40 | `test_the_converter_never_had_a_word_refused` |
| window words delivered | 516 | `test_the_host_got_the_recorded_words_on_the_recorded_cycle` |
| last window at cycle | 2205 | *same* |
| both memory ports live | 140 cycles | `test_both_ports_are_live_together_and_never_in_the_same_region` |
| writer and reader in the same region | 0 cycles | *same* |
| II of the pipelined loops | 1 | `test_every_pipelined_loop_reaches_ii_1` (achieved, from csynth) |

Two regions are why the ports never meet: the writer and the reader are busy together for 140 cycles, a
true-dual-port memory doing its job, and by construction never inside one region. The transmit half holds
[one region](../../guide/rf/rfshotbuf/tx_internal.md#finding-tx-holds-one-region-rx-holds-two) and does
see collisions on a handover. Resources are not measured on these pages, and the block has no records in
the platform ledger.

<!-- records:begin -->
**Records:** none in the ledger yet: the numbers above are on these pages only, and an estimate starts from them.
<!-- records:end -->

## Estimating a configuration not measured

Nothing is lost while the reader drains a region faster than the converter fills the other: a region is
`depth / 2` words, filled at the ADC's word rate, and drained as `blk_words` bursts. A window's words are
the region plus its header. The memory is `depth` words of the sample bus.

## Using it

`from waveflow.hw.rf_shot_rx import RfShotRx`, then copy `wire_rf_shot_rx` for the harness: the ramp
source, the `Rfdc` with an ADC tile only, the window sink. The transmit half is
[playing a stored waveform](../rf_shot_tx/index.md); the two together are
[measuring a delay with an address](../rf_shot_loopback/index.md).

## The pages

| page | answers |
|---|---|
| [Running it](run.md) | the build rungs, the system flow, the reset trap, why there is one scenario |
| [Taking it to RTL](rtl.md) | every number and its gate, the two-region claim on the memory's pins, why the windows alternate |

## Run it

```bash
cd examples/rf_shot_rx
python rf_shot_rx_build.py --through pysim      # no toolchain needed
python rf_shot_rx_build.py                      # through csynth
cd ../..
python -m examples.rf_shot_rx.rf_shot_rx_system_build [--abs]
pytest -m xsi tests/examples/test_rf_shot_rx_xsi.py tests/examples/test_rf_shot_rx_abs_xsi.py
```
