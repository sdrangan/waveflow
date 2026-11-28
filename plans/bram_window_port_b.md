# Plan: a kernel on port B of a BRAM window, wired at RTL

**Status: BUILT, 2026-11-28** (branch `lab/bram-port-b`; the *Record* at the end has every number).
Written in the cloud planning session for `docs/examples/aoa_detect` (its
[architecture](../docs/examples/aoa_detect/arch.md), *The DUT and its devices*), after
`plans/bram_fullrate_port.md`.

**For the agent picking this up:** the same rules as `plans/bram_fullrate_port.md`: read this file and
*Read first*, work on a new branch, commit and push after each stage, no merge or PR unless asked, the
venv, the tool version next to every number, at most two hypotheses before stopping, never loosen a
tolerance.

## Why

The emitter detection example keeps its samples in a ring: a true dual-port BRAM whose **port A** is on
the AXI bus (a `MemSlaveBramWindow`, a view of the front-end device's slave adaptor; downstream units
read it over the crossbar) and whose **port B** the capture kernel writes, a word a cycle, without the
bus. Standard hardware; Waveflow has each half but not the join:

- **pysim is fine as it is.** Port B is `MemSlaveBramWindow.port_b_read` / `port_b_write`: untimed
  method calls, the intended model of a BRAM port (the data is there; the kernel's own model charges
  the cycles), like `BramIF`'s scalar accesses. Nothing in this plan changes pysim's behaviour.
- **RTL stops.** The generated system top cannot connect a kernel's HLS `bram` port to port B of the
  window's memory. `waveflow/build/system_top.py`, `_view_of`, raises *"a BRAM window shared with a
  kernel is not wired by system_top yet"*. The pieces around it exist: the adaptor generator's
  `BramView` already names the kernel's port B (`kport`, `waveflow/build/mm_adaptor_gen.py`), the
  memory's unused kernel ports are tied off (`idle_memory_ports`), and `examples/bram_access` wires
  kernels' `bram` ports to a `T2pBram` shared by two kernels.

## What to build

1. **The binding in Python: the window's port B as a `BramIFSlave`** that a kernel's `BramIFMaster`
   binds (`waveflow/hw/bram.py`, as a `T2pBram` is bound in `examples/bram_access`). Decided
   2026-11-28: the emitter example's capture kernel (`examples/aoa_detect/capture.py`) already writes
   its ring through `BramIFMaster` ports, today bound to `T2pBram` banks in its bench; the window must
   take the same binding. Its words are 128 or 512 bits: `T2pBram` stores such words as `Words` rows
   (`uint64` chunks, lowest first; commit `790a52cb`), the same layout the window's store uses since
   `plans/bram_fullrate_port.md`, so the two agree. Keep the accesses untimed, and keep `port_b_read` /
   `port_b_write` working for existing code (`tests/hw/test_mm_bram.py`).
   **The ring is banked** (`arch.md`): `n_banks` windows of `512 / n_banks` bits, so a device's slave
   adaptor may hold several windows, each with the kernel on its port B; test with 1 and 4.
2. **The lowering.** `system_top._view_of` builds the `BramView` for a window bound to a kernel: the
   kernel's `bram` port wired to the window memory's port B inside the device's sub-top, port A to the
   slave adaptor's leaf (`mm_bram_port`, `mm_bram_port_p1`, or the full-rate leaf of the first plan).
   A window with no kernel on port B keeps today's behaviour (port B tied off).
3. **The checks the binding allows** (as `BramIF` gives `T2pBram`): the word width and depth agree,
   the access (`"write"` for the capture) matches the kernel's port, and a mismatch is refused at
   construction, not at RTL.
4. **The read-during-write hazard manifest** for the window's memory, as the wrapper's
   `bram_hazard_manifest` gives `bram_access`'s, so a traced run can be scanned with
   `waveflow.utils.bram_trace.find_read_during_write`.

## Tests and gates

