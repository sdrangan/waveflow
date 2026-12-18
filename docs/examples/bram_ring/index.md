---
title: A ring written through BRAM port B
parent: Reference examples
nav_order: 6.5
example_dir: examples/bram_ring
summary: "A kernel writes a banked ring into BRAM windows through their port B while a MemRStream reads the blocks back over the AXI crossbar through port A, the windows' slave-adaptor leaf. RingWriter (one firing a RingCmd: a block written round robin over n_banks banks, a read forwarded after it, OUT_OF_RANGE refused whole) with BramWindow views in mm_views, build_mm_device, AXIMMCrossBarIF; 1 bank of 512 bits or 4 of 128, mm_bram_port or the full-rate mm_bram_port_pipe on port A. wide_ring adds a 512-bit input over 128-bit banks and windows larger than 4 KB beside a RegBank. Gated at RTL: every word read back bit-exact, a hazard scan clean on the normal run and positive on a deliberate collision, II = 1 write loop (Vitis HLS / xsim 2025.1, xczu48dr at 4 ns)."
---

# A ring written through BRAM port B

## Learning objectives

1. **Give a kernel port B of a BRAM window**: a `BramIFMaster` endpoint a bank, named as the window's
   `port` in `mm_views` (`BramWindow(..., port="ring_b0", access="write")`), with port A on the bus
   ([BRAM window](../../guide/interface/axi_mm/slave_views.md#bram-window);
   `test_what_port_b_wrote_port_a_reads_back_bit_exact`).
2. **Read the blocks back over the crossbar** with a `MemRStream` the kernel commands (`MRCmd` on
   `m_rd`), forwarding a read only after its block is written (`test_the_normal_run_has_no_hazard`).
3. **Prove a hazard scan with a positive control**: the `collision` scenario reads into words being
   written, and the scan must find it, only there (`test_a_deliberate_collision_is_seen`).
4. **Bank a wide stream**: a 512-bit input written lane by lane into four 128-bit banks, beside a
   register view, windows larger than 4 KB (`wide_ring.py`; `test_every_word_read_back`,
   `test_the_wide_input_reads_back_bit_exact`).

## What it shows

The [block diagram](diagram.html) is drawn from `ring_system(n_banks=4)`.

A device whose kernel writes memory by address on port B while the host's bus reads the same memory
on port A: the shape of the emitter example's front end ([aoa_detect](../aoa_detect/arch.md)). Word *i*
of a block goes to bank `i % n_banks` at `waddr + i // n_banks`, a word a cycle; one window a bank, at
`k * 4 KB` in the adaptor. The system top wires each kernel `bram` port to its window memory's port B
and writes a hazard manifest for the traced run.

## The files

| file | what to copy from it |
|---|---|
| `examples/bram_ring/bram_ring.py` | `RingCmd` / `RingResp`, `RingWriter` (port B endpoints, `kernel_task`, `run_iter` as the golden, `write_pipelined`), `ring_writer(n_banks, bram_leaf)` (the `BramWindow` views), `ring_system` (`build_mm_device`, `MemRStream`, `AXIMMCrossBarIF`, `assign_address_ranges`), the `blocks` and `collision` scenarios |
| `examples/bram_ring/src/bram_ring_task.h` | the hand-written body: the II = 1 `write_block` loop over the banks |
| `examples/bram_ring/bram_ring_build.py` | the system flow per width and leaf, traced, with `hazards.json` |
| `examples/bram_ring/wide_ring.py`, `src/wide_ring_task.h`, `wide_ring_build.py` | a 512-bit input over four 128-bit banks; windows up to 256 KB beside a `RegBank` view (`WideCfg`, `WideStat`); reads placed by `layout_of` |

## The trap

Two. A read forwarded before its block is written reads half-written data, and no word-for-word
comparison of a clean run says the scan that should catch it works: hence `collision`, which must
produce hazards, and only in its first `COLLISION_REGION` words. And Vitis scales a `bram` port's
address by `log2(W/8)`, which the system top must undo with the same shift
(`test_vitis_scales_the_bram_address_by_the_shift_the_top_undoes`).

## Checked by

| test | level |
|---|---|
| `tests/examples/test_wide_ring.py`: `test_every_word_read_back`, `test_the_scenario_reads_the_layout` | pysim |
| `tests/examples/test_bram_ring_xsi.py` (`-m xsi`): bit-exact read-back, no hazard, the collision seen, the address shift, `test_the_write_loop_runs_a_word_a_cycle` | csynth and XSI, Vitis HLS / xsim 2025.1, xczu48dr at 4 ns |
| `tests/examples/test_wide_ring_xsi.py` (`-m xsi`): bit-exact read-back, the layout's edges, the 512-bit port, II = 1, the address shift | the same |

The last word's cycle in `blocks` is pinned exactly (`WANT_LAST_CYCLE` in the XSI test): 221 / 162
cycles at one bank and 2,683 / 1,792 at four, with `mm_bram_port` / `mm_bram_port_pipe` on port A
(xsim 2025.1).

## Run it

```bash
python -m pytest tests/examples/test_wide_ring.py                                    # pysim
python -m examples.bram_ring.bram_ring_build --banks 4 --leaf mm_bram_port_pipe --scenario blocks
python -m pytest tests/examples/test_bram_ring_xsi.py tests/examples/test_wide_ring_xsi.py -m xsi
```
