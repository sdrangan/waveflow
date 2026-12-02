# The systolic core, v2: local control, timing flat in the array's size

Started 2026-12-02 (the lab, branch `lab/systolic-core` from `origin/main` a65aa302). The user's priority:
make Waveflow's systolic core solid -- closing 4 ns reliably at 16 x 16 and scaling -- as core
infrastructure, even if every downstream result is re-run. The brief: `plans/prompts/systolic_core.txt`.
Every number here is Vitis HLS / Vivado / xsim **2025.1**, `xczu48dr-ffvg1517-2-e`, 4 ns (250 MHz),
unless it says otherwise.

**Status: Phase 1 in progress** (candidates built and measured; no default changed). Phase 2 waits for
the user's choice.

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
* The systolic unit (`engine_scale units --opts rtl`, its five scenarios): see the tables (in progress).

## Results (in progress)

(Filled in as the runs finish.)
