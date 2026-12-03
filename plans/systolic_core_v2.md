# The systolic core, v2: local control, timing flat in the array's size

Started 2026-12-02 (the lab, branch `lab/systolic-core` from `origin/main` a65aa302). The user's priority:
make Waveflow's systolic core solid -- closing 4 ns reliably at 16 x 16 and scaling -- as core
infrastructure, even if every downstream result is re-run. The brief: `plans/prompts/systolic_core.txt`.
Every number here is Vitis HLS / Vivado / xsim **2025.1**, `xczu48dr-ffvg1517-2-e`, 4 ns (250 MHz),
unless it says otherwise.

**Status: Phase 2a done (2026-12-03); stopped before Phase 2b (the partial-sum store in the RTL element).**
(e), the array as RTL, is the systolic core at `Pmax` 1 -- every `Pmax`-1 engine's default -- and `Pmax` > 1
engines keep the HLS core, unchanged. See *Phase 2a* and its summary at the end. (Phase 1, below, is the
record of the choice: every candidate as a core option, off by default.)

## The plan, as changed by the user (2026-12-02, mid-session)

1. Candidate **(e) first**: the processing-element array as hand-written, parameterized RTL (one PE
   module, generate over R x C; registered local enables, valid bits travelling with the data, the
   drain a shift chain -- no broadcast stall, clear or mux), behind a stream interface, the engine's
   control, feeding and output kept in HLS, wrapped as Waveflow's other RTL blocks are. Bit-exact to
   `matmul.py` through the existing compare. Full measurement at 16 x 16 and 8 x 8 (three
   implementation runs).
2. **(a) row tasks** and **(b) a never-exiting task**: a quick probe only -- csynth and one
   out-of-context implementation at 16 x 16 -- enough to say whether either is competitive.
3. **(d) AMD Vitis BLAS's systolic GEMM**: read its source, report how it keeps control local; no
   build unless it suggests something (e) lacks.
4. (c) dropped unless the diagnosis points at it.

## Diagnosis: what Vitis does with the array's control (probes, Vitis HLS 2025.1)

The earlier study (`plans/aoa_devices_rtl.md`, *The engine's timing against the array's size*;
`plans/aoa_timing_closure.md`) found the 16 x 16 core's failing net is the core task's load of the step
loop's state (26,358 loads under one enable, through LUTs and a BUFGCE), and that neither `style=frp` nor
DSP latency 0 removes it -- the enable moves. A probe here (`/tmp/claude-1000/wf/systolic/probe/p1`, a 4 x 4
array of `static` state in a free-running `hls::task` whose body is one step, a function-level
`PIPELINE II=1`, `read_nb` in and `write_nb` out, so nothing can stall):

* `style=stp` (default): every `static` register is loaded under `ap_CS_iter3_fsm_state4 & ~ap_done_reg`
  -- the pipeline stage's iteration-FSM flip-flop (the task's `ap_start` / `ap_continue` are tied to 1, so
  `ap_done_reg` is constant 0 after synthesis).
* `style=frp`: under `~ap_block_pp0_stage0_11001 & ap_enable_reg_pp0_iter3` -- the block term constant 0,
  the stage valid a flip-flop.

So in HLS the hand-off goes (no parent, no loop to exit) and the stall goes, but **every register of the
array is still loaded under one enable: its pipeline stage's valid flip-flop**, now with no logic in front
of it. That is better (a flip-flop into a BUFGCE or a replication tree, about 3.2 to 3.4 ns of route by the
earlier study's numbers) but it is still one net to the whole array, which is why (e) puts the array in RTL.
Hand-written RTL is the only way found to give the array's registers **no enable at all**.

## (d) Vitis BLAS's systolic GEMM (read, not built)

Read from `github.com/Xilinx/Vitis_Libraries` (main), `blas/L1/include/hw/xf_blas/gemm.hpp`,
`gemm/systolicArray.hpp`, `helpers/utils/types.hpp`, `helpers/utils/utils.hpp`:

* **Float path** (`Gemm<float, ...>`): `#pragma HLS DATAFLOW` over `SystolicArray::process`: one process
  (`systolicArray`) writes every row's A stream and the first row's B; **a DATAFLOW of row units**, each
  `macs` = `muls` + `adds` (two processes a row), no process per element. **B flows row to row** through
  streams (`macs(l_dataA[col], l_dataB[col], l_dataB[col + 1], l_sum[col])`); A is **distributed by one
  process** to M row streams, then shifted along the row in a shift register (`l_aSlr.shift`). B's column
  skew is a triangular SRL at injection (`TriangSrl`).
* **Tile start**: a tag travels with the data -- `DualTaggedType` (`m_flush`, `m_exit`), set by `tagAB`
  (`l_flush = (k == 0)`); each row delays it N (`ap_shift_reg`) and counts its own outputs.
* **Drain**: per-row output streams merged by a binary tree (`Merge<...>::merge`), not a shift chain.
* **Stalls**: none global -- every process blocks only on its own streams (`PIPELINE style = stp`), so
  each row stalls locally; no `frp`, no `hls::task`, no free-running loops. The A distributor is one
  process writing all M rows, so the slowest row back-pressures all of them (buffered by `depth = 2 M`).
* **Other types** (the generic path): one pipelined loop over a register array with an index-driven
  read-out -- today's Waveflow core's shape.

**What it says for this study**: it is candidate (a) -- local control by elastic rows, each with its own
stall -- not a design with no enable. Nothing in it is something (e) lacks (e has neither a stall nor a
mux; its only enables are per element and per row, from registers), so it was not built.

## (e) The array as RTL beside the HLS

### The design

`waveflow/build/rtl/systolic_array.v` (Verilog-2001 generate; a `.v` so the existing `xvlog -f` flow
compiles it as it is):

* **The element** (`systolic_pe`): x moves right, b moves down, a register each; the four products in
  four DSP48E2 (A, B, M, P registers), the accumulators in P registers. The real part is written
  `acc + ar br - ai bi` **with `ai bi` first, cascaded into the accumulating DSP**: in that order Vivado
  2025.1 maps it to two DSPs and no fabric, in the other order it took a third (an element synthesized
  alone: 4 DSP, 157 FF, 3 LUT, 0 CARRY8 against 5 DSP). The flag (a tile starts) rides with x; on it the
  shadow takes the sum and the accumulator restarts from the tile's first products. A **valid bit**
  rides with x too: a bubble's products are 0 (the multiplier's M register reset by the element's own
  copy of the bit), so the array can step every cycle.
* **No stall**: the array steps every cycle; a step without an accepted edge word is a bubble.
  Back-pressure stops at the input: `s_in_TREADY` is a register, low when the output FIFOs could not
  hold one more tile's results (a credit per tile, NT = 4 tiles).
* **No clear**: no reset reaches the array. After a reset the input is held off for 2 (R + C) + 16
  cycles, so the flags in flight leave, and the FIFOs drop what drains meanwhile; only the input's
  credit and the output's FIFOs and counters are reset.
* **No mux -- the drain a shift chain**: when a tile's DRAIN flag reaches the last element of a group of
  L lanes, the row loads those L shadows into its chain register, which moves **two rows a step** toward
  the bottom (two interleaved chains, even and odd rows). Why two: with the scan's tile period P = C = L
  (16), a shadow holds its value for exactly one step, and the flags reach row i one step after row
  i - 1. A chain moving one row a step meets each row's load at the same step (a collision every row);
  moving against the flags it drains one group every two steps (half rate). Moving two rows a step it
  never meets a load (row r's group passes row k at a step row k does not load) and each chain delivers a
  group a step: one register a row, no hold register (the earlier `systolic_drain` option held each
  group, 42 k FF at 16 x 16). The two chains end in two small LUTRAM FIFOs read in turn, so the groups
  leave in today's central drain order (per tile, dn = i + cg R): the collector's placement is unchanged.
* **The period**: with R < L and C > L a tile shorter than C - L + 1 steps would let a row's last group
  of one tile and its first of the next load at once (found in xsim at R = 2, C = 8, L = 4); the feeder's
  period is `max(kp, R C / L, L, C - L + 1)` -- unchanged wherever R = L, as at every point in use.
* **The run-out**: a FLAG that drains the job's last tile, then L - 1 empty steps (the next FLAG must come
  L steps later) -- against today's L + R C / L: the array drains the last tile on its own.
* **Each element keeps its own control registers** (`dont_touch` on the valid, flag and drain bits). They
  are equal along an anti-diagonal (every element of one sees a bubble or a flag at the same step), and
  Vivado 2025.1's synthesis merged them: one register a diagonal driving up to 16 elements across the
  array (fanouts 55 and 421), which were the first build's 20 worst paths (16 x 16 engine, +0.228 ns,
  Default and Explore alike). Kept, every control net is one element wide.
* **Transport stages** (`IPIPE` = `OPIPE` = 2): free-running flip-flops (no enable, no reset, not an SRL)
  after the input register and between the chains' ends and the FIFOs. With them absent and the array
  fixed, the 16 x 16 engine closed at +0.154 ns (Default) and the worst paths had moved to the HLS
  side of the boundary: Vitis's AXI-Stream register slice on the 808-bit `feed` port (its state register
  into the 792-bit data select, 3.66 ns of route) and a B bank's block-RAM address from the feeder (fanout
  24, 3.41 ns of route) -- compact control stretched to reach the array's spread-out edges. The stages let
  the placer keep that control compact and cover the distance with registers that have no enable.
  +2 cycles of latency at each end, nothing to the throughput.
* **Its words** (the contract, in `systolic_engine_core_task.h`, `wf_engine::edge_word` / `group_word`):
  the edge word is the X lane group (R lanes of `a_t`), the B lane group (C lanes of `ba_t`, conj(B)
  applied), FLAG, DRAIN, to a whole byte; the group word is a lane group of L lanes of `acc_t` (the exact
  sums, unrounded).

The HLS side (`systolic_engine_core_task.h`): **`systolic_engine_feed_task`** (the core's control and edge
reads -- per job, per output, the X and B blocks held, one edge word a step) and
**`systolic_engine_collect_acc_task`** (the collector, which now rounds each group once: to `c_t`, or for
GRAM with GID to `cg_t`; the imaginary sum negated first for `MUL_AH` / `GRAM`). The bit-exact model is
unchanged: every sum exact, one rounding.

