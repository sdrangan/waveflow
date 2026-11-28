# Plan: wide stream nets, and views larger than 4 KB in a multi-view adaptor

**Status: BUILT, 2026-11-28** (branch `lab/stream-width-views`; Stages 0-3 merged in PR #360; the *Record*
at the end has every number). Written in the cloud planning session for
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

### Stage 3 (2026-11-28): the RTL gates

**What runs** (`tests/examples/test_wide_ring_xsi.py`, `-m xsi`; `examples/bram_ring/wide_ring_build.py`, one
build root `wide128/`, gitignored, apart from the 4-bank ring's `w128/` so its cached builds stay as
they were): the wide ring's writer body (`examples/bram_ring/src/wide_ring_task.h`) csynth'd at each bank
depth with the `MemRStream` reader at 128 bits -- Vitis HLS 2025.1, `xczu48dr-ffvg1517-2-e` at 4 ns -- then
the system flow with AMD's `axi_crossbar`, xsim 2025.1, through `compare`, in the `edges` scenario. Four
runs: banks of 4 KB (every view 4 KB: the decoder as it always was, the wide input alone), 64 KB and 256
KB (the emitter's) beside the 4 KB register view, the full-rate `mm_bram_port_pipe` on port A, and at 256
KB `mm_bram_port` too.

**The body**, as the HLS skill shapes it: one command a firing, the blocking command read first, then a
configuration if one waits (`s_cfg.empty()`, never blocking: the register bank holds one snapshot), the
range decision before the loop, the block at II=1 -- each 512-bit word unpacked by the generated lane
routine (`uint128_array_utils::read_stream_lane<512>`, the bank word's, `lane_capacity<512>() == 4`) into
its four 128-bit lanes, lane *b* to `ring_b<b>[waddr + i]`, no `.range()` -- then the forwarded reads, the
response and the status. The words written and the mark are `static`, each under `#pragma HLS reset`. The
pysim golden was changed to the same order (the command, then at most one configuration), so the two
read alike; no scenario commits a configuration. The writer's csynth top is elaborated as the system top
elaborates it (`kernel_top_spec`: a fresh writer, its ring ports bound to twins of the windows), since
the device's register-bank links carry a depth a top's boundary refuses.

| banks | leaf | decoder | words read back | pysim = RTL | first / last word (cycle) |
|---|---|---|---|---|---|
| 4 x 4 KB (256 words) | `mm_bram_port_pipe` | the 4 KB index (span 32 KB, `LAW` 15) | 260 of 260 exact | yes | 62 / 522 |
| 4 x 64 KB (4,096) | `mm_bram_port_pipe` | a hit a view (span 512 KB, `LAW` 19) | 260 of 260 exact | yes | 62 / 522 |
| 4 x 256 KB (16,384) | `mm_bram_port` | a hit a view (span 2 MB, `LAW` 21) | 260 of 260 exact | yes | 62 / 761 |
| 4 x 256 KB (16,384) | `mm_bram_port_pipe` | a hit a view (span 2 MB, `LAW` 21) | 260 of 260 exact | yes | 62 / 522 |

(xsim 2025.1. The 260 words: a block of 32 sample words at the start and one at the end of every bank,
read back bank by bank -- the end block's last word each bank's last -- the register view's status
(`WideStat(words=64, mark=0)`, at the view's status offset), and the hole's first two words and its last
(the span's last word), zeros; the refused command wrote and forwarded nothing; every response checked
field by field. The last response at cycle 145 in every run.)

- **The size-compare decoder costs no cycle**: at the full-rate leaf the run is cycle for cycle the same
  with 4 KB, 64 KB and 256 KB banks (522), the hit a view against the 4 KB index. The half-rate leaf
  takes two cycles a word within a burst (761), as in `plans/bram_window_port_b.md`.
- **The hole answers and the run goes on**: three reads of the hole returned zeros and the reader kept
  reading. The decoder answers them with `rsp_err` (SLVERR); that the response carried SLVERR was not
  looked at (no trace): Vitis's `m_axi` read passes the data on whatever `RRESP` says.
- csynth's estimated clock (Vitis HLS 2025.1, not implementation): the writer 2.246 ns at every depth,
  the reader 2.920 ns, against 4 ns. The write loop `write_block` is II=1 at every depth; Vitis scales the
  `bram` ports' addresses `<< 4`, the system top's `>> 4`.

**Gates**: `tests/examples/test_wide_ring_xsi.py`, 17 -- every word bit-exact against the scenario,
pysim's recordings equal to the RTL's, the last cycle exact (4); each bank's last word, the status and
the hole's zeros where the layout puts them, read from the RTL's recording (4); the csynth'd writer's
`s_data_TDATA` 512 bits and the system top's port too, beside 128-bit ones (3); the write loop's II (3);
Vitis's address shift (3). `WANT_XSI_GATES` 342 -> 359 (the floor holds: 342 collected and 17 quarantined;
`test_xsi_session_gate.py` passes). From an empty build root: 17 passed in 3 min 25 s (codegen, four
csynths, the crossbar IP, four xsim runs). Again after the change, the earlier XSI gates touching an
adaptor, a register bank or a window: 79 passed in 59 s (`test_bram_access_xsi` 12, `test_mm_bram_order_xsi`
4, `test_mm_bram_pipe_xsi` 6, `test_bram_window_calib_xsi` 12, `test_bram_window_contention_xsi` 13,
`test_bram_ring_xsi` 16 -- its pinned cycles unchanged -- `test_mm_fir_xsi` 10, `test_mm_regbank_xsi`,
`test_mm_queue_xsi`, `test_mm_queue_memw_xsi` 2 each). Fast `tests/hw`, `tests/build`, `tests/calib`,
`tests/examples`, `tests/docs`: 4,434 passed, 98 skipped, 3 failed in 89 s (the three environmental ones).

**Found on the way** (one hypothesis each, confirmed):

- *The lane routines landed at the build root*, not in `include/`: an `ArrayUtilsStep` writes where its
  element's `include_dir` says, and `bram.word_element` names none. The build generates them from a
  128-bit unsigned element naming `include/` (the same C++ type and namespace); the kernel's ports keep
  `word_element(128)`.
- *The writer's own csynth top was refused* (`_check_boundary_depth`: `s_cfg` on a link of depth 1): a
  device's links are bound on the kernel, and a top's boundary carries no depth. Elaborated as the system
  top does, from a fresh kernel (`bind_window_twins`), the two specs are one.

Stopped here, as asked; Stages 0-3 were merged to `main` (PR #360). Stages 4 and 5 continue on the same
branch, fast-forwarded to `origin/main` `933fd43c` first (main had moved on: `docs/examples/aoa_detect`
had rewritten pages this plan's docs table names, and `MemSlaveAdaptor` had gained the shared front's
turnaround, `_front_timing`).

### Stage 4 (2026-11-28): the docs

| Page | What changed |
|---|---|
| `docs/guide/interface/axi_mm/slave.md` | a view's window (4 KB, or a BRAM window's memory's size); *Where each view sits* (new, under the address map): the rule (`place_views`), both decoders on it, the emitter's banks as the worked layout, the gates; *One front, shared* (readers of different views take turns); the adaptor's span; *What is not built yet*: the 4 KB limit gone, the mixed device (some views on a front, some on ports of their own) named instead |
| `docs/guide/interface/axi_mm/slave_views.md` | the `window` parameter (no longer 4096 inside an adaptor); a banked memory: each window its own size, and the shared front's cost; the wide ring as the windows' second RTL gate |
| `docs/guide/interface/axi_mm/slave_howitworks.md` | *The decoder*: placed by the rule, its two forms (the 4 KB index, unchanged; a hit a view), the measured cost of the compare (none); `W` in the endpoints' offset table |
| `docs/guide/build/xsi_system.md` (the system top's page) | the walk's table: a stream net the bus width or its link's; *Stream widths* (new): the rule, the FIFO and ties, the testbench model's chunks, `endpoint_port_widths`, what is refused, the gates |
| `docs/guide/systems/devices.md` | the interconnect: a stream may be wider than the bus, its nets its own width; a view's stream is the bus width |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: both RTL gaps closed, and where they are gated |

`pytest tests/docs tests/mcp/test_skills.py`: 118 passed, 2 skipped. No skill states the 4 KB rule or the
bus-width nets (`waveflow/skills/`), so none changed.

### Stage 5 (2026-11-28): the summary

**What was built.**

- **Part A, a stream net as wide as its link** (`waveflow/build/system_top.py`): `net_width` -- the larger
  of the bus width and the link's `StreamIF.bitwidth`, in bytes -- set on each `StreamNet` by the walk;
  its wires, sub-top and top ports, FIFO and ties at that width; refused at the walk, by the link's name:
  a kernel port on a wide link that is not its width (`endpoint_port_widths` makes it so), a port wider
  than its net, a view on a wide link. The testbench needed nothing (its models take their width from
  the participant).
- **Part B, views of their own sizes** (`waveflow/hw/mm_adaptor.py`, `mm_device.py`,
  `waveflow/build/mm_adaptor_gen.py`): `place_views` -- every window a power of two of at least 4 KB, placed
  largest first, naturally aligned, in a power-of-two span with the rest the hole -- the one rule pysim's
  `MemSlaveAdaptor` routes by, the type's layout (`layout_of`, the slave map, the C++ headers) and the
  windows' sizes come from (`view_window`, `window_bytes`), and the RTL decoder is generated from (a hit a
  view; every view 4 KB the decoder as before). Chosen over a crossbar port per window, with the reasons,
  in Stage 2.
- **Two pysim gaps at 128-bit words**, fixed: `MemSlaveRegBank`'s registers and `MemSlaveAdaptor`'s reads
  of the hole.
- **The test device** `examples/bram_ring/wide_ring.py`: a 512-bit sample input on a 128-bit bus, written a
  word a cycle across four 128-bit windows' port B beside a 4 KB register view in one adaptor; its HLS
  body (`src/wide_ring_task.h`, the generated lane routine unpacking each word), its build
  (`wide_ring_build.py`, root `wide128/`) and the `edges` scenario, which takes every address from the
  layout.
- **Gates**: `tests/build/test_system_top_width.py` (8), `tests/build/test_view_placement.py` (28),
  `tests/examples/test_wide_ring.py` (7), `tests/hw/test_mm_regbank.py` (+1),
  `tests/examples/test_wide_ring_xsi.py` (17, `-m xsi`). `WANT_XSI_GATES` 342 -> 359.

**The numbers** (Vitis HLS / xsim 2025.1, `xczu48dr` at 4 ns; 260 words read back in each run, every one
exact, pysim's recordings equal to the RTL's):

| banks | leaf | decoder | span | last word (cycle) |
|---|---|---|---|---|
| 4 x 4 KB | `mm_bram_port_pipe` | the 4 KB index | 32 KB | 522 |
| 4 x 64 KB | `mm_bram_port_pipe` | a hit a view | 512 KB | 522 |
| 4 x 256 KB | `mm_bram_port` | a hit a view | 2 MB | 761 |
| 4 x 256 KB | `mm_bram_port_pipe` | a hit a view | 2 MB | 522 |

The writer's write loop is II=1 at every depth; csynth's estimated clock 2.246 ns for the writer, 2.920 ns
for the reader (estimates, not implementation).

**Gates, last runs.** `-m xsi`: the 17 new ones from an empty build root (3 min 25 s), and the earlier
gates touching an adaptor, a register bank or a window (79, unchanged: the BRAM gates of
`plans/bram_window_port_b.md`, `mm_fir`, the register bank and the queues). Fast `tests/hw`,
`tests/build`, `tests/calib`, `tests/examples`, `tests/docs`: 4,434 passed, 98 skipped, 3 failed (the three
environmental ones). Every existing system top, sub-top and adaptor byte-identical
(`test_system_top_unchanged.py`, `test_adaptor_rtl_unchanged.py`).

**Found on the way**: the two pysim gaps above; the test that pinned the old refusal of an 8 KB view
(changed deliberately, Stage 2); the lane routines' location (an element's `include_dir`) and the
writer's csynth top elaborated as the system top does (Stage 3). And, for `docs/examples/aoa_detect`,
**the shared front**: the views of one adaptor take turns at its one front, so four 128-bit banks read as
one 128-bit port -- which the planning session has since modelled in pysim and made the design's choice:
one 512-bit bank. The header memory narrower than its bus (Stage 2, *Seen, not built*) is closed there
too: it is now as wide as a bank (`examples/aoa_detect/ring.py`).

**What is left.**

- A device with some views behind a front and others on bus ports of their own (a mixed device): not
  built; today a device is one or the other (`one_front`).
- That a read of the hole carried SLVERR at RTL was not looked at (its zeros and the run going on were).
- On this machine, as in `plans/bram_window_port_b.md`: `test_xsi_workspace_copies.py::test_there_are_workspaces_to_check`
  and two `test_markov_figures.py` tests fail for the worktree's build outputs, not this work.