| Gate | What it shows | Marker |
|---|---|---|
| Existing designs unchanged | every generated system top of the repository's tests and examples byte-identical | fast |
| The binding | a kernel bound to a window's port B: widths, depth and access checked; a mismatch refused | fast |
| A kernel writes port B, a master reads port A | a small device: a kernel writing blocks through port B while a `MemRStream` (or the host) reads them over the crossbar; every word read equals what was written, in pysim and at RTL | `-m xsi` |
| Collisions seen when made | a deliberate scenario where a read meets a write of the same address (`bram_access`'s `collision_scenario` method): the hazard scan is not empty; the normal scenario's is | `-m xsi` |
| With the full-rate leaf | the same gate with `mm_bram_port_pipe` on port A | `-m xsi` |

Add the new XSI gates to `WANT_XSI_GATES`.

## Platform files

None of its own: the window's timing records come from `plans/bram_fullrate_port.md`. If the binding
changes the window's identity (the key its records are filed under), say so and re-key the records
filed by the first plan, as `plans/dse_cg.md` re-keyed the retired core's.

## Docs to update

| Page | What changes |
|---|---|
| `docs/guide/interface/axi_mm/slave_views.md` | the BRAM window with a kernel on port B: how to bind it, what is wired |
| `docs/guide/interface/primitive/bram.md` | a window as the third kind of BRAM a kernel can bind, beside `T2pBram` |
| `docs/guide/systems/devices.md` | one line: a device's slave adaptor can hold a memory its kernel also writes directly |
| `waveflow/hw/mm_bram.py` docstring | remove "not yet joined to `T2pBram` / `BramIF`" |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: the gap closed |

## Stages

| Stage | What | Done when |
|---|---|---|
| 0 | Baseline: `tests/hw/test_mm_bram.py`, `tests/examples/test_bram_access*.py`, `tests/build/test_mm_adaptor_gen.py`, and the `-m xsi` BRAM gates | pass counts recorded |
| 1 | The binding (choose its form, with the reason) and its checks | the binding gate passes; existing tests unchanged |
| 2 | The lowering and the hazard manifest | the byte-identical gate passes; the new device's top generates |
| 3 | The RTL gates | port B written, port A read, bit-exact; collisions seen when made |
| 4 | The docs | pages updated; `pytest tests/docs` passes |
| 5 | A *Record* section at the end of this file | committed and pushed |

## Read first

- `waveflow/hw/mm_bram.py`, `waveflow/hw/bram.py` (`BramIFMaster`, `BramIFSlave`, `BramIF`, `T2pBram`)
- `waveflow/build/system_top.py` (`_view_of`, `idle_memory_ports`), `waveflow/build/mm_adaptor_gen.py`
  (`BramView.kport`), `waveflow/build/wrapper_gen.py` (`bram_hazard_manifest`)
- `examples/bram_access/` and its tests (`tests/examples/test_bram_access*.py`)
- `docs/guide/interface/primitive/bram.md`, `docs/guide/interface/axi_mm/slave_views.md`
- `plans/bram_fullrate_port.md` (the leaf this one must also work with)

## Record

### Stage 0 (2026-11-28): the baseline

On the lab machine (Ubuntu 24.04, 8 cores), branch `lab/bram-port-b` from `origin/main` `f4c0c798`, the
venv's Python 3.12; Vitis HLS / Vivado xsim 2025.1, system g++ 13.3.

| Run | Passed | Skipped | Time |
|---|---|---|---|
| `tests/hw/test_mm_bram.py` | 11 | 0 | |
| `tests/examples/test_bram_access.py` | 18 | 0 | |
| `tests/examples/test_bram_access_system.py` | 2 | 0 | |
| `tests/build/test_mm_adaptor_gen.py` | 13 | 0 | |
| the four together | 44 | 0 | 0.60 s |
| `-m xsi` `tests/examples/test_bram_access_xsi.py` | 12 | 0 | |
| `-m xsi` `tests/build/test_mm_bram_order_xsi.py` | 4 | 0 | |
| `-m xsi` `tests/build/test_mm_bram_pipe_xsi.py` | 6 | 0 | |
| the three together | 22 | 0 | 25 s |
| `-m xsi` `tests/build/test_bram_window_calib_xsi.py` | 12 | 0 | |
| `-m xsi` `tests/build/test_bram_window_contention_xsi.py` | 13 | 0 | |
| the two together | 25 | 0 | 21 s |

`examples/bram_access` had no csynth in this worktree (gitignored output): built first with
`python -m examples.bram_access.bram_access_build --through csynth` (Vitis HLS 2025.1, the example's
own `xc7z020clg484-1` at 10 ns, 14 s). The window gates reused the xsim builds this worktree kept from
`plans/bram_fullrate_port.md` (their `_xsi_work` is cached by the RTL's content). bram_access's pinned
completion cycle is unchanged: 568 (xsim 2025.1). `WANT_XSI_GATES` is 326.

### Stage 1 (2026-11-28): the binding and its checks

**The form: `MemSlaveBramWindow.b_port`, a `BramIFSlave`, bound by a kernel's `BramIFMaster` through a
`BramIF`** -- the binding decided above, and the reasons it holds up in code:

- it is the binding a kernel already makes with a `T2pBram` (the capture's bench), so the capture
  kernel binds a window **unchanged** (`CaptureBench(ring="window")`); `BramIF.bind` is the one place
  the two ends are checked against each other (the element, and so the width; the depth; the access),
  at bind time;
- the window is then the memory the accessor's calls reach (`BramIFMaster._memory()` is the slave's
  owner). Rather than a second copy of `T2pBram`'s storage methods, they moved, unchanged, into a mixin
  `waveflow.hw.bram.BramStore` that both use (`store` / `load` / `store_block` / `load_block` /
  `block_ref` and the range checks): an access outside the memory is refused, a word wider than 64 bits
  a `(k,)` row of `uint64` chunks, lowest first -- the `Words` layout, which the window's store already
  used. The window's `_k` now means what `T2pBram`'s does (0 for a word held as one value; it was 1),
  its store's dtype is its element's (unchanged at 32, 64 and above), and it publishes `read_latency`
  (`bram_t2p.v`'s, through `mm_adaptor_gen.bram_read_latency`) and `addr_bits`;
- **in a device the kernel type says it**: `mm_views`' `BramWindow(name, nelem, port=..., access=...,
  bram_leaf=...)`, as `QueueIn(port=...)` names a stream. `build_mm_device` makes the window with the
  kernel port's element, binds the `BramIF` and registers it on the device with `add_rtl_if` (a wire to
  a memory, not a channel; created lazily, so a device without one keys as before). `bram_leaf` on the
  spec is new: a device could not choose the full-rate leaf before.

New window fields: `port_b_access` (default `"readwrite"`: what `port_b_read` / `port_b_write` already
allowed) and `element_type` (default `word_element(mem_dwidth)`). `port_b_read` / `port_b_write` stay
as they were (untimed, the address wrapped modulo the depth), for the models that hold the window
itself (`tests/hw/test_mm_bram.py`, `tests/hw/test_mm_host.py`).

**The checks**, each refused when the window is made or bound, never at RTL
(`tests/hw/test_mm_bram_port_b.py`): an element not `mem_dwidth` bits (`bram_t2p` has one `DW`), an
element not stored as a raw unsigned word (port A moves raw words), an unknown access; at the bind a
different element (so width), depth or access; in `build_mm_device` a `port` that is not a
`BramIFMaster`.

**Banked.** `n_banks` windows in one adaptor, each with the kernel on its port B: built and checked at 1
and 4 banks, with each leaf (what the kernel writes in bank *b*, the bus reads at view *b*).

**Found: the capture's banks were not a power of two deep.** A bank is `R * (1 + (C / n_banks) *
chan_words)` words (16,392 at the example's sizes), and a slot's header word makes that odd times `R`,
never a power of two -- which a `bram_t2p` (a window's, or a `T2pBram` at RTL) needs (`mem[addr[AW-1:0]]`).
The window refuses it, as it should. `CaptureKernel.ring_words` (new) is the bank's depth, `bank_words`
rounded up to a power of two, declared on the ring ports and on the bench's memories; the ring still
uses the first `bank_words`. At the example's sizes that is 32,768 words a bank, **twice** what the ring
uses -- a cost for `docs/examples/aoa_detect` to weigh (a slot of `2^k - 1` sample words and its header,
or the headers in a bank of their own), not decided here.

**Identity.** The window's identity moves (a new endpoint, two fields). No record is filed under it: a
window's timing records are its memory's (`window_memory`, unchanged), and no window or adaptor key is
pinned in `tests/calib/test_key_stability.py` or held by the platform. Nothing to re-key.

**Gates.** `tests/hw/test_mm_bram_port_b.py`: 13 passed. `tests/examples/test_aoa_capture.py`: the ring
gate runs on `T2pBram` banks and on windows, at 1, 2 and 4 banks (9 passed). Fast `tests/hw`,
`tests/build`, `tests/calib`, `tests/examples` (`-m "not vitis and not xsi and not gem5 and not
sionna"`): 4,271 passed, 96 skipped, 3 failed in 82 s -- the three need build outputs a fresh worktree
does not have, and fail on `origin/main` alike: `test_xsi_workspace_copies.py::test_there_are_workspaces_to_check`
(as in `plans/bram_fullrate_port.md`) and two `test_markov_figures.py` tests (`docs/examples/markov/images/sync_status.json`
is not tracked).

### Stage 2 (2026-11-28): the lowering and the hazard manifest

**The test device** (`examples/bram_ring/`, new): `ring_writer(n_banks, bram_leaf)` is a kernel type
with `n_banks` ring ports (`BramIFMaster`, write) and, in its `mm_views`, one `BramWindow` a bank
(`port=ring_b<b>`, `access="write"`), so `build_mm_device` puts the banks in one adaptor, port B the
kernel's. Banks of `512 / n_banks` bits (the bus width: a window's port A is a bus word), one 4 KB view
each (64 words at 512 bits, 256 at 128). One command (`RingCmd`) writes a block, a word a cycle round
robin over the banks, and forwards a read of it per bank to a `MemRStream` (an `MRCmd` on an internal
stream) after the block is written -- or before (`rfirst`), for the collision scenario; a `RingResp`
echoes the `tx_id`, and a command leaving a bank is refused whole. The system (`ring_system`): the
writer's device and the reader on a crossbar, drivers and sinks the testbench. Its pysim runs at 1 and 4
banks, both leaves, every word read equal to what was written. The HLS body is Stage 3's.

**`system_top`** (`waveflow/build/system_top.py`):

- `_view_of` makes a window's view, `BRAM_VIEWS[bram_leaf]`, its port-B nets named for `b_port`
  (`<window>_b_*`); a window not the bus width is refused.
- The walk records each window whose port B a kernel holds as a `BramPortB` (`SystemTopSpec.bram_b`,
  new, default `()`): the kernel instance and port, the view, the nets, the width, the access, the
  memory. The kernel must be its device's (refused otherwise). A window no kernel holds goes on
  `idle_memory_ports`: port B tied as an on-chip memory's is, the tie in its identity.
- `kernel_pins` knows a `bram` port (the halves its pragma declares, `Dout` the only input), and
  `_instance` wires it as `wrapper_gen` wires a `T2pBram`: `Addr_A` and `WEN_A` to `<kport>_baddr` /
  `<kport>_wen`, which the sub-top adapts (`addr = baddr >> log2(W/8)`, `we = {2{|wen}}`), `Din_A` /
  `Dout_A` straight; a `ram_1wnr` B half open with `Dout_B` driven 0; `Clk` / `Rst` open. A `bram` port
  on no window of its device is refused by name.
- `_rtl_of` elaborates a **fresh** kernel for its ports, and a fresh kernel's `bram` ports are unbound,
  so their `latency=` pragma has no memory to read it from: `bind_window_twins` binds each to a twin of
  the window the real port reaches (same width, depth, element, access, leaf), so the pragma is
  `bram_t2p.v`'s `READ_LATENCY`, as for the real binding. The kernel's own csynth top is generated the
  same way (`bram_ring.kernel_top_spec`: the kernel in a device of its own, its streams free).
- **The hazard manifest**: a device holding such a window gets one (`hazard_manifests`), its scope the
  device's sub-top, one memory a window: port B (the kernel) the write side, port A (the leaf's
  `<view>_a_*`) the read side -- swapped for a kernel that only reads; both word addresses already
  (`addr_shift` 0). A `"readwrite"` kernel is scanned as the writer: a bus write during its read is not.
  `trace_scopes()` dumps that sub-top whole (of two nested scopes xsim dumps the outer only), and the
  other kernels as before.

