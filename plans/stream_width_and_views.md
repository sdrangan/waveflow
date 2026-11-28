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

### Stage 1 (2026-11-28): a stream net as wide as its link

**The rule, as proposed: a net's width is the larger of the bus width and its link's** (`StreamIF.bitwidth`,
rounded up to bytes): `waveflow.build.system_top.net_width`. Why the link and not the kernel ports' widths
(the other candidate the code offers, `ExtPort.width`): pysim checks a link's width against both its
endpoints at bind, so it is one number per link, known for a net that leaves the cut too (where one end
has no port); the ports are then *checked* against it. Surveyed first: no system top of the
byte-identical gate (75 tops) has a link or a kernel port wider than its bus, so the rule leaves every
one of them as it was -- and a top whose port was wider than the bus would have been wired silently
truncated before (the port joined to a bus-width net), which is now refused.

- `StreamNet.width`, set by the walk; `_stream_wires`, `_axis_ports` (sub-top and top ports, so a net
  leaving the cut is a top port of its width), `_fifo` / `fifo_params` (the inventory's `mm_sync_fifo`
  parameters too), the TKEEP / TSTRB ties and `_instance`'s `_narrow_bits` / `_sig_width` take the net's
  width, not `dw`.
- **Refused at the walk, naming the link** (`_check_net_width`): a kernel port wider than its net; on a
  net wider than the bus, a kernel port that is not the net's width (a kernel's ports are the bus width
  in its csynth top unless its class sets `endpoint_port_widths`, so the two ends would differ at RTL) or
  a view as an end (a view's leaf is the bus width; `build_mm_device` cannot make one, so this is a
  guard).
- **The testbench needed nothing**: `AxisMaster` / `AxisSlave` take their chunks from each
  participant's own width (`stream_tb._chunk_args`), so the harness drives the 512-bit port with 8
  chunks a beat beside 2 on the 128-bit ones; `render_system_ports_h` carries names only.

**The test device** (`examples/bram_ring/wide_ring.py`, new; pysim only so far): `wide_ring_writer(bank_words,
bram_leaf)`, a kernel type with `endpoint_port_widths`: a 512-bit `s_data` from the testbench, written a
word a cycle across four 128-bit banks (lane *b* to bank *b*, all at `waddr + i`), each bank a BRAM window
with the kernel on port B, and a register view `regs` (`WideCfg` in, `WideStat` out: the words written,
published after every command) in the same adaptor. One command (`WideCmd`) writes a block and forwards
`rcount` reads of `rlen` words from a bus word address in the device, each next one a bank further -- so
one command type reads back every bank, the register view's status, or the adaptor's hole. The `edges`
scenario takes every address from the adaptor's layout: a block at the start and at the end of every
bank (the bank's last word), a refused block, the status, the hole's first two words and its last.
Its pysim run passes at both leaves (260 words read back, both hole reads recorded by the adaptor).

**Two pysim gaps it found, fixed** (each at its source, both at 128-bit words; the emitter's front end
is a 128-bit bus with a register bank, so it would meet both):

- `MemSlaveRegBank` kept its words as Python ints from a flat array: at 128 bits the status burst is
  `(n, 2)` rows and it failed (`int()` of a list). It now converts rows to ints and back (`_ints` /
  `_words`, the `Words` layout); at 64 bits and below nothing changes.
- `MemSlaveAdaptor` answered a read of the hole with a flat `np.zeros(n)`, which a 128-bit reader
  cannot deserialize: now `(n, k)` rows (`_zeros`).

**Gates.** `tests/build/test_system_top_width.py` (new, 8): the rule; the device's 512-bit net -- top port,
sub-top port, kernel pins unsliced, TKEEP / TSTRB 64 bits, every other net 128; the harness's chunks; a
wide link between two kernels (a pass-through pair built in the test) as a 513-bit `mm_sync_fifo` in the
top, its inventory parameters too, and the same pair at 64 bits on today's rule (128-bit nets, the low
bits); the refusals (a 128-bit port on the 512-bit link, by name, end to end; a port wider than its net;
a view on a wide link). `tests/examples/test_wide_ring.py` (new, 3): the device in pysim at both leaves,
the bank's last word, the hole's two misses, the status; its reads are where the layout puts the views.
`tests/hw/test_mm_regbank.py` +1: a bank of 128-bit words. The byte-identical gates
(`test_system_top_unchanged.py`, `test_adaptor_rtl_unchanged.py`) and `test_system_top_port_b.py`: 15
passed, unchanged. Fast `tests/hw`, `tests/build`, `tests/calib`, `tests/examples` (`-m "not vitis and not
xsi and not gem5 and not sionna"`): 4,299 passed, 96 skipped, 3 failed in 84 s -- the three environmental
ones `plans/bram_window_port_b.md` records (`test_there_are_workspaces_to_check`, two
`test_markov_figures.py`). The run rewrote the two FFT corpus files it always does; restored.

### Stage 2 (2026-11-28): views of their own sizes, one rule in both decoders

**The form: naturally aligned views in one adaptor, as proposed** -- not a crossbar port per large window.
What the code showed:

- **The rule is needed either way.** A view's offset and size reach the crossbar's ranges (`bus_ports`,
  `assign_address_ranges`), the address map (`layout_of`, `slave_map`, the C++ layout headers) and the
  window's own range checks in both forms; only the one-front form also needs the decoder to select by
  size. With the rule in hand that is small: one hit a view, and the leaves already take any `LAW`
  (`mm_bram_port*.v`, `mm_regbank.v` and the queues size their local address by it).
