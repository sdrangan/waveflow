---
title: Playing a stored waveform
parent: Reference examples
nav_order: 17
has_children: true
audience: python
example_dir: examples/rf_shot_tx
summary: "RfShotTx, the transmit half of the RF shot buffers, in a harness: a stored waveform played out of a BRAM at the converter's rate. A driver pushes in-band frames (a ShotTxHdr, then samples, TLAST at the end); the design loads them behind a lock, a real Rfdc plays them at 256 MSa/s, and filler fills the grid when there is nothing to play. One design, two command bundles: a finite SHOT_LOAD plays three passes and goes quiet, an infinite SHOT_LOOP is preempted mid-play and switches waveform. Every verdict is exercised, the DAC is never starved, every loop reaches II = 1, and pysim's playout agrees with the RTL's sample for sample after each backend's own leading transient."
---

# Playing a stored waveform

## Learning objectives

1. **Drive `RfShotTx` with in-band frames**: a `ShotTxHdr`, the samples, TLAST, one `ShotTxResp` verdict
   per header, filler written whenever there is nothing to play ([What it computes](#what-it-computes);
   `test_a_finite_shot_plays_n_passes_and_then_goes_quiet`,
   `test_an_infinite_shot_switches_waveform_mid_play_with_filler_between`).
2. **Exercise every verdict with one design and two command bundles**, and say why one stream cannot
   do it ([Driving it](#driving-it); `test_all_four_verdicts_and_the_fence_appear_across_the_two_streams`,
   `test_shot_busy_answers_a_finite_shot_and_only_a_finite_shot`).
3. **Compare a loosely-timed playout with the RTL's**: align each on its own playout log and name the
   leading transient where the model differs ([Driving it](#driving-it);
   `test_the_two_backends_agree_after_their_own_transients`,
   `test_the_lt_lead_sits_under_the_bound_the_declared_depths_derive`).
4. **Gate a BRAM design on its own pins**: the writer touches exactly `0..depth-1`, the player sweeps
   the whole buffer and wraps, the DAC is never starved ([Taking it to RTL](rtl.md);
   `test_the_write_addresses_reach_the_last_element_and_no_further`,
   `test_the_player_sweeps_the_whole_buffer_and_wraps`, `test_the_dac_is_never_starved_on_either_path`).

## What it computes

[`RfShotTx`](../../guide/rf/rfshotbuf/tx.md) (`waveflow/hw/rf_shot_tx.py`) holds one waveform in a BRAM
and plays it at the converter's own rate, answering every command with exactly one verdict. The
protocol, the two play modes, the verdicts and the lock underneath are
[the guide's](../../guide/rf/rfshotbuf/); this page is about driving it.

```mermaid
flowchart LR
  drv(["StreamDriver"]) -- "ShotTxHdr | samples ... TLAST" --> tx["RfShotTx"]
  tx -- "ShotTxResp, one a header" --> sink(["StreamSink"])
  tx -- "samp_out" --> rfdc["Rfdc (DAC)"]
  rfdc -- "RFSampIF" --> rf(["RfDataSink"])
```

| parameter | value here | what it is |
|---|---|---|
| `depth` | 64 words | the memory, and therefore one shot: 256 samples at 4 samples a word |
| `blk_words` | 16 | words a chunk: the lock's poll period |
| `samp_rate` | 256 MSa/s | the converter's grid |

The shot *is* the buffer: the loader writes `mem[i]`, the player reads `mem[i]`, and the wrap at
`depth` is a mask. The [block diagram](diagram.html) is drawn from the example's system.

## Driving it

![The two playouts](./images/playout.svg)

The shaded runs are **filler**: a converter comes due on a fixed grid, and a design that stopped writing
would starve it.

- **Above, the finite path.** A `SHOT_LOAD` for three passes. The waveform repeats exactly three times
  and the design **goes quiet**. Everything arriving behind it is answered `SHOT_BUSY`.
- **Below, the infinite path.** A `SHOT_LOOP` plays; a second load arrives mid-play and **preempts** it.
  The gap between the waveforms is the handover, filler while the memory changes hands, because the
  design holds [one region](../../guide/rf/rfshotbuf/tx_internal.md#finding-tx-holds-one-region-rx-holds-two).
  The long tail is a `SHOT_SHORT` load that is stored and never played.

**Two command bundles, one design.** `vectors/cmd` and `vectors/cmd_loop` drive the same RTL through two
XSI mains that differ only in bundle names. They cannot be one stream: a file-driven driver never reads a
verdict, so a stream that opens with a finite shot has every later frame answered `SHOT_BUSY`, and one
that opens with an infinite shot can never show a refusal.

| | `vectors/cmd` | `vectors/cmd_loop` |
|---|---|---|
| opens with | `SHOT_LOAD`, `nrepeat = 3` | `SHOT_LOOP` |
| verdicts produced | `LOADED`, `BUSY`, `BAD_OPCODE`, `BAD_OPCODE`, `END`→`LOADED` | `LOADED`, `BAD_OPCODE`, `BAD_OPCODE`, `LOADED`, `SHORT`, `END`→`LOADED` |
| what it proves | a finite shot is not truncated | a load mid-play preempts, and a short shot never plays |

**pysim against RTL.** The figure is drawn from the pysim run. Its leading shaded run is longer than at
RTL, and that is the model: the pysim player is paced by back-pressure alone, so while it has nothing to
play it writes filler, and a shot loaded later queues behind the filler already in flight -- 448 samples,
the sum of the declared depths along the path
([loosely-timed against matched timing](../../guide/rf/rfshotbuf/tx_options.md#loosely-timed-vs-matched-timing)).
After that first transition every played sample is the RTL's.

The system is `rf_shot_tx_system(dut_cls, scenario)` in `examples/rf_shot_tx/rf_shot_tx.py`, an
`HwSystem(sim, dut)` built from `wire_rf_shot_tx(sim, ...)`; the DUT is the wrapper `rf_shot_tx_top`, the
kernel and its `bram_t2p` memory ([Running it](run.md)).

## Measured

The `-m xsi` gates (`tests/examples/test_rf_shot_tx_xsi.py`), `depth = 64`, `blk_words = 16`, a
256 MSa/s DAC; Vitis HLS and xsim 2025.1. Each number is an exact gate.

| measurement | `cmd` | `cmd_loop` | asserted by |
|---|---|---|---|
| last verdict at cycle | 273 | 502 | `test_the_scenario_was_consumed_and_the_last_verdict_landed_on_the_recorded_cycle` |
| DAC words taken | 359 | 359 | `test_the_dac_is_never_starved_on_either_path` |
| blocks the converter's grid zero-filled | 0 | 0 | *same* |
| underruns | 1, at cycle 4 | 1, at cycle 4 | *same* |
| write addresses touched | `0..63` | `0..63` | `test_the_write_addresses_reach_the_last_element_and_no_further` |
| both memory ports live on the region | 18 cycles | 55 cycles | `test_the_handover_leaves_a_speculative_read_that_the_design_discards` |
| read-during-write collisions | 0 | 0 | *same* |
| II of the five pipelined loops | 1 | 1 | `test_every_pipelined_loop_reaches_ii_1` (achieved, from csynth) |

Resources are not measured on these pages, and the block has no records in the platform ledger.

<!-- records:begin -->
**Records:** none in the ledger yet: the numbers above are on these pages only, and an estimate starts from them.
<!-- records:end -->

## Estimating a configuration not measured

The verdict latency is the header, a grant that costs one poll period of the DAC-paced player
(`blk_words` words), and the payload at a word a cycle: `cmd`'s 273 is one accepted load of 64 words plus
three refusals, two of which drain a full payload; `cmd_loop` accepts three of its six frames and pays the
grant wait each time. Playout runs at the converter's rate whatever the configuration; a handover costs
filler of about one poll period. The memory is `depth` words of the sample bus.

## Using it

`from waveflow.hw.rf_shot_tx import RfShotTx`, then copy `wire_rf_shot_tx` for the harness: the driver,
the response sink, the `Rfdc` and its data sink. The receive half is
[capturing without losing anything](../rf_shot_rx/index.md); the two together are
[measuring a delay with an address](../rf_shot_loopback/index.md).

## The pages

| page | answers |
|---|---|
| [Running it](run.md) | the build rungs, the system flow, the pysim rung as the golden for both streams |
| [Taking it to RTL](rtl.md) | the XSI gates, what each would catch, the grant wait that must stay a loop |

## Run it

```bash
cd examples/rf_shot_tx
python rf_shot_tx_build.py --through pysim       # no toolchain needed
python rf_shot_tx_build.py                       # through csynth
cd ../..
python -m examples.rf_shot_tx.rf_shot_tx_system_build [--abs] [--loop]
pytest -m xsi tests/examples/test_rf_shot_tx_xsi.py tests/examples/test_rf_shot_tx_abs_xsi.py
```