**The byte-identical gate** (`tests/build/test_system_top_unchanged.py`, new): every system an example's
build DAG holds (24 example DAGs, probes variants included, and the two systolic harnesses) and the BRAM
fixtures' (each window memory's calibration and check, both leaves at 128 and 512 bits; the contention
runs) -- 75 system tops, 386 cases: each top, each sub-top alone, the inventory's parameters and ties,
the trace scopes both ways, the hazard manifests. Recorded on `origin/main` (`f4c0c798`) in a worktree
of its own, then unchanged after Stages 1 and 2. `tests/build/test_adaptor_rtl_unchanged.py` passes too.

**The new device's top generates** (`tests/build/test_system_top_port_b.py`, 11): at 1 and 4 banks and
each leaf, each bank wired to its port (the shift is `>> 4` at 128 bits, `>> 6` at 512), the memories
untied; the hazard manifest names nets the device sub-top declares; the kernel's top carries
`ap_uint<128> ring_b3[256]` with `storage_type=ram_1wnr latency=1`; a spare window no kernel holds is
tied idle and has no hazard entry; a `bram` port on no window is refused; a window not the bus width is
refused.

**Fast suite** (`tests/hw`, `tests/build`, `tests/calib`, `tests/examples`, `-m "not vitis and not xsi
and not gem5 and not sionna"`): 4,284 passed, 96 skipped, 3 failed in 84 s -- the same three as Stage 1.
Each full run also rewrites two tracked platform files with floating-point noise
(`waveflow/calib/platforms/rfsoc4x2_bfm_250mhz/components/vitis_fft_task_16_2_18_2_0_0.{ii,proc}/corpus.csv`,
an FFT calibration test's side effect, not this work's): restored each time, never committed.

