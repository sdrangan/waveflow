# Plan: wide stream nets, and views larger than 4 KB in a multi-view adaptor

**Status: READY for the lab machine, 2026-11-28.** Written in the cloud planning session for
`docs/examples/aoa_detect` (its [architecture](../docs/examples/aoa_detect/arch.md), *The ring*). Two
generator gaps `plans/bram_window_port_b.md` found and recorded (*Seen, not built*), both on the way to
the emitter example's front end at RTL. They are independent: do Part A, then Part B, on one branch from
`origin/main`.

**For the agent picking this up:** the same rules as `plans/bram_window_port_b.md`: read this file and
*Read first*, work on a new branch, commit and push after each stage, no merge or PR unless asked, the
venv, the tool version next to every number, at most two hypotheses before stopping, never loosen a
tolerance. Where this plan proposes a form and the code shows a better one, choose it and write down why.

## Why

The emitter example's front-end device is the capture kernel and its ring: a 512-bit sample input from
the testbench, written a word a cycle across **4 banks of 128 bits** (each a BRAM window, port B the
kernel's, port A on a 128-bit bus) and a **header memory** of 8 words of 64 bits
(`examples/aoa_detect/capture.py`, commit after #354). Two things stop its system top:

- **A. Stream nets are the bus width.** `waveflow/build/system_top.py` declares every stream net
  (`_stream_wires`, `_axis_ports`, `_fifo`) with the system's data width `dw`, the crossbar's. A kernel
  port narrower than that drives the low bits (`_narrow_bits`); **one wider is not handled**. The
  capture's 512-bit `s_samp` on a 128-bit bus has no net.
- **B. A view in a multi-view adaptor is 4 KB.** Both decoders fix it: pysim's `MemSlaveAdaptor`
  (`waveflow/hw/mm_adaptor.py`, `VIEW_BYTES`, refusing any other `window`) and the RTL's
  `render_adaptor_slot` (`waveflow/build/mm_adaptor_gen.py`, `VIEW_LAW = 12`, the view index the address
  above bit 12). A bank is 16,384 words of 16 bytes, **256 KB**, so the front end's adaptor (four banks,
  the header memory, and the register bank for the thresholds and counters) cannot hold it.
  `plans/bus_address_map.md` (D4) made the 4 KB rule one definition both decoders share; keep it one.

## Part A: a stream net as wide as its link

**Proposed rule:** a net's width is **the larger of the bus width and its link's width** (the pysim
`StreamIF.bitwidth`, rounded up to bytes as Vitis does). A link at or below the bus width keeps today's
net, so every existing top is byte-identical; a wider link gets a wider net. (A net exactly the link's
width, narrower than the bus, is cleaner but changes existing tops and their testbench drivers: not now.)

What carries the width:

1. `StreamNet` gains a `width`, set where the walk builds it (`system_top_spec`, from the link).
2. `_stream_wires`, `_axis_ports`, `_fifo` (its `fifo_params`), the TKEEP/TSTRB tie-offs, `_narrow_bits`
   and `_sig_width` take the net's width, not `dw`.
3. A net that leaves the cut (`ext`, a testbench participant such as the sample source): the top port,
   `render_system_tb`'s driver or monitor, and `render_system_ports_h` at the net's width. Check the XSI
   testbench codegen (`xsi_tb_codegen`) handles a 512-bit stream beside a 128-bit bus.
4. Refuse at construction, not at RTL, what is still not handled (e.g. the two ends of a link at
   different widths), with a message naming the link.

## Part B: views of their own size

**Proposed rule: views of power-of-two sizes, each at least 4 KB, each aligned to its size** (natural
alignment), placed largest first, so the adaptor's span is a power of two and a view is selected by
comparing the address bits above its own size. Today's case (every view 4 KB) is the same layout, so
every existing adaptor and address map is unchanged.

1. **One rule, both decoders.** A function (beside `VIEW_BYTES`) that lays out a list of view sizes:
   offsets, the span, and the hole (the unused tail, answered SLVERR as today). pysim's
   `MemSlaveAdaptor` (`span`, `offset_of`, `_route`) and the RTL's `render_adaptor_slot` (the select,
   the view-local address bits, the order FIFO's view index) both call it.
2. **A view's size** is its `window` (a `BramWindow`'s is its memory's bytes; a queue, register bank or
   credit view stays 4 KB).
3. `slave_map()` and the address map docs give each view its size.
4. **The alternative**, if the code shows it simpler: each large window as a slave adaptor of its own
   (its own crossbar port). It costs crossbar ports (5 SIs to the front end alone) and so area and the
   crossbar's timing; say which was chosen and why.

## Tests and gates

