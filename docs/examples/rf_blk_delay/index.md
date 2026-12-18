---
title: An RF delay through sample buffers
parent: Reference examples
nav_order: 8.6
example_dir: examples/rf_blk_delay
summary: "The default RF pattern (pattern B): the user's logic reaches each converter through a sample buffer, Rfdc -> RfSampBufRx -> BlkDelay -> RfSampBufTx -> Rfdc. BlkDelay reads block k from the RX buffer by sample index (RxCmd) and writes it to the TX buffer at (k + delay_blocks) * 256 (TxCmd): the timestamp contract exercised, the delay measured end to end. Blocks of 256 samples keep every window word-aligned; the delay has a measured floor (4 blocks at 250 MSa/s); four loss counters (ADC dropped, too_old, too_late, DAC underrun) asserted zero. A two-level composite flattened to five tasks; RTL through the system flow, bit-exact through both converters (xczu48dr at 250 MHz, Vitis HLS / xsim 2025.1)."
---

# An RF delay through sample buffers

## Learning objectives

1. **Reach the converters through sample buffers, not the boundary port**: `RfSampBufRx` after the
   ADC and `RfSampBufTx` before the DAC, so the user's block may block freely
   ([the RFDC rules](../../guide/rf/rfdc/rules.md); `test_the_rtl_lost_nothing_at_either_converter`).
2. **Address samples by index, not by arrival**: read block *k* at sample `k * 256`, place it at
   `(k + delay) * 256`, and measure the delay at the sink rather than assert it
   (`test_the_delay_is_measured_end_to_end_not_asserted`,
   `test_the_tx_buffer_holds_each_block_at_in_ts_plus_delay`).
3. **Assert each way an RF loop loses samples at its own boundary**: an ADC drop, a capture too old, a
   load too late, a DAC underrun (`test_nothing_was_lost_anywhere_in_the_loop`).
4. **Find the delay's floor by fault injection**: one block below it, the TX loader refuses every
   command (`test_the_delay_floor_is_measured_not_assumed`).

## What it shows

The [block diagram](diagram.html) is drawn from `RfBlkDelaySystem`.

Pattern B, the default for logic beside an RF data converter: each converter boundary is owned by a
buffer that cannot stall it (the RX ingress writes a BRAM, which cannot refuse), and the user's block
between them is an ordinary kernel. A delay rather than a pass-through, because `out_ts = in_ts +
delay` is the buffers' contract and a delay is the smallest block that exercises it.

```mermaid
flowchart LR
  src(["RfDataSource"]) --> adc["Rfdc ADC"] --> rx["RfSampBufRx"]
  rx -- "s_out: block k" --> blk["BlkDelay"]
  blk -- "RxCmd: k * 256" --> rx
  blk -- "TxCmd + payload: (k + delay) * 256" --> tx["RfSampBufTx"]
  tx --> dac["Rfdc DAC"] --> sink(["RfDataSink"])
```

The delay is in **blocks** (`BLKSIZE = 256` samples, a multiple of the 4 samples a word), so every
window is word-aligned by construction: `RfSampBufLoader` refuses a window that is not whole words.

## The files

| file | what to copy from it |
|---|---|
| `examples/rf_blk_delay/rf_blk_delay.py` | `BlkDelay` (one firing a block: `RxCmd`, relay, `TxCmd`; measured `word_cycles` and `fire_overhead`), `RfBlkDelayLoop` (the two buffers and the block), `RfBlkDelayTB`, `RfBlkDelaySystem`; `DELAY_BLOCKS`, `MIN_DELAY_BLOCKS`, `SAMP_RATE`, the buffer depths |
| `examples/rf_blk_delay/src/blk_delay_task.h` | the relay loop, II = 1 |
| `examples/rf_blk_delay/rf_blk_delay_build.py` | pysim, codegen (five tasks, four `mode=bram` ports, the two-level composite flattened), csynth |
| `examples/rf_blk_delay/rf_blk_delay_system_build.py` | the system flow: the loop's wrapper (kernel and both buffers' `bram_t2p`) in a system top, XSI, compare; the RFDC in the testbench |

## The trap

Logic touching the converter boundary directly (pattern A) drops samples when it stalls: the legacy
[RF loopback](../rf_loopback/build.md) lost 72 of 512 words at its first attempt. Here the ADC side
cannot drop by construction and the DAC side is primed `delay_blocks` ahead;
`test_the_rtl_lost_nothing_at_either_converter` holds both counters at zero at RTL, and
`test_the_dac_grid_never_underran_once_the_buffer_was_primed` in pysim.

## Checked by

| test | level |
|---|---|
| `tests/examples/test_rf_blk_delay.py`: the delay measured at every setting (4, 5, 6 blocks), bit-exact through both converters, nothing lost, every command answered, the floor (4 blocks; 6 at 400 MSa/s), the loop ceiling, `test_the_relay_loop_reaches_one_word_per_cycle` (reads csynth's report; skips without one) | pysim, csynth |
| `tests/examples/test_rf_blk_delay_xsi.py` (`-m xsi`): nothing lost at either converter, the converter sets the DAC's rate, bit-exact through both converters | XSI, Vitis HLS / xsim 2025.1, xczu48dr at 250 MHz |

## Run it

```bash
python -m pytest tests/examples/test_rf_blk_delay.py                          # pysim
python -m examples.rf_blk_delay.rf_blk_delay_build                            # pysim, codegen, csynth
python -m examples.rf_blk_delay.rf_blk_delay_system_build --synth check       # the system flow at RTL
python -m pytest tests/examples/test_rf_blk_delay_xsi.py -m xsi
```