### Stage 3 (2026-11-28): the RTL gates

**What runs** (`tests/examples/test_bram_ring_xsi.py`, `-m xsi`; `examples/bram_ring/bram_ring_build.py`):
the ring writer's body (`examples/bram_ring/src/bram_ring_task.h`: one firing a command, the decision
before the loop, the block at II=1, word *i* to bank `i % NB`) csynth'd with the `MemRStream` reader at
the bank width -- Vitis HLS 2025.1, `xczu48dr-ffvg1517-2-e` at 4 ns -- one build root a width (`w512/`
for 1 bank, `w128/` for 4: `mem_r_stream` has one name at every width), the system flow with the AMD
`axi_crossbar`, xsim 2025.1, every run traced. Eight runs: 1 bank of 512 bits and 4 of 128, each with
`mm_bram_port` and `mm_bram_port_pipe` on the windows' port A, each in the `blocks` scenario (through
`compare`) and the deliberate `collision` (through `system_xsi`).

| bank(s) x bits | leaf | words read back | pysim = RTL | last word (cycle) | hazards, normal | hazards, collision |
|---|---|---|---|---|---|---|
| 1 x 512 | `mm_bram_port` | 64 of 64 exact | yes | 221 | none | 6 (words 10-20) |
| 1 x 512 | `mm_bram_port_pipe` | 64 of 64 exact | yes | 162 | none | 6 (words 10-15) |
| 4 x 128 | `mm_bram_port` | 1,024 of 1,024 exact | yes | 2,683 | none | 12 (words 2-25) |
| 4 x 128 | `mm_bram_port_pipe` | 1,024 of 1,024 exact | yes | 1,792 | none | 5 (words 2-20) |