The Python side (`waveflow/linalg/systolic_engine.py`): core option **`rtl_array`** (8; `Pmax` 1, form 4,
alone), `EngineFeed`, `EngineCollectAcc`, `SystolicArray` (an `HwModule` with `rtl_module()`), wired with
`add_rtl_mod` / `add_rtl_if` so the array's two streams are wrapper wires and the HLS top's ports `feed`
and `sums` are joined inside the wrapper. The engine's pysim must be `"flat"` (the tasks' pysim is not
written: Phase 2).

**Framework changes (outside the systolic files -- flagged for the user)**: the RTL-module wrapper
joined a kernel to hand-written RTL by BRAM ports only, and could not pass an `m_axi` port through. (e)
needed both, additively (every existing design's generated output unchanged; `tests/build/test_rtl_module.py`,
`test_wrapper_gen.py`, `test_system_top.py`, `tests/linalg/` pass):

* `waveflow/build/rtl_gen.py`: a stream row in the port mapping (`StreamIFMaster` / `StreamIFSlave`
  without TLAST: `tdata`, `tvalid`, `tready`); `RtlModule.reset` (an active-low reset tied to `ap_rst_n`).
* `waveflow/build/composite_gen.py`: `TopSpec.joined` (the boundary ports joined to RTL inside the
  wrapper: not pins), `rtl_joined_eps` / `rtl_joined_ports`; the testbench walks skip them as `bram` ports.
* `waveflow/build/wrapper_gen.py`: the stream join (three wrapper wires a port; the RTL module may be
  either end), the module's reset, an `m_axi` pass-through (pin widths read off a csynth'd unit), and the
  BRAM hazard manifest skipping stream wires.
* `waveflow/hw/harness.py`, `waveflow/hw/hw_system.py`: a joined port gets no stand-in and does not set the
  system's data width.

### Verified

* The RTL array alone (xsim 2025.1, a Python model of the feeder's protocol, random tiles, random input
  gaps, output back-pressure 1 in 16): exact at R x C / L = 4 x 4 / 4, 4 x 8 / 4, 2 x 8 / 4, 4 x 16 / 4,
  1 x 4 / 4, 8 x 8 / 8, 16 x 16 / 16 (16-bit operands, 42-bit sums).