| Gate | What it shows | Marker |
|---|---|---|
| Existing designs unchanged | `tests/build/test_system_top_unchanged.py` and `tests/build/test_adaptor_rtl_unchanged.py`: every system top, sub-top and adaptor byte-identical | fast |
| The width rule | a link wider than the bus gets a net of its width, its FIFO too; a link at the bus width is unchanged; a mismatch refused by name | fast |
| The view layout | sizes 4 KB to 256 KB mixed: offsets aligned, largest first, the span a power of two; pysim's route and the RTL's select agree on every view's first and last word and on the hole | fast |
| A wide input on a narrow bus | a small device (extend `examples/bram_ring`, or a new one): a 512-bit stream from the testbench into a kernel that writes it across 4 banks of 128 bits; a `MemRStream` reads the banks over a 128-bit crossbar; every word equal, in pysim and at RTL | `-m xsi` |
| Large views | the same device with its banks 64 KB or larger (the emitter's are 256 KB) and a 4 KB register view beside them in one adaptor; reads of the last word of each bank and of the hole | `-m xsi` |

Add the new XSI gates to `WANT_XSI_GATES`. Record each RTL number with the tool version (2025.1).

## Platform files

None expected: the window leaves' timing records do not depend on the window's size or its offset. If a
record's key includes the window's size or the adaptor's layout, say so and re-key it.

## Docs to update

| Page | What changes |
|---|---|
| `docs/guide/interface/axi_mm/slave_views.md` | a view's size: 4 KB, or a BRAM window's own size, naturally aligned, largest first |
| `docs/guide/interface/axi_mm/` (the address map page, `plans/bus_address_map.md`'s) | the layout rule |
| `docs/guide/systems/devices.md` (or the system top's page) | a stream between kernels, or from the testbench, may be wider than the bus |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: both gaps closed |

## Stages

| Stage | What | Done when |
|---|---|---|
| 0 | Baseline: the byte-identical gates, `tests/build`, `tests/hw/test_mm_*`, the `-m xsi` BRAM gates of `plans/bram_window_port_b.md` | pass counts recorded |
| 1 | Part A: the width rule in `system_top` and the testbench codegen | the width gate and the byte-identical gate pass |
| 2 | Part B: the view layout, one rule in both decoders | the layout gate and the byte-identical gate pass |
| 3 | The RTL gates: the wide input, the large views | bit-exact at RTL, the XSI gates in `WANT_XSI_GATES` |
| 4 | The docs | pages updated; `pytest tests/docs` passes |
| 5 | A *Record* section at the end of this file | committed and pushed |

## Read first

- `waveflow/build/system_top.py`: `StreamNet`, `system_top_spec` (where nets are built),
  `_stream_wires`, `_axis_ports`, `_fifo`, `_narrow_bits`, `_instance`, `render_system_tb`
- `waveflow/hw/mm_adaptor.py` (`VIEW_BYTES`, `MemSlaveAdaptor`), `waveflow/build/mm_adaptor_gen.py`
  (`VIEW_LAW`, `adaptor_law`, `render_adaptor_slot`)
- `plans/bus_address_map.md` (D4), `plans/mm_slave_adaptor.md` (Stage 4), `plans/bram_window_port_b.md`
  (its *Record*: *Seen, not built*)
- `examples/bram_ring/` and `tests/build/test_system_top_port_b.py`
- `examples/aoa_detect/capture.py` (the device this is for)

## Record

### Stage 0 (2026-11-28): the baseline

On the lab machine (Ubuntu 24.04, 8 cores), branch `lab/stream-width-views` from `origin/main` `73b97430`,
the venv's Python 3.12; Vitis HLS / Vivado xsim 2025.1, system g++ 13.3.  No other tool job running.

| Run | Passed | Skipped | Failed | Time |
|---|---|---|---|---|
| `tests/build/test_system_top_unchanged.py` + `test_adaptor_rtl_unchanged.py` | 4 | 0 | 0 | 2.1 s |
| `tests/hw/test_mm_*.py` | 71 | 0 | 0 | 0.7 s |
| `tests/build` (`-m "not vitis and not xsi and not gem5 and not sionna"`) | 1,010 | 16 | 1 | 36 s |
| `-m xsi`: `test_bram_access_xsi` 12, `test_mm_bram_order_xsi` 4, `test_mm_bram_pipe_xsi` 6, `test_bram_window_calib_xsi` 12, `test_bram_window_contention_xsi` 13, `test_bram_ring_xsi` 16 | 63 | 0 | 0 | 42 s |

The one failure is `test_xsi_workspace_copies.py::test_there_are_workspaces_to_check`, the environmental
one `plans/bram_window_port_b.md` records (this worktree's build outputs, not the code). The XSI gates
reused the csynth and xsim builds this worktree kept from `plans/bram_window_port_b.md` (gitignored,
cached by the RTL's content). `WANT_XSI_GATES` is 342.