- **A port per window is not simpler**: a device today is all views behind one front or every view on
  a port of its own (`build_mm_device(one_front=)`); the emitter's front end would need a third shape
  (the banks on ports, the header memory and register bank behind a front), new in the device, the
  walk and the address map. Every view on its own port does work, and now takes its window from the
  same layout (gated in pysim and in its address ranges, not at RTL).
- **One front keeps a device one bus slave**: one AXI4 group on its sub-top (what IP packaging,
  `plans/ip_packaging_routes.md`, takes as the device's interface) and one crossbar MI where the front end
  would take five; and ordering guarantee 1 (`plans/mm_slave_adaptor.md`: a write to one view reaches it
  before a later transaction to another is decoded) holds across all of the device's views only behind
  one front.
- **The cost, for `docs/examples/aoa_detect` to weigh** (not decided here): one front serves one
  transaction at a time, so readers of different banks take turns at it -- at most a word a cycle for
  the whole device with the full-rate leaf (128 bits at 250 MHz, 4 GB/s), where ports of their own would
  serve readers of different banks at once.

**The rule** (`waveflow.hw.mm_adaptor.place_views`, beside `VIEW_BYTES`): every window a power of two of at
least 4 KB, placed largest first (equal sizes in declaration order), each right after the one before --
so each offset is a multiple of its own size, without padding -- in the smallest power-of-two span that
holds them; `[used, span)` is the hole, answered SLVERR as before. The result, `ViewPlacement`, carries the
sizes, offsets, span, `used`, each view's address bits, the constant its higher bits have in it
(`select`) and `route(addr)`. Every view 4 KB places view *k* at `k * 4 KB`, as before.

- **A view's size** (`mm_device.view_window`): a BRAM window's memory's bytes (`nelem * DW / 8`) rounded up
  to a power of two, at least 4 KB (`window_bytes`); a queue, register bank or credit view 4 KB.
  `build_mm_device` gives the window module that size (`window=`), so pysim's view and the type's layout
  agree; at 4 KB or below it is the old default, 4096.
- **pysim** (`MemSlaveAdaptor`): `placement = place_views(view windows)`; `span`, `offset_of` and `_route`
  read it. The refusal "a multi-view adaptor uses 4 KB windows" is gone; a window off the rule is refused
  by the placement, naming the views' windows.
- **The type's layout** (`layout_of`): each `ViewEntry` at its placed offset with its window; the span is
  the placement's. `bus_ports` without one front gives each view its window, not 4 KB.
- **RTL** (`render_adaptor_slot`, `adaptor_placement(views)` = `place_views(2**view.law)`): every view 4
  KB renders the decoder as before, byte for byte. Otherwise each view has a hit,
  `req_addr[LAW-1:law_k] == offset_k >> law_k`, the index is the hit's (priority, though at most one can
  hit), the hole is no hit, each view's request carries `req_addr[law_k-1:0]`, and its leaf `LAW = law_k`.
  The read-response select and the order FIFO hold the view's **index** (`view_index_bits`, `ceil(log2
  n)`), as they did -- so the FIFO's width is unchanged. The front's `LAW` (and the inventory's) is the
  placement's. `adaptor_law(n)` stays, for `n` 4 KB views.
- At the emitter's sizes (four banks of 16,384 x 128 bits and a 4 KB register view): banks at 0, 0x40000,
  0x80000, 0xC0000 (256 KB each), `regs` at 0x100000, span 2 MB (the front's `LAW` 21, the crossbar's range
  `2^21`), the hole from 0x101000. *Seen, not built:* the front end's header memory (`R = 8` words of
  `HDR_BW = 64` bits, `examples/aoa_detect/capture.py`) would be a 4 KB view placed like `regs`, but a
  window's port A is a bus word, and it refuses a memory narrower than its 128-bit bus (`_view_of`, from
  `plans/bram_window_port_b.md`): its words would be 128 bits, or the window would need a narrow port A.

**Changed, deliberately:** `tests/build/test_mm_adaptor_gen.py::test_adaptor_refuses_duplicate_names_and_odd_windows`
asserted the old refusal of an 8 KB view in an adaptor. It is now
`..._and_windows_off_the_rule`: an 8 KB view renders (`LAW 13`), a window that is not a power of two of
at least 4 KB is refused by the placement, names must still be unique.

**Platform files: none.** A window's timing record is its memory's (`window_memory(bram_leaf,
mem_dwidth)`, a fixed depth), keyed by neither its size nor its offset; no window or adaptor key is pinned
in `tests/calib/test_key_stability.py`. Every existing window is still 4 KB (the byte-identical gate holds),
so no identity moved.

**Gates.** `tests/build/test_view_placement.py` (new, 28): the rule (aligned, largest first, back to back,
the span a power of two) over six mixes of 4 KB to 256 KB; every view 4 KB is `k * 4 KB` (n = 1..9); off
the rule refused; **pysim's route and the RTL decoder agree** on every view's first and last word and on
the hole's, for each mix -- the decoder's select read back from the generated Verilog and evaluated, not
recomputed (a wrong constant or a wrong local-address slice planted in the text is caught: checked by
hand); each leaf's `LAW`; the order FIFO's width; the device at 4 KB, 64 KB and 256 KB banks -- the
type's layout, the adaptor's placement, its slave map, the system top's decoder and the front's `LAW`
one layout; views on ports of their own at their windows. `tests/examples/test_wide_ring.py`: pysim at 4
KB, 64 KB and 256 KB banks, both leaves (7). The byte-identical gates and `test_mm_adaptor_gen.py`: pass.
Fast `tests/hw`, `tests/build`, `tests/calib`, `tests/examples`: 4,331 passed, 96 skipped, 3 failed in 83
s (the three environmental ones). `tests/docs`: 103 passed, 2 skipped.