* The engine through the existing compare (`engine_scale build --opts rtl`: csynth, pysim (flat), XSI,
  `compare` on the search's three workloads `aoa_gram`, `aoa_scan`, `aoa_pair`): **clean at 4 x 4, 8 x 8
  and 16 x 16**.
* The systolic unit (`engine_scale units --opts rtl`, its five scenarios `late`, `values0`-`2`, `edges`):
  **clean at 8 x 8 and 16 x 16**; and the engine at 32 x 32 on `fed`. Every run re-made with the final RTL.

## (b) and (a): the same design with the array in HLS (probes)

To make the probes answer one question each -- can HLS hold the array without an enable to all of it? --
they are (e) with only the array changed: the same feeder, the same edge words, the same valid bits,
credits and two-row drain chain, the same rounding collector; the RTL module replaced by HLS tasks
(`systolic_engine_core_task.h`, `O_HLSARRAY`, `O_HLSROWS`; core options `hls_array` (16), `hls_rows` (32)):

* **(b) `hls_array`**: the array as the `static` state of **one never-exiting free-running task**
  (`systolic_engine_array_task`: a step a firing, `PIPELINE II=1 style=frp`, `read_nb` / `write_nb` only,
  so no stall and no hand-off), plus a small blocking merge task (`systolic_engine_merge_task`: the two
  chains' ends in the drain order, a credit back each tile).
* **(a) `hls_rows`**: (b)'s array split into **row groups of 2 rows**, one free-running task each
  (`systolic_engine_rows0_task` / `_rows_task` / `_rowsz_task`), each with its own control -- its stages'
  valid registers reach only its rows -- linked by a word a step (the raw edge values, the B values its
  last row used, its last two rows' chain registers). A link delays everything crossing it alike, so row
  i of group g is delayed i - g steps locally, not i, and the chain still moves two rows a step.

Both are bit-exact through the compare at 4 x 4 and at 16 x 16 (`aoa_gram`, `aoa_scan`, `aoa_pair`). They
were built and implemented once each at 16 x 16, without (e)'s transport stages (those came after), as the
user's plan asked: enough to say whether either is competitive.

## Cycles at RTL (xsim 2025.1)

The final RTL (with its transport stages); every run through `compare`, every output the golden's.

**The engine** on the search's workloads (`aoa_points`: `Kmax` 256 in one panel, `GRAM`, `Nmax` 256, 12-bit
operands): each command's end, and the search back to back (`aoa_pair`'s last scan's end less its first
scan's, as `plans/aoa_devices_rtl.md` measured it):

| engine | `aoa_gram` | `aoa_scan` | `aoa_pair` | search back to back |
|---|---|---|---|---|
| 8 x 8, `no_store` | 1,616 | 2,124 | 1,616 / 3,156 / 3,736 / 5,276 | 2,120 |
| **8 x 8, (e)** | 1,624 | 2,132 | 1,624 / 3,147 / 3,710 / 5,233 | **2,086** (-34) |
| 16 x 16, `no_store` | 591 | 843 | 591 / 1,138 / 1,205 / 1,752 | 614 |
| **16 x 16, (e)** | 604 | 856 | 604 / 1,127 / 1,170 / 1,693 | **566** (-48) |
| 16 x 16, (b) `hls_array` | 603 | 915 | 603 / 1,185 / 1,215 / 1,797 | 612 |
| 16 x 16, (a) `hls_rows` | 631 | 979 | 631 / 1,249 / 1,307 / 1,925 | 676 |
| 4 x 4, (e) | 8,304 | 6,250 | 8,304 / 13,375 / 16,526 / 21,597 | 8,222 |

A command alone is 8 to 13 cycles longer with the RTL array (the HLS ports' register slices, the
transport stages, the element's 4-stage pipeline, the chain and its FIFO); commands back to back run
faster, because the run-out is L steps instead of L + R C / L: the array drains the last tile on its own.
(b) and (a) were measured before the transport stages and keep the HLS merge's per-tile firing, whose
credit round trip slows short tiles (the scan): they are probes, not tuned.

**The systolic unit** (`SearchDevice`, its five scenarios through `compare`): a job alone (`late`'s first)
and back to back (`values0`'s period):

| unit | alone | back to back | compare |
|---|---|---|---|
| 8 x 8, `no_store` | 4,556 | 4,556 | clean |
| **8 x 8, (e)** | **4,574** (+18) | 4,574 | clean |
| 16 x 16, `no_store` | 2,035 | 2,035 | clean |
| **16 x 16, (e)** | **2,063** (+28) | 2,063 | clean |

The unit's job is latency-bound (the Gram matrix, `Q` read back, the scan, `W` folded), so it sees the
array's extra latency on both commands and none of the back-to-back gain: +28 cycles at 16 x 16 is +1.4 %
of the job (`units.ENGINE_FED_CYCLES[16]` would move 1,715 -> about 1,743; measured in Phase 2).

**32 x 32** (`r32c32`: `Mmax` 32, `Kmax` 256, `Nmax` 256, 512-bit words, 12-bit operands): the engine with
the RTL array is **bit-exact through compare** on the `fed` workload (10 commands; ends 1,457 / 11,902 /
11,980 / 12,058 / 12,129 / 12,207 / 12,278 / 12,992 / 13,511 / 14,037). The HLS core's 32 x 32 was csynth'd only
(3 h 54 min; 1.0 M LUT estimated against the part's 425 K) and could not be implemented.

## Implementation (Vivado 2025.1, out of context, 4 ns)

One flow for every build, the baseline included (`examples/systolic/core_impl.py`, driven by
`engine_scale impl3`): `synth_design -mode out_of_context` (defaults) and a 4 ns clock on `ap_clk`, the
checkpoint kept; then `opt_design`, `place_design` with the run's directive, `phys_opt_design`,
`route_design`, all otherwise default. The placements: **Default**, **AltSpreadLogic_high**,
**ExtraNetDelay_high**, **Explore** (Vivado 2025.1's placer has no seed; Explore placed every (e) build
exactly as Default did, so the other two directives are what make three placements). A top with RTL
beside it is implemented as its wrapper (the csynth'd kernel, `systolic_array.v`, the wrapper
`wrapper_gen` renders), so the array is inside the measured scope. LUT / FF / DSP / BRAM are the routed
design's (block RAM in RAMB36 tiles).

**The engine with (e)** (the final RTL: local control registers, transport stages):

| engine (e) | Default | AltSpread | ExtraNetDelay | Explore | LUT | FF | DSP | BRAM tiles |
|---|---|---|---|---|---|---|---|---|
| 8 x 8, 256-bit | **+0.408** | +0.496 | +0.389 | +0.408 | 9,691 | 23,122 | 274 | 121.5 |
| 16 x 16, 512-bit | **+0.364** | +0.357 | +0.287 | +0.364 | 21,158 | 67,780 | 1,042 | 125 |

WNS in ns, 0 failing endpoints in every run; WHS +0.004 to +0.023. The worst paths: at 8 x 8 the feeder's
column-tile counter into a B bank's block-RAM address (fanout 24 to 88, the route); at 16 x 16 Vitis's
register slice on the `feed` port (its state into the 792-bit select, 3.4 ns of route) in three
placements, and in ExtraNetDelay an element's own DSP-to-DSP path (+0.287). **No path through the array's
control** in any run.

**The systolic unit with (e)**:

| unit (e) | Default | AltSpread | ExtraNetDelay | Explore | LUT | FF | DSP | BRAM tiles |
|---|---|---|---|---|---|---|---|---|
| 8 x 8 | **+0.488** | +0.513 | +0.362 | +0.488 | 14,051 | 33,329 | 289 | 166 |
| 16 x 16 | **+0.229** | +0.343 | +0.343 | +0.229 | 28,252 | 90,285 | 1,065 | 173.5 |

The unit's worst path in every placement but one is the feeder's column-tile counter into the B banks'
block-RAM addresses (fanout 136 at 16 x 16, 31 at 8 x 8): HLS, outside the array -- the next limit.

**Where the resources go** (the 16 x 16 engine with (e), after synthesis, `report_utilization
-hierarchical`): the RTL array 12,665 LUT (1,248 of them LUTRAM: the output FIFOs; 878 SRL: the skew
lines), 56,567 FF, 1,024 DSP; the HLS part 9,093 LUT, 11,453 FF, 18 DSP, 108 RAMB36 + 34 RAMB18. About 221 FF
an element: its shadow (2 x 34), its share of the row's chain register (68), the x / b pass-through
registers (53) and its kept control bits.

## The comparison, per array size (Vivado 2025.1, out of context, 4 ns)

WNS in ns per placement (Default / AltSpread / ExtraNetDelay / Explore; Explore placed every (e) build and
the 8 x 8 baselines as Default did). `no_store` is today's best option (`Pmax` 1), re-measured here through
the same flow -- not `export_design`'s, so its numbers differ from `plans/aoa_devices_rtl.md`'s (16 x 16
engine +0.096 there). Cycles from the tables above.

**16 x 16**

| design | Default | AltSpread | ExtraNetDelay | Explore | worst (min over placements) | LUT | FF | DSP | BRAM tiles | cycles |
|---|---|---|---|---|---|---|---|---|---|---|
| engine, `no_store` | +0.150 | **-0.007** (19) | **-0.116** (921) | +0.150 | -0.116 | 69,447 | 93,231 | 1,043 | 125 | search b2b 614 |
| **engine, (e)** | **+0.364** | +0.357 | +0.287 | +0.364 | **+0.287** | **21,158** | **67,780** | 1,042 | 125 | **566** |
| engine, (b) `hls_array` (probe) | +0.105 | -- | -- | -- | (one run) | 35,862 | 80,529 | 1,042 | 125 | 612 |
| engine, (a) `hls_rows` (probe) | +0.193 | -- | -- | -- | (one run) | 62,397 | 130,633 | 1,042 | 125 | 676 |
| unit, `no_store` | **-0.557** (18,457) | **-0.445** (22,621) | +0.076 | **-0.132** (5,556) | -0.557 | 87,881 | 129,423 | 1,066 | 178.5 | alone 2,035 |
| **unit, (e)** | **+0.229** | +0.343 | +0.343 | +0.229 | **+0.229** | **28,252** | **90,285** | 1,065 | 173.5 | alone 2,063 |

(failing endpoints in parentheses.) The baseline's failures are all the global enable: the step loop's stage
valid (`ap_enable_pp0_iter5` / `iter7`, `ac_on..._pp0_iter6`) and `c_out`'s `full_n` into clock enables of
7,394, 26,358 and 29,900 loads -- the knife edge of `plans/aoa_timing_closure.md`, now shown across
placements of one netlist: the engine passes two placements and fails two, the unit passes one in four.

**8 x 8**

| design | Default | AltSpread | ExtraNetDelay | Explore | worst | LUT | FF | DSP | BRAM tiles | cycles |
|---|---|---|---|---|---|---|---|---|---|---|
| engine, `no_store` | +0.308 | +0.218 | +0.458 | +0.308 | +0.218 | 22,221 | 29,969 | 275 | 121.5 | search b2b 2,120 |
| **engine, (e)** | **+0.408** | +0.496 | +0.389 | +0.408 | **+0.389** | **9,691** | **23,122** | 274 | 121.5 | **2,086** |
| unit, `no_store` | +0.122 | **-0.008** (2) | +0.076 | +0.122 | -0.008 | 29,961 | 43,342 | 290 | 171 | alone 4,556 |
| **unit, (e)** | **+0.488** | +0.513 | +0.362 | +0.488 | **+0.362** | **14,051** | **33,329** | 289 | 166 | alone 4,574 |

**Scaling, (e)** (the engine; `r4c4`: 128-bit words, `r32c32`: `Mmax` 32, 512-bit):

| array | Default | AltSpread | ExtraNetDelay | worst | LUT | FF | DSP | BRAM tiles | the worst path |
|---|---|---|---|---|---|---|---|---|---|
| 4 x 4 | +0.363 | +0.264 | +0.263 | +0.263 | 5,051 | 9,454 | 87 | 121.5 | a B bank's block-RAM output into the feeder (fanout 1) |
| 8 x 8 | +0.408 | +0.496 | +0.389 | +0.389 | 9,691 | 23,122 | 274 | 121.5 | the feeder's tile counter into the B banks' addresses |
| 16 x 16 | +0.364 | +0.357 | +0.287 | +0.287 | 21,158 | 67,780 | 1,042 | 125 | the `feed` port's register slice; an element's DSP to DSP |
| 32 x 32 | +0.307 | -- | -- | (one run) | 59,745 | 226,493 | 4,114 | 162.5 | an element's own flag into its own DSP (fanout 103) |

**Flat**: Default +0.36 to +0.41 ns from 4 x 4 to 16 x 16 and +0.307 at 32 x 32, the worst of three placements
+0.26 to +0.39, and at no size is the worst path in the array's control. The HLS core's WNS fell from +0.36
(4 x 4, all three options) to -0.59 ns (16 x 16) in the earlier study, and `no_store` here to -0.116 at
16 x 16. **32 x 32 fits the part and closes 4 ns** (one placement; 4,114 of the part's 4,272 DSPs, 14 % of its
LUTs, 27 % of its FFs; 56 min of implementation) -- the HLS core's 32 x 32 was estimated at 1.0 M LUT by
csynth (3 h 54 min) and never implemented. (32 x 32 at 4 DSPs an element leaves the part 158 DSPs, so it is a
scaling result, not a configuration for the study.)

**The probes**, against (e) at 16 x 16 (Default placement):

* **(b) `hls_array`, +0.105 ns**: it closes, with a third of (e)'s margin, and the diagnosis predicts why --
  the one free-running task's stage registers still load everything they hold; the worst path is one of
  its stage flags into a 749-wide select (5 levels, 3.37 ns of route). 35,862 LUT, 80,529 FF: Vitis's
  datapath for the same array is 70 % more LUT and 19 % more FF than the hand-written one.
* **(a) `hls_rows`, +0.193 ns**: local control does help (more margin than (b)), but the row-group links
  are 2,984-bit FIFOs (Vitis puts two words of shift register on each): 62,397 LUT and 130,633 FF, three
  and two times (e)'s. Its worst path is a group's chain-load select into its link FIFO (fanout 1,089).
* Both could be tuned (transport stages, wider row groups, a leaner link), but neither can lose its
  per-task enable, and both cost more than (e) for less margin. **Neither is competitive with (e)**; per the
  user's plan they stop here.

## Recommendation

**Make (e), the array as RTL beside the HLS, Waveflow's systolic core.**

1. **It meets every Phase 1 target.** At 8 x 8 and 16 x 16, engine and systolic unit: Default WNS +0.229 to
   +0.488 ns (target +0.15) and the worst of three distinct placements +0.229 to +0.389 (target +0.10). The
   baseline, re-measured through the same flow, fails at 16 x 16 in two placements of four (engine, -0.116)
   and three of four (unit, -0.557), and the 8 x 8 unit in one (-0.008).
2. **Its timing is flat**: +0.36 / +0.41 / +0.36 / +0.31 ns from 4 x 4 to 32 x 32, never limited by the array.
   What limits it now is HLS at the boundary -- the feeder's B-bank addresses, the `feed` port's register
   slice -- small, known, and independent of R x C beyond their widths.
3. **It is smaller**: at 16 x 16 the engine is 70 % fewer LUTs (21 K against 69 K) and 27 % fewer FFs (68 K
   against 93 K), the unit 68 % and 30 % fewer, at the same DSPs and block RAM.
4. **Cycles**: an engine command alone +8 to +13; back to back faster (the search 566 against 614 at
   16 x 16, 2,086 against 2,120 at 8 x 8); the systolic unit's job alone +28 at 16 x 16 (2,063 against 2,035,
   +1.4 %) and +18 at 8 x 8.
5. **Bit-exact**, through the existing compare, at 4 x 4, 8 x 8, 16 x 16 and 32 x 32 (engine) and 8 x 8 and
   16 x 16 (unit, five scenarios each); the model, `matmul.py`, unchanged.

The cost is a second source for the array: hand-written Verilog beside a C++ model. That is the
`rtl_module` hook's purpose (`plans/rtl_module.md`), and the vector gates are the answer it already names.

## Phase 2, if (e) is chosen

What (e) does not do yet, and what making it *the* core takes:

* **The partial-sum store** (`Pmax` > 1: the centre, the LTBF points, `fed_measure`, `mimo_cg`): the
  `S_STORE` / `S_KEEP` / `D_ACC` paths in the RTL element -- a LUTRAM a element addressed by the tile index
  that rides with the flag, written as the shadow latches and read as the tile restarts, so the store stays
  local (today's central store write was the default core's worst path). Until then (e) is `Pmax` 1 only.
  (`form` 3 is only a sweep axis; a PE variant if wanted.)
* **C simulation**: a C++ model of the array for the engine's csim gate (`engine_csim.py`) -- (b)'s
  `systolic_engine_array_task` is that model already (the same protocol, bit-exact at RTL); the csim
  harness then steps it until its input is drained.
* **pysim**: the tasks' models (`EngineFeed`, `EngineCollectAcc`, the array as a timed latency) instead of
  `pysim="flat"` only; the core's phase re-fitted and calibrated at every calibrated point.
* **The cost model** (`cost.py`): the array priced per element (4 DSP, about 221 FF, 49 LUT at 16 x 16) and
  the HLS part per task, re-fitted on the implemented points.
* **The framework extension** (below) with its own tests and guide (`docs/guide/comp_codegen/rtl_module.md`:
  stream joins, the `m_axi` pass-through).
* **The gates and constants** re-measured: the engine's exact-cycle gates, `units.ENGINE_FED_CYCLES`
  (16: 1,717 -> 1,745 after the block, measured here; 8: 3,982 -> 4,000), `SEQ_FIXED_CYCLES` /
  `SEQ_TAIL_CYCLES` re-fitted, the C = 12 search constants; the guide's numbers; the whole DUTs at 4 ns.
* **The next limits**, if margin is wanted beyond +0.23: the feeder's column-tile counter into the B banks'
  addresses (fanout 136 at the unit: an address register a bank, or the banks' reads one step earlier), and
  the `feed` port's register slice (fanout 792: `register_mode` on joined ports, or narrower ports).

## For the user to decide

1. **The design**: (e) as recommended, or another.
2. **The framework extension** (e) needs, made additively here (outside the systolic files, so flagged):
   stream joins between an HLS top and hand-written RTL in the `rtl_module` wrapper, an `m_axi`
   pass-through in that wrapper, and joined ports skipped by the harness and the testbench. Keep it (it is
   what (e) is built on), or ask for another route.
3. **`Pmax` > 1**: build the store in the RTL element (recommended: one core for every configuration), or
   keep the HLS core for `Pmax` > 1 engines.
4. **The old options and the probes**: retire `no_store`, `systolic_drain`, `free_run` and the probes
   `hls_array` / `hls_rows` once (e) is the core (recommended: keep `hls_array`'s task as the csim model and
   remove the rest), or keep them as options.

## Where everything is

* Branch `lab/systolic-core` (from `origin/main` a65aa302), no pull request.
* The RTL: `waveflow/build/rtl/systolic_array.v`. The HLS: `waveflow/build/systolic_engine_core_task.h`
  (`systolic_engine_feed_task`, `systolic_engine_collect_acc_task`; the probes' tasks). The options:
  `waveflow/linalg/systolic_engine.py` (`rtl_array` 8, `hls_array` 16, `hls_rows` 32; `EngineFeed`,
  `EngineCollectAcc`, `SystolicArray`, `EngineArrayHls`, `EngineMergeHls`, `EngineRowsHls`).
* The framework: `waveflow/build/rtl_gen.py`, `wrapper_gen.py`, `composite_gen.py`, `waveflow/hw/harness.py`,
  `hw_system.py`; the unit: `examples/aoa_detect/search_unit.py`.
* The tools: `examples/systolic/engine_scale.py` (`build`, `units`, `impl3`, `report_v2`; tags `rtl`, `hlsa`,
  `hlsr`), `examples/systolic/core_impl.py` (the one implementation flow).
* The record: `examples/systolic/core_v2.json` (every build's csynth, cycles, and per placement WNS / TNS /
  failing / WHS / LUT / FF / DSP / BRAM and its five worst paths). The builds and checkpoints:
  `/tmp/claude-1000/wf/systolic/build/<point>_<tag>/` and `unit_a<A>_<tag>/` (`impl/<run>/` each).
* The RTL array's own test: `/tmp/claude-1000/wf/systolic/rtltest/` (a Python model of the feeder's protocol,
  xsim) -- to become a gate in Phase 2.

## Summary (to paste into the cloud session)

Branch `lab/systolic-core` (from `origin/main` a65aa302); record `plans/systolic_core_v2.md`,
`examples/systolic/core_v2.json`. Vitis HLS / Vivado / xsim 2025.1, `xczu48dr-ffvg1517-2-e`, out of context, 4 ns.
**Phase 1 done; no default changed; waiting for the user's choice.**

* **Diagnosis**: in HLS, a never-exiting free-running task removes the stall and the parent's hand-off, but
  every register of the array is still loaded under its pipeline stage's valid flip-flop -- one enable to the
  whole array. Only hand-written RTL gives the array's registers no enable.
* **(e), the array as RTL** (`waveflow/build/rtl/systolic_array.v`, core option `rtl_array`): R x C elements, 4 DSP
  each; valid bits travel with the data (a bubble adds 0), back-pressure stops at the input (credits), no
  reset in the array, the drain a register a row moving two rows a step (collision-free at the scan's P = C
  = L), each element's control kept its own, free-running transport stages at both ends. The feeder and the
  rounding collector stay in HLS. Bit-exact through the existing compare at 4 x 4, 8 x 8, 16 x 16, 32 x 32
  (engine) and 8 x 8, 16 x 16 (unit).
* **WNS (Default / AltSpreadLogic_high / ExtraNetDelay_high)**, against `no_store` through the same flow:
  engine 16 x 16 **+0.364 / +0.357 / +0.287** (no_store +0.150 / -0.007 / -0.116); unit 16 x 16 **+0.229 / +0.343 /
  +0.343** (no_store -0.557 / -0.445 / +0.076); engine 8 x 8 **+0.408 / +0.496 / +0.389** (+0.308 / +0.218 / +0.458);
  unit 8 x 8 **+0.488 / +0.513 / +0.362** (+0.122 / -0.008 / +0.076). Explore placed as Default throughout.
* **Flat**: engine Default +0.363 (4 x 4), +0.408 (8 x 8), +0.364 (16 x 16), **+0.307 (32 x 32, which now fits:
  4,114 DSP, 60 K LUT, 226 K FF)**; the worst path never in the array.
* **Resources (16 x 16)**: engine 21 K LUT / 68 K FF (no_store 69 K / 93 K), unit 28 K / 90 K (88 K / 129 K);
  DSP and block RAM unchanged.
* **Cycles**: engine search back to back 566 (614) at 16 x 16, 2,086 (2,120) at 8 x 8; unit alone 2,063 (2,035)
  and 4,574 (4,556); after the block 1,745 (1,717) and 4,000 (3,982).
* **Probes** (16 x 16, Default): (b) one free-running HLS task +0.105 ns, 36 K LUT / 81 K FF; (a) row-group
  tasks +0.193, 62 K / 131 K. (d) Vitis BLAS's systolic GEMM is (a)'s shape (DATAFLOW of row units, local
  stalls, tags with the data, per-row outputs merged): nothing (e) lacks.
* **Recommendation**: (e) as the core. Phase 2: the partial-sum store in the RTL element (`Pmax` > 1), the csim
  model ((b)'s task), pysim and calibration, the cost model, the framework extension's tests and guide, every
  gate and constant re-measured, the whole DUTs. Framework change made for (e), flagged: stream joins and an
  `m_axi` pass-through in the `rtl_module` wrapper.
* **No downstream constant has moved yet** (nothing is default). If (e) becomes the core, the 16 x 16 unit's
  `ENGINE_FED_CYCLES[16]` 1,717 -> 1,745 (+28) and `[8]` 3,982 -> 4,000 (+18) as measured here (from today's
  `no_store` values; the default core's are 1,715 / 3,980), to be re-measured in Phase 2 with the C = 12 constants.


## Phase 2a: (e) the core at `Pmax` 1 (2026-12-03)

The user's decisions on Phase 1 (2026-12-03): (e) becomes Waveflow's systolic core; keep the framework
extension (stream joins and the `m_axi` pass-through in the `rtl_module` wrapper, joined ports skipped by the
harness) with its own tests and guide section; `Pmax` > 1 gets the partial-sum store in the RTL element as a
second step (Phase 2b) and keeps the HLS core until then; retire `no_store`, `systolic_drain`, `free_run` and
`hls_rows`, keep `hls_array`'s task as the C++ csim model of the array. Stop and report between 2a and 2b; no
pull request.

### What the core is now

* **`Pmax` 1: the RTL array** (`waveflow/build/rtl/systolic_array.v`, `SystolicArray`), the default of every
  `Pmax`-1 engine, with `EngineFeed` (`systolic_engine_array_feed_task`, renamed from
  `systolic_engine_feed_task`: `SystolicEngineMem`'s feeder has that name) and `EngineCollectAcc`
  (`systolic_engine_collect_acc_task`) in the core's and the collector's places. `array_kind` says which:
  `"rtl"`, `"hls"` (the option `hls_array`: the RTL's C++ model in its place, for C simulation), `"core"`
  (`Pmax` > 1). The engine's pins are unchanged; its top is wrapped (`systolic_engine_top`).
* **`Pmax` > 1: the HLS core as before the options** (`systolic_engine_core_task`, 11 template arguments, no
  `OPT`). Checked at the centre (`Pmax` 4, 128-bit words), csynth 2025.1 of `origin/main`'s header (the options
  compiled in, off) against HEAD's: every one of the 13 modules the same in resources and latency (top 36
  BRAM18, 154 DSP, 36,481 FF, 31,629 LUT; latency 34 / 239 / 2,586), the Verilog different only in names (the
  core's instance suffix `_0_0_s` -> `_0_s`, source-line numbers in names, compiler temporaries).
* **Retired**: `no_store`, `systolic_drain`, `free_run`, `hls_rows`, `rtl_array` (now the default);
  `CORE_OPTIONS` is `{"hls_array": 16}`, and `with_core_options` refuses the rest by name.
* **The credits, sized by shape** (`array_protocol.credits`): `NT = max(4, 32 // (ceil(R/2) * C/L))` -- 16 at
  4 x 4, 8 at 8 x 8 and 4 x 8, 4 at 16 x 16 and 32 x 32 -- the tiles of results the two output FIFOs hold, as
  many as fill a 32-deep FIFO (one column of distributed RAM, which a shallower FIFO costs as much as). Found by
  the 8 x 8 calibration: at a tile period of `G` = 8 steps, back-to-back short jobs (16 tiles at `k` <= 8)
  stalled the feeder 16 cycles, the credit's loop (the tile's end to its last group's leaving, about 26 cycles,
  plus the collector's restart between jobs, about 20, csynth 2025.1) longer than 4 tiles' 32 steps. With 8 the
  stall is gone (the calibration run 53,803 -> 53,791 cycles) at no cost in LUTs.

### C simulation (2a.1)

`examples/systolic/engine_csim.py` runs a `Pmax`-1 engine with `hls_array`: the array's C++ model
(`systolic_engine_array_task` + `systolic_engine_merge_task`) fired after the feeder until its input is drained
(`FIRE_ARRAY`: the flush, `4 (R + C) + 64` steps), the merge while both chains hold a tile, the tasks after the
array only once it is quiet; `-DAP_INT_MAX_W=4096` for the 1,088- to 1,344-bit group words. Exact at 4 x 4
(2,726 output words, 7 statuses), 8 x 8 / 256 (498, 7) and 16 x 16 / 512 (1,130, 7); the unit's engines at 8 and
16 (`tests/examples/test_aoa_search_unit.py`).

### One source of truth (2a.2)

`waveflow/linalg/array_protocol.py` is the array's contract: the edge word (`R` lanes of `A`, `C` of
`conj(B)`, FLAG, DRAIN) and the group word, the Python array (`ArrayModel`: `matmul_exact` per tile, groups in
the drain order) and the RTL's schedule (`exit_cycles`). `waveflow/linalg/array_gate.py` makes random jobs
(gapped input, back-pressured output) and runs them through all three -- the Python model, `systolic_array.v`
under xsim and its C++ model under Vitis HLS C simulation -- comparing every group bit for bit; once neither
gapped nor back-pressured, every group on `exit_cycles`' cycle. `tests/linalg/test_systolic_array_vectors.py`:
five shapes (4 x 4, 4 x 8 with two column groups, 2 x 8 with `R < L`, 8 x 8, 16 x 16 at 16-bit operands): 23
tests, all pass (xsim / Vitis HLS 2025.1), the credits as sized above.

### pysim and calibration (2a.3)

pysim runs the tasks: `EngineFeed` (the edge words a step, its panel a timed phase), the array as its Python
model at the RTL's schedule (each tile's groups from its flag time plus `exit_cycles`), `EngineCollectAcc`
(the exact sums rounded once). The flat model adds the array's exit latency. The feeder's panel phase,
calibrated at RTL (`fed_measure calibrate`, xsim 2025.1), is **2 + 1.00 * steps at all four calibrated points,
exact** (290 cycles at 288 steps; residual 0 on all 18 panels):

| point | record | was (the HLS core) |
|---|---|---|
| `r16c16_512` (16 x 16, 512-bit, fed) | `engine_feed-16fd2daa` | `engine_core-f2ad9941`, 5 + 1.00 steps (293) |
| `r8c8_256` (8 x 8, 256-bit, fed) | `engine_feed-f4dd139f` | `engine_core-eb8584fc`, 6 + 1.00 steps (294) |
| `unit16` (the search unit's 16 x 16 engine, `c_gram`, 16-bit) | `engine_feed-26718cd4` | `engine_core-c2782dd4`, 5 + 1.00 steps |
| `unit8` (its 8 x 8 engine) | `engine_feed-c95f80a6` | none (the default model) |

Retired records: `engine_core-725709b9` and `-bfe3696a` (the retired option sets), `-c2782dd4`, `-eb8584fc`,
`-f2ad9941` (`Pmax`-1 HLS cores). Calibrating a stream-wrapped kernel needed its tasks traced inside the
wrapper: `SystemTopSpec.kernel_scope` (`<scope>.kernel` for a kernel joined by streams only; a BRAM-wrapped
kernel stays at the wrapper's scope, whose wires its hazard scan reads), used by `trace_scopes` and
`phase_calib`. pysim against the RTL over the calibration runs: 12 to 13 cycles a job fast (0.4 %), as the HLS
core was (the fed search: 1,748 against 1,696 over four jobs).

### The search unit (2a.7; xsim 2025.1)

Measured on the unit's own gates (`tests/examples/test_aoa_search_unit.py` at C = 8, `test_aoa_readers_c12.py`'s
`late12` / `values12` at C = 12), the device's pysim re-fitted to the RTL on the cached runs:

* **C = 8, 16 x 16**: a search alone **2,063** cycles (2,033 on the HLS core); every scenario back to back
  exact against pysim with the sequencer's constants **unchanged**, `late` within 4. The RTL array's pysim
  reproduces the RTL engine's timing inside the unit.
* **C = 8, 8 x 8**: alone **4,574** (4,554; the same at 4 and 8 credits); `SEQ_TAIL_CYCLES[8]` 254 -> **246** makes
  every scenario exact back to back; the two `LATE` jobs of `late` run 23 and 22 cycles long in pysim (19 and 18
  before), the record's untraced over-count, so `LATE_WITHIN[8]` 37 -> 45.
* **C = 12** (alone at RTL; on the `no_store` core 2,036 / 4,557 / 2,340 / 4,646): 2 x 512 16 x 16 **2,064**,
  2 x 512 8 x 8 **4,575**, 4 x 256 16 x 16 **2,368**, 4 x 256 8 x 8 **4,664**. `SEQ_C12_EXTRA_CYCLES` re-fitted:
  `values12` exact everywhere, `late12` within 1 (8 x 8 on 2 x 512: its `LATE` over-count, 43).
* **The study's model** (`units.SearchUnit`): `ENGINE_FED_CYCLES` {16: 1,745, 8: 4,000} as measured in Phase 1
  (2,063 - 318 and 4,574 - 574 after the block); `FED_C12_EXTRA_CYCLES` unchanged {1, 1, 1, 42} (the model
  without them 2,063 / 4,574 / 2,367 / 4,622); `LATE_CYCLES` re-measured (a `LATE` job alone at 16 x 16, the
  second queued at 8 x 8: +10 to +16, the array's latency on the Gram matrix).
* **The v4 study's model on its workload** (`tests/examples/test_aoa_dut_v4.py`): designs 1 to 4 unchanged, design 5
  (474, 3, 87, 383) -> (476, 5, 91, 383). Its RTL record (`dut_v4.json`, by hand: about 1.5 h of xsim a design) was
  run on the `no_store` unit: **to be re-run**.

### The cost model (2a.4)

At `Pmax` 1 the engine is priced in two halves (`waveflow/linalg/cost.py`, fitted by
`examples/systolic/array_resources.py`, record `examples/systolic/array_resources.json`):

* **The HLS part per task, on csynth** (Vitis HLS 2025.1), as every engine task is. The two new tasks' models
  (`models/systolic_engine_array_feed_task`, `models/systolic_engine_collect_acc_task`), fitted on the engines
  built here -- `engine_scale`'s at 4, 8 and 16 a side, the resource sweep's `p1` (4 x 8, `Mmax` 8, rebuilt
  with the array) and the search unit's engines at 8 and 16 -- with the three `Pmax`-1 fed points held out.
  DSPs counted, **exact at all nine points**: the feeder's two index products (`T = (m/R)(n/C)` and `T*P`, the
  latter two slices past the 27-bit port: 3, and 2 at `p1`, where csynth narrows `m/R`), the collector's five
  (`m*(n/L)` two slices past the port; a 32 x 32 csynth, taken before 2a stopped at 16 x 16, gave 4 and 2 as the
  rules say). LUT / FF: the feeder on
  its edge word's bits (fit mean 4.8 % / 5.5 %, worst 10.9 % / 17.6 %; the held-out fed points 2.2 % / 1.8 %,
  worst 6.1 % / 4.9 %; a block-depth term was dropped: `Nmax` 64 and 256 give the same feeder, 2,391 / 2,393 LUT
  at 8 x 8); the collector on its lanes' exact sums, `L*ACCW`, and the same again for an engine with `c_gram`
  (two roundings) (fit 1.1 % / 2.1 %, held out 0.9 % / 1.1 %). The other tasks keep their sweep-fitted models; the engine's own share
  drops the core -> collect FIFO (the sums travel the wrapper's wires).
* **The array per element, on implementation** (Vivado 2025.1, out of context, Default placement, the
  `systolic_array` instance's own utilization): `models/systolic_array`, `ArrayResourceModel` -- 4 DSPs an
  element, no block RAM, LUT and FF fitted on the elements' sums (`R*C*ACCW`), the edges' skew bits and the
  output FIFOs' group width. Fitted on the five implemented arrays (4 x 4, 8 x 8, 16 x 16 at 12-bit operands; the
  unit's 8 x 8 and 16 x 16 at 16-bit): DSPs exact; in-sample LUT 0.7 % / FF 0.1 % on the mean -- four parameters on
  five points, so **leave-one-out** is the honest figure: LUT 7.0 % on the mean (25.2 % worst, 4 x 4 from the
  larger ones), FF 0.8 % (2.9 %). Per element: 48 to 54 LUT and 220 to 302 FF at 12-bit operands (the FIFOs and
  skew lines shared over fewer elements at 4 x 4), 58 to 67 LUT and 275 to 312 FF at 16-bit.
* **Where the array is counted**: in the engine's own share (`EngineShareModel`), so the kernel's class model
  (`estimate_system`) and a composed estimate (`add_rm` then `compose`, which walks `sub_comps` only) agree --
  1,044 DSPs at 16 x 16 (20 in the HLS part).
* **The fed points, scored once** (`fed_measure csynth`, the HLS part against csynth): DSP and BRAM exact at all
  five, FF 3.8 % on the mean -- and **LUT 14.3 %, missing the 10 % target**: not the new tasks (within 8 % there)
  but the A loader at 256 and 512-bit words, which the sweep (64 and 128 bits) fitted at a third of csynth's
  (1,948 against 6,138 at `r8c8_256`) -- as it was before, hidden then by the HLS core's 150 k LUT. Refitting it
  on these points would be refitting on a miss (`plans/calib_2025_1.md`, rule 2) and would move every `Pmax` > 1
  engine's prediction: **for the user to decide** (a wide-word term for the A loader, on the engines built
  here). csynth's LUT are about twice the implemented in any case (the 16 x 16 engine: 21.0 k csynth for the
  HLS part, 8.9 k implemented).

### Where Phase 2a is

* The core: `waveflow/build/rtl/systolic_array.v` (the array), `waveflow/build/systolic_engine_core_task.h`
  (`systolic_engine_array_feed_task`, `systolic_engine_collect_acc_task`, the C++ model
  `systolic_engine_array_task` / `systolic_engine_merge_task`, and the HLS core for `Pmax` > 1),
  `waveflow/linalg/systolic_engine.py` (`EngineFeed`, `EngineCollectAcc`, `SystolicArray`, `EngineArrayHls`,
  `EngineMergeHls`; `CORE_OPTIONS = {"hls_array": 16}`), `waveflow/linalg/array_protocol.py` (the words, the
  Python array, the schedule, the credits), `waveflow/linalg/array_gate.py` (the three-way vectors).
* The cost model: `waveflow/linalg/cost.py` (`engine_feed_dsps`, `engine_array_feed_structure`,
  `engine_collect_acc_structure`, `ArrayResourceModel`, the array in `EngineShareModel`); the filed models
  `waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/{systolic_engine_array_feed_task,
  systolic_engine_collect_acc_task, systolic_array}/params.json`; the fit `examples/systolic/array_resources.py`
  -> `array_resources.json`.
* The calibration: `waveflow/linalg/calib/modules/engine_feed-*` (four records); `examples/systolic/fed_measure.py`
  (`calibrate`, `calib_points()`) -> `fed_points.json`'s `calibrations`.
* The framework: `waveflow/build/system_top.py` (`kernel_scope`), `waveflow/build/phase_calib.py`; tests
  `tests/build/test_wrapper_streams.py`; guide `docs/guide/comp_codegen/rtl_module.md` (*Logic beside the kernel,
  joined by streams*).
* The gates: `tests/linalg/test_systolic_array_vectors.py`, `tests/examples/test_systolic_scale.py`,
  `test_systolic_fed.py`, `test_aoa_search_unit.py`, `test_aoa_readers_c12.py`, `test_aoa_units_pool.py`.
* The guide: `docs/guide/dsp/systolic/systolic_engine.md` (*The array as RTL (`Pmax` 1)*).
* The builds: `/tmp/claude-1000/wf/systolic/` (`c2a/` the engines and units, `calib/` the calibrations and fed
  points, `c12/` the C = 12 units, `aoa_pts/`, `gates/`), deleted once recorded.

### The array's words: one width limit, lanes through the generated utils, the group word's slice

The user's requests on the 1,088-bit group word (2026-12-03, mid-2a): fine as a container, but (1) set
`AP_INT_MAX_W` in one place every flow includes before `ap_int.h`, (2) pack and unpack the lanes with the
generated array utils, not by hand, (3) watch the group word's register slice in implementation like the feed
port's, and report before narrowing it.

1. **`waveflow/build/wf_apint.h`**: `AP_INT_MAX_W` 4096, and an `#error` if it comes after the first
   `ap_int.h` (`__AP_COMMON_H__` defined). The generated top includes it first, ahead of `hls_task.h`, through a
   new `TopSpec.prelude_includes` (any module of the graph names it: `SystolicEngine` at `Pmax` 1, so a unit
   holding one too; empty, every other top renders byte-identically, `test_system_top_unchanged`). C
   simulation's testbench (`engine_csim.py`) puts the spec's prelude first, and the array's C++-model test
   (`array_gate.py`) includes it first; the per-flow `-DAP_INT_MAX_W=4096` flags are gone. The word types
   `static_assert` against the limit. (csynth accepted the wide words without it; C simulation did not.)
2. **Lane types** (`LaneTraits`, a `Traits` with `lanes`, `waveflow/linalg/formats.py`; not a field of `Traits`
   itself: a module's identity reads its attributes, and an empty `lanes` field moved every engine's identity,
   `Pmax` > 1 included, orphaning its calibration records -- found by `test_systolic_engine`): at `Pmax` 1 the core
   traits name `a_lanes`
   (`R` x `a_t`), `ba_lanes` (`C` x `ba_t`) and `acc_lanes` (`L` x `acc_t`), each a struct whose `pack<W>` /
   `unpack<W>` call the generated `write_array_lane` / `read_array_lane` of the element `mem_format(f, f.W)`;
   `LinalgStep` specializes each element's utils at its word's width (384 / 416 / 1,088 at 16 x 16) beside any
   message widths. The feeder, the collector and the C++ model set and get each lane through them, a lane at a
   time (`set<W>` / `get<W>`: the utils' `write_lane` / `run_lane`), around `wf_engine::edge_word<FID, R, C>` /
   `group_word<FID, L>`. (The first version passed arrays of `std::complex` to the utils' array routines; at the
   unit's 16-bit engine csynth split a 17-bit lane's real part into a piece its partition did not cover, and the
   feeder's step loop fell to II = 3 -- the calibration caught it, `2 + 3.00 steps` -- where the 12-bit engines'
   13-bit lanes were unaffected.) In Python `array_protocol.pack_lanes` / `unpack_lanes` are
   `waveflow.hw.arrayutils.write_array` / `read_array`. The layout is the RTL's (lane `k` at `[2Wk, 2W(k+1))`,
   real low), so `systolic_array.v` is unchanged. What is still joined by hand is the edge word's two lane
   words and its FLAG / DRAIN bits (`edge_word::make` / `split`, `array_protocol._place` / `_take`) -- word
   fields, not lanes. **csynth (Vitis HLS 2025.1) identical** to the hand-packed version: the 16 x 16 fed engine's
   14 modules and the unit's 16 x 16 engine's 14 the same in resources and latency (307 / 376 BRAM18, 20 / 20 DSP,
   7,896 / 11,770 FF, 20,985 / 25,669 LUT, 2.92 ns), so the implementations stand.
   `Pmax` > 1 traits and ids unchanged; `Pmax`-1 ids moved (the lanes are in the traits), so the feeder's four
   calibrations were re-filed. **Not converted, for the user**: the A, B and C blocks' lane groups between the
   loaders, the feeder, the collector and the store (`wf_lanes.h`, hand `.range()`, shared with the `Pmax` > 1
   core) -- converting them changes every engine's HLS. **Found**: `waveflow.linalg.lanes.pack_groups` /
   `unpack_groups` build a lane's `2W`-bit field in one `uint64`, so for `W` > 32 they drop the top bits
   (pre-existing; nothing uses them that wide today: the array's 34 to 42-bit sums never went through them).
3. **The group word's register slice** (`collect_acc/regslice_both_sums`; Vivado 2025.1, Default placement): its
   load drives 240 / 488 / 960 / 1,232 loads at 4 x 4 / 8 x 8 / 16 x 16 / the 16 x 16 unit (the feed slice 202 /
   400 / 792 / 1,042). It does not limit: at 16 x 16 it is not among the 20 worst paths (the 20th +0.343 ns; the
   worst +0.308 in the array's DSPs); at the unit it is the second group, **+0.428 ns** (the array's FIFO-valid
   register to the slice's 1,232 data enables), behind the collector's `adj` broadcast at +0.406; at 8 x 8 the
   **feed** slice limits (+0.311 ns, fanout 400); at 4 x 4 a B bank's read (+0.444); at the 8 x 8 unit a B bank's
   address (+0.480; the sums slice +0.562). Not narrowed. 32 x 32 (a 2,176-bit group word) is out of 2a's scope
   (the user, 2026-12-03: 2a covers the sizes in use, 4 x 4 to 16 x 16; Phase 1's one run, +0.307 ns, is the
   scaling record), so its slice is unmeasured: the first place to look if 32 x 32 is taken up.

### Implementation in 2a (Vivado 2025.1, out of context, 4 ns)

The sizes in use, at the credits as sized (8 at 8 x 8, 16 at 4 x 4, 4 at 16 x 16), Default placement (8 x 8: all four):

| build | WNS Default | other placements | LUT | FF | DSP | BRAM tiles | the array (LUT / FF) | worst path |
|---|---|---|---|---|---|---|---|---|
| engine 4 x 4, 128-bit | +0.331 | -- | 5,068 | 9,490 | 87 | 121.5 | 845 / 4,840 | a B bank's read into the feeder |
| engine 8 x 8, 256-bit | **+0.145** | Explore +0.145, Alt +0.490, Net +0.482 | 9,671 | 23,153 | 274 | 121.5 | 3,488 / 16,014 | the **feed** port's register slice (FSM state, fanout 400) |
| engine 16 x 16, 512-bit | +0.308 | -- | 21,131 | 67,780 | 1,042 | 125.0 | 12,226 / 56,327 | inside the array (a DSP's cascade) |
| unit 8 x 8 | +0.480 | -- | 14,042 | 33,362 | 289 | 166.0 | 4,260 / 19,966 | a B bank's address |
| unit 16 x 16 | +0.406 | -- | 28,239 | 90,179 | 1,065 | 173.5 | 14,833 / 70,389 | the collector's `adj` broadcast |

**A target missed, for the user**: the 8 x 8 engine's Default placement is +0.145 ns, 0.005 below the +0.15 target
(every placement is above +0.10). Its worst path is the feed port's register slice -- the limit Phase 1 named --
whose state register drives the 400 data enables of the 408-bit edge word; Phase 1's Default on the same RTL was
+0.408 and this phase's 4-credit run +0.311, so it is placement spread on that one net. Not changed. The options:
the joined `feed` port's register slice forward-only or none (the array registers its input), or the slice's state
replicated in implementation (`phys_opt_design -force_replication_on_nets`); or narrower edge words.

### Gates re-run on the final code (xsim / Vitis HLS 2025.1)

| gate | result |
|---|---|
| `tests/linalg/test_systolic_array_vectors.py` (`-m vitis` 5, `-m xsi` 7) | 12 pass |
| `tests/examples/test_systolic_scale.py` (`-m vitis` 3, `-m xsi` 2) | 5 pass |
| `tests/examples/test_systolic_fed.py` (`-m vitis` 3, `-m xsi` 3; the fed search at its exact ends) | 6 pass |
| `tests/examples/test_systolic.py` (`-m xsi` 4; `Pmax` > 1, a check) | 4 pass |
| `tests/linalg/test_foundation_csim.py` (`-m vitis`) | pass |
| `tests/examples/test_aoa_search_unit.py` (`-m vitis` 4, `-m xsi` 10) | 14 pass |
| `tests/examples/test_aoa_readers_c12.py`, the search unit (`-m xsi` 8) | 8 pass |
| `tests/examples/test_aoa_units_pool.py` (`-m vitis` 6, `-m xsi` 24) | 26 pass; **4 fail, pre-existing**: the check unit's `test_each_pool_job_saves_its_header_read` -- its pysim already saves the header read on `origin/main` (alone 333, the RTL's), so the test's "pysim keeps the ring's tails" is stale; the check unit is untouched here |
| `tests/examples/test_aoa_dut_real_xsi.py` (`-m xsi` 5) | 4 pass, `WANT_LAST` re-pinned; the strict xfail (the pool's departures) still xfails |
| the fast suite (`-m "not vitis and not xsi and not gem5 and not sionna"`) | 6,893 pass, 142 skip, 7 xfail, 2 xpass; 13 fail, none from this branch: 11 fail identically on `main` on this machine (`tests/mcp/test_init_project.py` 4, `test_retrieval_eval.py` 1, `tests/examples/test_dse_cg_run_agent.py` 3, `test_markov_figures.py` 2, `tests/build/test_xsi_workspace_copies.py` 1), the knowledge index's 3-second timing passes alone (the machine's load), and `test_no_example_imports` passes once the re-filed feeder records are committed (it reads the gained files from git) |

### Summary of Phase 2a (to paste into the cloud session)

Branch `lab/systolic-core`; record `plans/systolic_core_v2.md` (*Phase 2a*). Vitis HLS / Vivado / xsim 2025.1,
`xczu48dr-ffvg1517-2-e`, 4 ns. **Phase 2a done; stopped before 2b; no pull request.**

**What changed.** At `Pmax` 1 every `SystolicEngine` is the RTL array (`waveflow/build/rtl/systolic_array.v`) with
the HLS feeder (`EngineFeed`, task `systolic_engine_array_feed_task`) and collector (`EngineCollectAcc`) -- the
default, no option. `Pmax` > 1 keeps the HLS core, unchanged (the centre's 13 modules identical in resources and
latency). Retired: `no_store`, `systolic_drain`, `free_run`, `hls_rows` (`CORE_OPTIONS = {"hls_array": 16}`, the
C++ model of the array for C simulation). Module identities of every `Pmax`-1 engine and of every unit on one are
new (the array is a child); every other module's identity, `Pmax` > 1 engines included, is `main`'s (so their
calibration records stand); search-unit tops lose `_o1` (`aoa_srch_c12_<n>b[_a8]`, `..._r2_pool`).

**Constants that moved (old -> new):**

| constant | old | new |
|---|---|---|
| `examples/aoa_detect/units.ENGINE_FED_CYCLES` | {16: 1,715, 8: 3,980} | {16: 1,745, 8: 4,000} |
| `units.ENGINE_FED_OPT_CYCLES` | {no_store: {16: 1,717, 8: 3,982}, ...} | removed |
| `units.SearchUnit.LATE_CYCLES` | (1,16) 670, (1,8) 1,668, (4,16) 670, (4,8) 1,668, (2,16,2) 670, (2,8,2) 1,686, (4,16,2) 974, (4,8,2) 1,758 | 685, 1,678, 685, 1,678, 686, 1,679, 990, 1,768 |
| `units.FED_C12_EXTRA_CYCLES` | {1, 1, 1, 42} | unchanged |
| `search_unit.SEQ_TAIL_CYCLES` | {16: 282, 8: 254} | {16: 282, 8: 246} |
| `search_unit.SEQ_FIXED_CYCLES` | {16: 21, 8: 0} | unchanged |
| `search_unit.SEQ_C12_EXTRA_CYCLES` | (2,16) (3,6), (4,16) (3,6), (2,8) (0,3), (4,8) (24,20) | (-1,2), (-1,2), (0,1), (20,22) |
| `dse/space.SEARCH_UNIT_V4` | 16: 1,066 DSP / 88,150 LUT / 128,415 FF / 183 BRAM; 8: 291 / 27,888 / 43,326 / 173 | 16: 1,065 / 28,239 / 90,179 / 173.5; 8: 289 / 14,042 / 33,362 / 166 |
| `dse/oracle.search_engine_kw` (v4) | `{"engine": "fed:no_store"}` | `{"engine": "fed"}` |
| `dut_v4.OPTS`, `dut_rtl.OPTS`, `c12_costs` opts | `("no_store",)` | `()` |
| `dut_v4` record's `search_unit` | `"fed:no_store"` | `"fed"` |
| the array's credits (`array_protocol.credits`, new) | 4 | 16 at 4 x 4, 8 at 8 x 8, 4 at 16 x 16 / 32 x 32 |
| calibration records | `engine_core-725709b9, -bfe3696a, -c2782dd4, -eb8584fc, -f2ad9941` | `engine_feed-16fd2daa, -f4dd139f, -26718cd4, -c95f80a6` (2 + 1.00 steps, on the final code) |
| cost models (new) | -- | `systolic_engine_array_feed_task`, `systolic_engine_collect_acc_task`, `systolic_array` |

**Gates re-pinned:**

| gate | old | new |
|---|---|---|
| `tests/conftest.WANT_XSI_GATES` | 624 | 628 |
| `test_aoa_search_unit.WANT_ALONE` | {16: 2,033, 8: 4,554} | {16: 2,063, 8: 4,574} |
| `test_aoa_search_unit.LATE_WITHIN[8]` | 37 | 45 |
| `test_aoa_search_unit` pricing | {16: 1,715, 8: 3,980} | {16: 1,745, 8: 4,000} |
| `test_aoa_readers_c12.SEARCH_ALONE` | (2,16) 2,036, (2,8) 4,557, (4,16) 2,340, (4,8) 4,646 | 2,064, 4,575, 2,368, 4,664 |
| `test_aoa_readers_c12.SEARCH_LATE_WITHIN[(2,8)]` | 37 | 43 |
| `test_aoa_units_pool.RING_ALONE` (search) | as `SEARCH_ALONE` | as `SEARCH_ALONE` |
| `test_aoa_dut_v4.STUDY[5]` | (474, 3, 87, 383) | (476, 5, 91, 383) |
| `test_aoa_dut_real_xsi.WANT_LAST` | (305, 419,675) | (305, 419,705) |
| `test_systolic_fed.FED_SEARCH_ENDS` | [590, 1,136, 1,202, 1,748] | [604, 1,127, 1,170, 1,693] |
| `test_systolic_fed` the search back to back | in 600..1,200 (612) | 566 |
| `test_systolic_fed` the calibrated panel at 288 steps | r8c8_256 294, r16c16_512 293 | 290, 290 (the feeder) |
| `test_systolic_fed` the fed points' score | LUT/FF met | DSP/BRAM exact, FF 3.8 %, LUT 14.3 % (missed: the A loader at wide words) |
| `test_engine_resources` | 23 points | `p1` retired (the HLS core it measured) |
| new | -- | `test_systolic_array_vectors` (23), `test_wrapper_streams` (9), `test_systolic_scale` (rewritten) |

**For the cloud session to re-run** (their records are the `no_store` / HLS-core unit's): the v4 study (designs'
RTL runs, `dut_v4.py run`, and the study's caches with the constants above), `c12_costs.py` (now implementing the
unit with its array), and any record built from `search_impl.json` / `fed_impl.json` (whose `export_design` flow
now refuses a kernel with the array beside it: `engine_scale.py impl3` implements the units).

**Also in 2a, at the user's request (2026-12-03):** `AP_INT_MAX_W` set once (`waveflow/build/wf_apint.h`, first in
every flow: the generated top's new `prelude_includes`, the csim testbenches, the array's C++-model test); the array
words' lanes through the generated array utils (`LaneTraits`; C++ a lane at a time, Python `write_array` /
`read_array`; csynth identical to the hand-packed version); the group word's register slice measured and not
limiting (the unit's 16 x 16 second at +0.428 ns; not narrowed); **32 x 32 out of 2a** (Phase 1's run is the
scaling record).

**Open, for the user:** (1) the 8 x 8 engine's Default placement +0.145 ns, 0.005 under the +0.15 target, on the
feed port's register slice (Explore the same; Alt +0.490, Net +0.482; Phase 1's Default +0.408) -- a forward-only or no
register slice on the joined `feed` port, or the slice's state replicated, would address it (*Phase 2a fixes* 1: forward-only
is not available in Vitis 2025.1, none is worse; still open); (2) the fed points'
LUT score 14.3 % (the A loader at 256 / 512-bit words, fitted on the sweep's 64 / 128: a wide-word term would
refit it and move every `Pmax` > 1 prediction); (3) the A, B and C blocks' lane groups (`wf_lanes.h`, hand
packing, shared with `Pmax` > 1) not yet on the generated utils; (4) `waveflow.linalg.lanes.pack_groups` drops bits
for `W` > 32 (pre-existing, unused that wide; resolved, *Phase 2a fixes* 2); (5) the pool check unit's stale timing test
(above; resolved, *Phase 2a fixes* 3).

## Phase 2a fixes (2026-12-03)

The user's four fixes before merging, and their revision of the second.  Vitis HLS / Vivado / xsim 2025.1,
`xczu48dr-ffvg1517-2-e`, 4 ns.

### 1. The feed port's register slice: measured; Vitis's default kept

`HwModule.add_rtl_if(interface, register_mode=)` names a joined port's register slice (`#pragma HLS INTERFACE
axis port=<p> register_mode=<m>`; `composite_gen.ExtPort.register_mode`), and `systolic_engine.FEED_REGISTER_MODE`
the engine's `feed` port.

- **Forward-only is not on offer.** Vitis HLS 2025.1 deprecates it -- "WARNING: [HLS 207-5563] The register mode
  'forward' is deprecated, using the register option instead" -- and builds the two-way slice (`regslice_both`)
  anyway: the 8 x 8 engine implemented identical (+0.145 ns, 9,671 LUT, 23,153 FF).  So
  `HwModule.RTL_IF_REGISTER_MODES` is `both` and `off` only.
- **None (`off`).** The feeder task has no slice, and each command is 2 cycles shorter at RTL (the 8 x 8 search
  pair's ends [1,622, 3,143, 3,704, 5,225] against [1,624, 3,147, 3,710, 5,233]).  Default placement:

  | build | two-way slice (Vitis's default; 2a) | none (`off`) |
  |---|---|---|
  | engine 8 x 8, 256-bit | **+0.145** (9,671 LUT, 23,153 FF) | +0.066 (9,271, 22,327) |
  | unit 8 x 8 | **+0.480** (14,042, 33,362) | +0.143 (13,493, 32,266) |
  | unit 16 x 16 | **+0.406** (28,239, 90,179) | +0.284 (27,244, 88,084) |

  With no slice, the engine's and the 8 x 8 unit's worst path is the B bank's BRAM read (`..._memcore_U/ram_bram_0`)
  through 10 / 11 levels into the array's input register (`array/e_q0`) -- the slice was what registered it on the
  HLS side -- and the 16 x 16 unit's the feeder's tile counter (`ct`, fanout 136) into the B banks' BRAM addresses.
  Smaller (400 to 1,000 LUT, 800 to 2,100 FF less) and worse on all three.
- **Kept: Vitis's default** (`FEED_REGISTER_MODE = None`): the top renders as before, so every cycle, gate and
  calibration record stands.  The 8 x 8 engine stays at +0.145 ns, 0.005 under the +0.15 target.  **Open, for the
  user:** the slice's state replicated in implementation (`phys_opt_design -force_replication_on_nets` on its
  fanout-400 net), a forward register on the RTL side (a stage ahead of `systolic_array.v`'s `e_q0`; its cycles to
  measure), or narrower edge words.  The `register_mode` mechanism stays (tested with `off`), so the next
  experiment is a one-line change.

### 2. Lane groups through the array utils (the user's revision)

`waveflow.linalg.lanes.pack_groups` / `unpack_groups` are `waveflow.hw.arrayutils.write_array` / `read_array` of
`lanes.lane_elem(W)` -- the lane's complex element at `W` bits, a word of `L` lanes, the generated C++ utils' layout
-- so Python has one packing path; `array_protocol.pack_lanes` / `unpack_lanes` fold into them.  The first fix (each
part its own `W`-bit field, by hand) is gone.

The array utils had no vectorized path for an element wider than 64 bits: a lane of two 34- or 42-bit parts went
through the per-element serializer, 1,000 to 3,000 times slower than the hand shifts (5,000 groups of 8 at
`W` 34: 1.09 s against 0.4 ms).  Now an element wider than 64 bits declares its bits as fields of up to 64 bits
(`DataSchema._flat_fields` / `_field_bits_numpy` / `_from_field_bits_numpy`; `ComplexField`: its two parts, 33 to 64
bits each), and `DataArray` places each field's bits for every element at once, a lane a contiguous row
(`dataschema._fields_to_chunks` / `_chunks_to_fields`).  The narrow-lane path (`_lanes_to_chunks` /
`_chunks_to_lanes`, lanes up to 64 bits) is placed the same way, chunk-major, which took it from 0.75x to parity
with the hand shifts at 12 bits.

Before (the hand shifts) and after (the array utils), interleaved in one process, best of 25, `L` 16; pack / unpack:

| `W` | 50,000 groups | 64 groups (a pysim output) |
|---|---|---|
| 12 (24-bit lanes) | 13.7 -> 13.0 / 21.2 -> 20.3 ms | 0.103 -> 0.107 / 0.131 -> 0.115 ms |
| 16 (the parts' own bytes) | 16.6 -> 6.5 / 23.4 -> 10.0 ms | 0.098 -> 0.059 / 0.126 -> 0.053 ms |
| 34 (a lane over 64 bits) | 31.7 -> 21.5 / 35.9 -> 25.3 ms | 0.124 -> 0.159 / 0.153 -> 0.175 ms |
| 42 | 29.6 -> 21.4 / 37.6 -> 26.5 ms | 0.130 -> 0.164 / 0.157 -> 0.179 ms |

Words identical throughout; at 34 and 42 bits a small call pays about 0.03 ms of the utils' fixed cost (no
per-element work).  pysim unchanged: the fed workloads 0.0134 / 0.0200 s (tasks) on both trees, every cycle the
same.  Tests: `pack_groups` at `W` 12, 16, 34 and 42 gives the hand shifts' words (digests pinned from the old code)
and `write_array`'s, with no lane through the per-element serializer (`test_lanes`); `DataArray` of `ComplexField`
with 33- to 64-bit parts (signed, unsigned, fixed, `float64`), 1 to 16 lanes a word, spare bits and part-filled last
words: the per-element serializer's words and values bit for bit, and that serializer never runs
(`test_complex_array_words`).

### 3. The pool's check unit test

`test_aoa_units_pool.test_each_pool_job_saves_its_header_read`: pysim charges the check unit's measured tails
(`units.POOL_CHECK_SAVED_CYCLES`, the cloud session's v7 change), so for the check unit the test now expects pysim's
ends to be the RTL's (`PYSIM_CHARGES`); the search unit's pysim keeps the ring's tails, as before.  Re-run at RTL:
all 12 cases pass (the check unit's 4, which failed in 2a, and the search unit's 8; `test_aoa_units_pool` 30 of 30, xsim / Vitis HLS 2025.1).

### 4. pysim at the level of outputs

`SystolicEngine(pysim="tasks")` -- the default at `Pmax` 1 -- no longer builds the array's words.  `EngineFeed` hands
the array each output whole (`array_protocol.FeedOutput`, in two bursts as long as the edge words they stand for, so
the stream times them as it did the words); `TileModel` computes every tile's exact sums with one product an output
(a tile's sums are its `R x C` block of `X B`, `conj(B)` for the adjoint), groups them in the drain order by a
reshape, drains them at `ArrayModel`'s flags, times them with `exit_cycles`, and hands the collector `(G, 2, L)`
lane sums -- no word packed or unpacked.  The edge and group words stay for `array_gate`'s vectors.  Best of 7
(`run()` seconds; `main` is the HLS core):

| workload | `main` | 2a | now | now / `main` | end cycle |
|---|---|---|---|---|---|
| fed r8c8_256 | 0.0131 | 0.154 | 0.0137 | 1.05x | 9,804, unchanged |
| fed r16c16_512 | 0.0197 | 0.587 | 0.0202 | 1.03x | 10,526, unchanged |
| 200 searches back to back, 16 x 16 | 0.584 | 27.7 | 0.565 | 0.97x | 110,950, unchanged |

All exact against the golden; `pysim="flat"` unchanged (0.0076 / 0.0134 s).  Tests: `TileModel` drains what
`ArrayModel` does over random jobs at every shape (`test_systolic_array_vectors`); the fed workload exact with the
word packing out of reach (`test_systolic_fed`).

### Gates on the merged code (`origin/main` c269c714 merged)

| gate | on the merge (`66ece217`) | after the lanes rework (`078913e9`) |
|---|---|---|
| `tests/linalg/test_systolic_array_vectors.py` (`-m vitis` / `xsi`) | 12 pass | 12 pass |
| `tests/examples/test_systolic_scale.py` | 5 pass | 5 pass |
| `tests/examples/test_systolic_fed.py` (the fed search at its exact ends) | 6 pass | 6 pass |
| `tests/examples/test_systolic.py` (`Pmax` > 1) | 4 pass | 4 pass |
| `tests/linalg/test_foundation_csim.py` | 7 pass | -- |
| `tests/examples/test_aoa_search_unit.py` | 14 pass | -- |
| `tests/examples/test_aoa_readers_c12.py`, the search unit (12-bit lanes) | 8 pass | 8 pass |
| `tests/examples/test_aoa_units_pool.py` | **30 pass** (2a: 26, and 4 stale) | -- |
| `tests/examples/test_aoa_dut_real_xsi.py` | 4 pass, the strict xfail still xfails | -- |
| the fast suite | 6,910 pass, 142 skip, 8 xfail, 1 xpass; 12 fail | 7,021 pass, 142 skip, 7 xfail, 2 xpass; 12 fail |

None of the fast-suite failures is from this branch.  Eleven fail identically on a clean `origin/main` (c269c714) on
this machine: `tests/mcp/test_init_project.py` 4, `test_retrieval_eval.py::test_generated_code_is_excluded_by_default`,
`tests/examples/test_dse_cg_run_agent.py` 3, `test_markov_figures.py` 2, `tests/build/test_xsi_workspace_copies.py` 1, and
`test_usage_index.py::test_generated_files_are_excluded_from_usage_by_default` (it passed in the final run only because the
gates' build roots were linked into `examples/aoa_detect/`, and fails again without them).  The twelfth in the final run,
`test_knowledge_corpus.py::test_index_builds_in_under_three_seconds`, was those links too: the index walked them (3.06 s);
removed, it builds in 2.46 s (`main` 2.43 s) and passes.  The
xfail / xpass are the knowledge search's non-strict paraphrase cases, which moved with the merged docs.  After
the lanes rework only the gates whose stimulus goes through the changed packing were re-run (the array's
vectors, the engines, and the 12-bit-lane unit).

### Summary of the fixes (to paste into the cloud session)

Branch `lab/systolic-core`, pushed; record `plans/systolic_core_v2.md` (*Phase 2a fixes*).  Vitis HLS / Vivado / xsim
2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns.  `origin/main` merged (87ced6ae; its last change, PR #407, is the slide deck only,
merged after the gates ran on c269c714).  **The four fixes done; stopped; no pull
request.**

1. **The feed port's register slice** -- measured, Vitis's default kept.  New: `HwModule.add_rtl_if(...,
   register_mode=)` (`both` / `off`; the joined port's `#pragma HLS INTERFACE axis register_mode=`) and
   `systolic_engine.FEED_REGISTER_MODE` (`None`).  Forward-only is not available: Vitis HLS 2025.1 deprecates it
   (HLS 207-5563) and builds the two-way slice -- identical implementation.  None (`off`) is worse, Default
   placement: engine 8 x 8 +0.066 ns (+0.145 with the slice), unit 8 x 8 +0.143 (+0.480), unit 16 x 16 +0.284
   (+0.406); each command 2 cycles shorter; the B bank's BRAM read then reaches the array's input register
   unregistered.  So nothing moved: every cycle, gate and calibration record stands, and **the 8 x 8 engine stays
   at +0.145 ns** (open: replicate the slice's state in implementation, a forward register on the RTL side, or
   narrower edge words).
2. **`lanes.pack_groups` / `unpack_groups` are `write_array` / `read_array`** of `lanes.lane_elem(W)`;
   `array_protocol.pack_lanes` / `unpack_lanes` folded into them.  The array utils gained a vectorized path for
   elements wider than 64 bits (`DataSchema._flat_fields` / `_field_bits_numpy` / `_from_field_bits_numpy`;
   `ComplexField` with 33- to 64-bit parts), without which `W` 34 / 42 went element by element (1,000-3,000x
   slower); the narrow-lane path is placed chunk-major too.  Words identical (digests of the old code's output
   pinned at `W` 12, 16, 34, 42); before -> after, 50,000 groups of 16, pack / unpack: W 12 13.7 -> 13.0 / 21.2 ->
   20.3 ms, W 16 16.6 -> 6.5 / 23.4 -> 10.0, W 34 31.7 -> 21.5 / 35.9 -> 25.3, W 42 29.6 -> 21.4 / 37.6 -> 26.5;
   at 64 groups W 34 / 42 cost 0.03 ms more a call, W 12 / 16 the same or less.
3. **`test_aoa_units_pool.test_each_pool_job_saves_its_header_read`** expects the check unit's pysim to charge
   `units.POOL_CHECK_SAVED_CYCLES` (`PYSIM_CHARGES`): all 12 cases pass at RTL; the pool's file 30 of 30.
4. **pysim of the new core** at the level of outputs (`array_protocol.FeedOutput`, `feed_burst`, `TileModel`; the
   edge and group words only in `array_gate`).  `run()` seconds, best of 7, `main` -> 2a -> now: fed r8c8_256
   0.0131 -> 0.154 -> 0.0137 (1.05x main); fed r16c16_512 0.0197 -> 0.587 -> 0.0202 (1.03x); 200 searches back to
   back at 16 x 16 0.584 -> 27.7 -> 0.565 (0.97x).  End cycles unchanged (9,804; 10,526; 110,950), all exact;
   `flat` unchanged.

**Constants and gates moved by the fixes: none.**  New tests: `test_systolic_array_vectors` (`TileModel` against
`ArrayModel` at every shape), `test_systolic_fed::test_pysim_builds_no_word_of_the_array`,
`test_wrapper_streams::test_a_joined_stream_can_name_its_ports_register_slice`,
`test_lanes::test_the_groups_are_the_array_utils_words_as_before`, `test_complex_array_words::test_wide_elements_move_as_fields`.
Gates: all pass (table above); the fast suite's failures are this machine's, not the branch's (they fail on `main` here).