(xsim 2025.1. The first word arrives at the same cycle with either leaf, 45 at one bank and 287 at four;
the full-rate leaf then returns a word a cycle within a burst. Every response, the refusal among them,
is checked field by field; in `blocks` each bank sees 64 or 256 port-B writes over its addresses and as
many port-A reads, each block read only after it was written; the refused command wrote nothing.)

- **Vitis scales the `bram` ports' address as the top undoes**: the RTL it emitted has `Addr_A_local =
  ... << 32'd6` at 512 bits and `<< 32'd4` at 128 (the bram_access guard measured `<< 3` at 64), the
  top's `>> 6` / `>> 4`. The write loop `write_block` achieves II=1 at both widths. csynth's estimated
  clock: 2.368 ns (`bram_ring_1b`), 2.655 ns (`bram_ring_4b`), 2.920 ns (`mem_r_stream`, both widths),
  against 4 ns (Vitis HLS 2025.1 estimates, not implementation).
- **Collisions seen when made, and only then.** The scan of every normal run is empty; the collision
  run's finds collisions at every bank count and leaf, all inside the region it aims at -- at four banks
  on each of the four memories, so every bank's port-B wiring is in the scan. The scan reads
  the device sub-top's own wires named by its hazard manifest (port B the kernel's, port A the leaf's).

**Found on the way** (two hypotheses at most each; both first ones confirmed):

- *The first collision scenario found nothing at one bank.* The trace showed why: the reader starts its
  sweep about 11 cycles after the writer and runs at the same rate (two parallel lines), so it meets
  the writer only at an offset of about 11 words, which a 16-word slot never reached. The collision
  region is now 32 words a bank and the offset moves through 0..25 (`COLLISION_REGION`); it collides at
  offset 10 (full-rate) or from 10 on (half-rate, where the writer catches the reader). At four banks
  the writer fills a bank a word every four cycles, so the reader catches it within the first offsets.
- *The first collision run at four banks stopped the testbench on X data*: the first round read words
  never written (a BRAM is uninitialized at RTL, and the `AxisSlave` refuses X). The region is now
  written once first, as `bram_access`'s collision scenario fills its region; every read after that is
  defined (the BRAM is read-first).

**Gates**: `tests/examples/test_bram_ring_xsi.py`, 16 -- every word read back bit-exact against the
scenario and pysim's recordings equal to the RTL's, the last cycle exact (4); no hazard in the normal
run (4); the collision seen in its region, every response there (4); Vitis's address shift (2); the
write loop's II (2). `WANT_XSI_GATES` 326 -> 342 (the floor holds on collection). From empty build
roots: 16 passed in 6 min (codegen, four csynths, two crossbar IPs, eight xsim runs). The Stage 0 BRAM
gates again: 47 passed (bram_access 12, ordering 4, the pipelined leaf 6, window calibration 12,
contention 13), bram_access's 568 cycles unchanged.

**Seen, not built** (for `docs/examples/aoa_detect`): the system top's stream nets are the bus width
(`_stream_wires`), and a kernel port narrower than them takes the low bits; one wider is not handled. The
capture's sample input is 512 bits while a 4-bank ring's bus is 128, so its device needs either its
input on a bus-width stream or wider stream nets -- not exercised here (the test device's streams are
the bank width).

### Stage 4 (2026-11-28): the docs

| Page | What changed |
|---|---|
| `docs/guide/interface/axi_mm/slave_views.md` | *BRAM window*: the window's `port_b_access` and `element_type`; the kernel side is `b_port`, bound by a kernel's `BramIFMaster` (in a device by `mm_views`' `BramWindow(..., port=..., access=..., bram_leaf=...)`, else by a `BramIF`); what the bind checks; a banked memory as several windows (at most 4 KB each inside an adaptor); `port_b_read` / `port_b_write` kept; what the system top wires and the device's hazard manifest; the RTL gate and its result; telling the reader once a kernel's words are in; `BramPortB` |
| `docs/guide/interface/primitive/bram.md` | *Port A on the bus: a BRAM window* (new): the two memories a kernel's port binds -- `T2pBram` (and a lock over one) in the kernel's wrapper, the window in the device's sub-top -- what they share (`bram_t2p.v`, its `READ_LATENCY`, `BramStore`) and what differs (port A the bus; port B may write, scanned through the device's hazard manifest); *How it lowers*: a window's port B |
| `docs/guide/systems/devices.md` | the adaptor table: a slave adaptor's BRAM window is a memory port the kernel reads and writes directly |
| `docs/guide/interface/axi_mm/slave.md` | `BramWindow`'s parameters in the `mm_views` table; the kernel-side tables; *What is not built yet*: the window's port B is a `BramIF` now (what remains: no ownership stream, 4 KB a window in an adaptor) |
| `waveflow/skills/waveflow-device/SKILL.md` (and its copies, `waveflow skills install --dir . --force`) | a `BramWindow`'s `port=` names the `BramIFMaster` holding port B |
| `waveflow/hw/mm_bram.py` docstring | "not yet joined to `T2pBram` / `BramIF`" replaced in Stage 1; the window's XSI gate named in Stage 3 |

**Not changed, as decided 2026-11-28:** `docs/examples/aoa_detect/arch.md` (the plan listed *The DUT and
its devices*: the gap closed) and `examples/aoa_detect`. The emitter example will move its slot headers
into a header memory of their own and change its docs then. (Stage 1 already gave
`examples/aoa_detect/capture.py` a `ring_words` depth and its bench a `ring="window"` option; see the
summary.)

`pytest tests/docs tests/mcp/test_skills.py`: 118 passed, 2 skipped. All of `tests/mcp`: 215 passed, 8
skipped, 6 failed -- the six `plans/bram_fullrate_port.md` recorded for this machine (four `init` tests
pick the system `python3.12`, which has no `mcp`; two index tests find no generated files a fresh
worktree tracks), none in what this plan touched.

### Stage 5 (2026-11-28): the summary

**What was built.**

- **The binding** (`waveflow/hw/mm_bram.py`, `bram.py`, `mm_device.py`): `MemSlaveBramWindow.b_port`, a
  `BramIFSlave` a kernel's `BramIFMaster` binds through a `BramIF`, as it binds a `T2pBram`; the window's
  `port_b_access` and `element_type`; `BramStore`, `T2pBram`'s pysim storage moved into a mixin both
  memories use; `mm_views`' `BramWindow(..., port=, access=, bram_leaf=)` and the bind in
  `build_mm_device` (a `BramIF`, `add_rtl_if`). `port_b_read` / `port_b_write` kept.
- **The lowering** (`waveflow/build/system_top.py`): a window's view from its leaf; `BramPortB` /
  `SystemTopSpec.bram_b` for each window a kernel holds, wired in the device's sub-top as a wrapper
  wires a `T2pBram` (the byte address shifted, the byte enables reduced, a `ram_1wnr` B half open); an
  idle port B on a window no kernel holds; `bind_window_twins`, so a fresh kernel's `latency=` is its
  window's; the device's hazard manifest and its sub-top in the trace.
- **The test device** `examples/bram_ring/`: a ring writer of `n_banks` windows (`ring_writer`), its HLS
  body, a `MemRStream` reader over the crossbar, `blocks` and `collision` scenarios, a build with one
  root a width.
- **Gates**: `tests/hw/test_mm_bram_port_b.py` (13), `tests/build/test_system_top_port_b.py` (11),
  `tests/build/test_system_top_unchanged.py` (2; 386 cases against `origin/main`'s digests),
  `tests/examples/test_aoa_capture.py`'s ring gate on windows too (+3), `tests/examples/test_bram_ring_xsi.py`
  (16, `-m xsi`). `WANT_XSI_GATES` 326 -> 342.

**The numbers** (Vitis HLS / xsim 2025.1, `xczu48dr` at 4 ns):

| bank(s) x bits | leaf | words read back exact | last word (cycle) | collisions, normal / deliberate | Vitis's address shift |
|---|---|---|---|---|---|
| 1 x 512 | `mm_bram_port` | 64 of 64 | 221 | 0 / 6 | `<< 6` |
| 1 x 512 | `mm_bram_port_pipe` | 64 of 64 | 162 | 0 / 6 | `<< 6` |
| 4 x 128 | `mm_bram_port` | 1,024 of 1,024 | 2,683 | 0 / 12 | `<< 4` |
| 4 x 128 | `mm_bram_port_pipe` | 1,024 of 1,024 | 1,792 | 0 / 5 | `<< 4` |

pysim's recordings equal the RTL's in every normal run; the write loop is II=1 at both widths
(csynth's estimated clock 2.368 / 2.655 ns for the writer at 512 / 128 bits, 2.920 ns for the reader).

**Gates, last runs.** `-m xsi`: the 16 new ones from empty build roots (6 min), and the Stage 0 BRAM
gates again (47, unchanged). Fast `tests/hw`, `tests/build`, `tests/calib`, `tests/examples`: 4,284
passed, 96 skipped, 3 failed (environmental, below). `tests/docs` with the skills tests: 118 passed, 2
skipped. A whole-session `-m xsi` run was not made: most of its gates need examples' csynth outputs a
fresh worktree does not have; the collection reaches the floor (342).

**Found on the way** (each fixed, or recorded, and said where):

- **The capture's banks were not a power of two deep** (Stage 1). A bank is `R * (1 + (C / n_banks) *
  chan_words)` words -- 16,392 at the example's sizes: a slot's header word makes a slot odd -- and a
  `bram_t2p` (a window's, or a `T2pBram` at RTL) addresses `mem[addr[AW-1:0]]`, so its depth is a power
  of two; the window refuses another. Stage 1 gave `CaptureKernel` a `ring_words` (`bank_words` rounded
  up, 32,768: **twice** what the ring uses) so the capture's bench could bind windows at all. **Decided
  2026-11-28:** the emitter example will move its slot headers into a small header memory of their own
  (`R` words), so each bank holds samples only and is a power of two deep; `examples/aoa_detect` and its
  docs change with that, not here. Once it does, `ring_words` equals `bank_words` and can go.
- **The fresh kernel `system_top` elaborates has unbound `bram` ports** (Stage 2), so its `latency=`
  pragma had no memory to read: bound to twins of the windows (`bind_window_twins`).
- **The first collision scenario found nothing at one bank, and the first at four read unwritten
  words** (Stage 3; one hypothesis each, both confirmed): the reader trails the writer by about 11
  cycles at the same rate, so it meets it only at an offset of about 11 words, which the 16-word slot
  never reached; and a never-written BRAM word is X at RTL, which the testbench refuses. A 32-word region
  written once first.
- **A full fast run rewrites two tracked platform files** with floating-point noise
  (`rfsoc4x2_bfm_250mhz/components/vitis_fft_task_16_2_18_2_0_0.{ii,proc}/corpus.csv`, an FFT
  calibration test's side effect): restored each time, never committed. Not this plan's.
- `tests/build/golden/*.json` is hidden by the blanket `*.json` ignore: the new digests are force-added,
  as the existing golden is.

**Seen, not built.**

- **Stream nets are the bus width** (`system_top._stream_wires`): a kernel stream port narrower than the
  bus takes the low bits, one wider is not handled. The capture's sample input is 512 bits while a
  4-bank ring's bus is 128, so its device needs its input on a bus-width stream, or the system top
  wider stream nets. Not exercised here: the test device's streams are the bank width.
- **A `"readwrite"` kernel on port B** is scanned as the writer only: a bus write while it reads is not
  in the hazard manifest.

**What is left.**

- The emitter example's ring on windows at RTL: the header memory above, its capture kernel's HLS body,
  and its sample input against the stream-width limit.
- A window is at most 4 KB inside a multi-view adaptor (each view is a 4 KB window there); one channel's
  block of the emitter's ring is 16 KB, so its banks either get their own bus ports or the adaptor
  larger views.
- An ownership (lock) stream for a window's port B, as `LockedT2pMemIF` gives a `T2pBram`: today who
  may write which words when is the design's, and the hazard scan is the check.
- On this machine, as in `plans/bram_fullrate_port.md`: `test_xsi_workspace_copies.py::test_there_are_workspaces_to_check`,
  two `test_markov_figures.py` tests (`sync_status.json` is not tracked) and six `tests/mcp` tests fail
  for the worktree's setup, not this work.
