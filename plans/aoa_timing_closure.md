# Timing closure of the paper's pool at 4 ns (aoa_detect, C = 12)

Started 2026-12-01 (the lab, branch `lab/aoa-timing` from `lab/aoa-site-v8` 6b1b96ff). Vivado **2025.1**
(build 6140274) on the lab machine (8 cores, 31 GB), `xczu48dr-ffvg1517-2-e`, out of context, 4 ns. Every number
below is Vivado 2025.1 unless it says otherwise.

## The goal

The whole DUT of the paper's pool design closing 4 ns, without changing the design's cycles. That design is
the pool with catch-up at R = 2, 2 banks of 512, A = 16, one search unit and one check unit (`dut_impl --which 0`,
`dut_rtl.SIX_RUNS[0]`, `poolcu_2b_a16_1s1c_r2_s1_b1000`). Only tool settings are in scope. Any HLS or design
change is a stop: report it and wait for the user.

The starting point (`plans/aoa_buffer_pool.md`, *Model v8 at RTL ...*, step 5, record
`examples/aoa_detect/dut_impl.json`): WNS **-0.419 ns**, WHS +0.021 ns, the worst path inside the 16 x 16 search
unit's systolic core, a core that closes alone at +0.044 ns (step 4). LUT / FF 16-17% over the resource model,
DSP / block RAM 5%.

`dut_impl.py`'s `--which` index is **0 the paper's pool, 1 the paper's ring at R = 4, 2 the pool with two search
units** (`dut_impl.designs()`). The brief named the last two the other way round; this record uses the code's
indices.

## The tool

`examples/aoa_detect/dut_timing.py`: the same sources and synthesis as `dut_impl.py` (its new `prepare`, a
refactor that changes nothing it does), with the tool's settings exposed. Those are the synthesis options, each
implementation command's options, a post-route `phys_opt_design`, and TCL sourced before `opt_design` or
`place_design` (a pblock, a net property, another period). The checkpoint after synthesis is reused by later runs.
Each run writes `routed.dcp` and a diagnosis:

- `timing_impl.rpt` (`report_timing_summary`, 20 paths);
- `worst20.tsv` / `worst20.rpt` (the 20 worst setup paths: logic levels, logic and route delay, the largest
  fanout on the path, the BUFG / DSP / block-RAM cells it crosses, the start and end clock regions);
- `da_timing.rpt`, `da_congestion.rpt` (after routing) and `da_congestion_placed.rpt` (after placement);
- `failnets.tsv` (every failing endpoint grouped by the net into it);
- `hfn.rpt`, `clock_util.rpt`;
- `regions.tsv` (each instance's sites by clock region).

The diagnosis files of the runs that matter are kept in `examples/aoa_detect/timing_diag/<tag>/`. Each run's record is
`examples/aoa_detect/logs/dut_timing/<design>__<tag>.json` (not committed), collected into
`examples/aoa_detect/dut_timing.json` by `dut_timing report`. The runs are in `/tmp/claude-1000/wf/timing/<tag>/`.
Peak memory is the resident total of Vivado's process tree, sampled every 5 s.

## 0. The pool with two search units at default settings: it closes

The previous session's run (`dut_impl run --which 2`, default flow, started before this session) finished at
00:33: **WNS +0.050 ns, WHS +0.010 ns, 0 failing endpoints of 1,137,738** (Vivado 2025.1). It took 4,285 s in
all: synthesis 16.5 min, `opt_design` 3.6, `place_design` 25.8, `phys_opt_design` 1.1, `route_design` 18.8.
The peak was 12.9 GB in Vivado's own process. It is 196,441 LUT, 283,713 FF, 2,258 DSP, block RAM 510.5 (RAMB36
units). Its worst path has the same shape as the paper's pool's failing one: a search unit's systolic core,
`ap_loop_exit_ready_pp0_iter6_reg` -> LUT -> LUT -> **BUFGCE** -> the CE of `bx_i_152_fu_7796_reg` (fanout
1,897), 3.84 ns of which 92% is route. `opt_design` put the same two BUFGs into each search unit as in the
paper's pool. **The larger design closes with the same structure the smaller one fails with.** The core's
high-fanout enables are a knife edge of a few hundred picoseconds, and which side a run lands on is placement.

### The resource model against Vivado: a fixed part left out

`dut_impl report --which 0 2` (record `examples/aoa_detect/dut_impl.json`; Vivado 2025.1):

| design | LUT | FF | DSP | block RAM (RAMB36) |
|---|---|---|---|---|
| pool, R = 2, one search unit | 108,386 / 93,712 = **x1.157** | 155,364 / 133,162 = **x1.167** | 1,192 / 1,132 = x1.053 | 327.5 / 311.5 = x1.051 |
| pool, R = 2, two search units | 196,441 / 182,993 = **x1.073** | 283,713 / 262,301 = **x1.082** | 2,258 / 2,198 = x1.027 | 510.5 / 494.5 = x1.032 |

The excess is about the same in both, +14.7K / +13.4K LUT, +22.2K / +21.4K FF, +60 DSP, +16 RAMB36, so the
second search unit is priced about right: it added 87.3K LUT against the model's 89.3K. What the model leaves out is a fixed part.
`dse.space.resources` prices the search units, the check units and the crossbar (and the ring's block RAM).
Not priced, from the implemented instances of the paper's pool:

| block | LUT | FF | DSP | BRAM_18K |
|---|---|---|---|---|
| the capture's logic (`u_cap`, its MM front, order FIFO, register bank, the two port pipes) | 11,951 | 14,078 | **64** | (its 228 are the ring, priced) |
| the controller (`u_ctl`; 1,815 / 2,074 with two search units) | 1,343 | 1,483 | 0 | 1 |
| the memory read and write streams (`u_rd`, `u_wr`) | 3,617 | 6,919 | 0 | 15 |
| the six glue FIFOs | 466 | 114 | 0 | 0 |

Their 64 DSPs are the capture's and account for the DSP excess. For the user: `dse/` is not touched here.

## 1. Diagnosis of the paper's pool at 4 ns

The failing run (`dut_impl`, 2026-12-01 23:21) kept no checkpoint, so it was run again with `dut_timing run
--which 0 --tag base`: the default flow (`synth_design`, `opt_design`, `place_design`, `phys_opt_design`,
`route_design`, no directives), with `post_synth.dcp` and `routed.dcp` kept. **It reproduced the failing run exactly:
WNS -0.419 ns, TNS -2,567.53 ns, 14,800 failing endpoints of 613,374, WHS +0.021 ns.** The run took 2,672 s of
wall time: synthesis about 14 min, `opt_design` 119 s, `place_design` 757, `phys_opt_design` 93, `route_design` 697,
the diagnosis 92. The peak was 14.8 GB for Vivado's process tree (Vivado itself 9.4 GB; the rest is synthesis's
helper processes), with nothing else running.

**Every failing endpoint is inside the search unit** (`u_srch0_sub/u_srch0`). Grouped by the net into them
(`failnets.tsv`):

| net into the endpoints | endpoints | worst slack |
|---|---|---|
| `systolic_engine_core_task_U0/sh_i_166_fu_39480` (a clock enable, through a **BUFGCE**, fanout 26,358) | 13,104 | **-0.419** |
| `systolic_engine_core_task_U0/sh_i_152_fu_38920` (another clock enable) | 1,609 | -0.211 |
| about 50 nets of one endpoint each: the core's accumulator registers (`acc_r_80`, `sh_r_*`), the store task's word register (`cur_fu_180`), a block-RAM address of `eng_b_6`, a DSP's CEB2 | 87 | -0.242 and smaller |

**The 20 worst setup paths** (`worst20.tsv`, `worst20.rpt`) are all on the first net. They run from
`ap_enable_reg_pp0_iter5_reg` (the STEP pipeline's stage-5 valid) to the CE of the core's shift registers
`sh_i_20/36/4/52_fu_*_reg[*]`, all at -0.418 / -0.419 ns:

- **4 logic levels** (LUT2, LUT6, LUT2, BUFGCE); data path 4.316 ns, **logic 0.244 ns (6%), route 4.072 ns (94%)**.
- **Fanout**: the register's Q 31, then the first LUT's output **1,006**, then 2, 1, and the BUFGCE's output
  **26,358**.
- **Clock regions**: from X3Y4 to X0Y6, and the path goes down to the BUFGCE in X4Y2 on the way. The worst
  path's route: 1.354 ns from the last LUT (SLICE_X77Y240, X3Y4) to the buffer (BUFGCE_X0Y71, X4Y2), 1.873 ns from
  the buffer to the load (SLICE_X19Y369, X0Y6), 0.692 ns on the 1,006-fanout net.
- **No DSP or block-RAM cascade** on any of them; skew -0.009 ns; not an SSI part.

**The next failing paths** (the other ~50, `base_other.tsv`) are 0 to 2 logic levels with 3.4 to 4.0 ns of route
(over 90%). Two kinds:

- registers of moderate fanout into the systolic core, e.g. `ap_enable_reg_pp0_iter6_reg` (fanout 167,
  X3Y5 -> X2Y6) into `acc_r_80_fu_532_reg[*]/D`, -0.242;
- the store task's `icmp_ln166_reg_954_reg[0]` (fanout 769, X1Y6 -> X2Y6) into `cur_fu_180_reg[*]`, -0.194.

They end in the same place, X2Y6.

**The global buffers** (`clock_util.rpt`). `opt_design` inserted two before placement because they are over its
fanout threshold (`[Opt 31-129] Inserted BUFG to drive high-fanout reset|set|enable net`). They are this net
(26,358 loads, the BUFG and its clock root in **X4Y2**) and a DSP-reset / state net (66,372 loads, in **X4Y3**).
`place_design`'s timing-driven BUFG insertion added eight more (1,540 to 10,051 loads each), **all in X4Y5**, and
skipped eight others "due to possible timing degradation". On this part every BUFGCE is in the X4 column (28
a clock region), and X5 has four HDIO buffers in some regions. So the two buffers placed before placement sit at the
bottom edge of what the design uses: two rows below the worst net's driver and up to four rows below its loads.
The eight the placer inserted sit in the middle of theirs.

**The placement** (`regions.tsv`): the design uses only clock-region rows Y3 to Y7, and rows Y0 to Y2 are
empty. The search unit (87.5K LUT, 128K FF, 1,066 DSP) is spread over **25 clock regions**, X0 to X5 by Y3 to Y7.
The rest of the DUT is in X3 to X5, Y5 to Y7.

**Congestion** (`da_congestion_placed.rpt`, `da_congestion.rpt`): at most **level 5**. After placement there are two
short-congestion windows (East and West), and the router's initial estimate has one long-congestion window (South)
of 32 x 32 tiles. All three are in the systolic core around CLE X23-X43 / Y322-Y408 (clock regions X1-X2, Y5-Y6),
where the DSPs are 85-96% used. That is where the second kind of failing path ends.

**The kind of failure: fanout, made worse by the spread, not logic depth.** The worst 13,104 endpoints are
one very-high-fanout clock enable whose BUFGCE `opt_design` inserted before anything was placed, and which the placer
then left at the bottom of the region it serves: 3.2 ns of the 4.3 is the two hops through that buffer. The second
group is the same mechanism at lower fanout: registers driving hundreds of loads across clock regions into a
level-5 congested part of the core. It is not a long logic path (at most 4 LUT levels, logic 6% of the delay),
not a block-RAM or DSP cascade, and not a clock-region or SLR crossing of a cascade.

The pool with two search units (section 0) closes at +0.050 with the same two buffers inserted the same way in
each unit. That fits the diagnosis: a few hundred picoseconds of route at the buffers, which way it falls is
placement. **What it points to, tool-only:**

1. not letting `opt_design` place the buffer blind (`opt_design` without `-bufg_opt`), so that the placer's
   timing-driven insertion (or its very-high-fanout replication) handles the net;
2. placement effort that weighs these nets (directives; `phys_opt_design`'s fanout optimization);
3. a tighter search unit (a pblock), so that every enable spans fewer clock regions;
4. if needed, the buffer's clock region pinned (`CLOCK_REGION` on the BUFGCE, or `USER_CLOCK_ROOT` on its net).

## 2. Tool-only fixes, one run at a time

All from `base`'s `post_synth.dcp` unless the run says otherwise, so they differ only in implementation; Vivado 2025.1.

| run (tag) | settings | WNS / TNS (failing endpoints) | WHS | worst path | wall / peak |
|---|---|---|---|---|---|
| `base` | default | -0.419 / -2,567.5 (14,800) | +0.021 | `sh_i_166` CE through the BUFGCE in X4Y2 | 2,672 s / 14.8 GB |
| **`nobufg`** | **`opt_design -retarget -propconst -sweep -shift_register_opt`** (the default's logic optimizations without `-bufg_opt`, and so also without the BRAM power optimization); the rest default | **+0.034 / 0 (0)** | **+0.020** | `ap_loop_init_int_reg` (fanout 869) -> a DSP's `B[7]`, 2 levels, 0.317 logic + 3.378 route, all in X2Y3 | 2,116 s (impl 1,893: opt 32, place 902, phys_opt 79, route 867) / 7.8 GB |

### `nobufg` closes 4 ns

**WNS +0.034 ns, TNS 0, WHS +0.020 ns, THS 0, 0 failing endpoints of 613,300** (Vivado 2025.1, 2026-12-02 01:53,
nothing else running). **One command's options changed, and they change two things.** `opt_design` was given
`-retarget -propconst -sweep -shift_register_opt`. Given explicit options it runs only those, so against the
default it skips (1) the **BUFG insertion** (`-bufg_opt`), the target, and (2) the **BRAM power optimization**.
In `base` the latter ran as the *Power Optimization Task*, which gated 178 block-RAM ports and added gating to 25
more. It changes block-RAM power, not function or cycles. Which of the two did it is separated by a later run
(`nobufg_bpo`, the same with `-bram_power_opt` added). The design's cycles are untouched: it is the same
synthesized netlist (`base`'s `post_synth.dcp`). Resources: 108,186 LUT, 155,301 FF, 1,192 DSP, 274 RAMB36 + 107
RAMB18. That is 200 LUT and 63 FF fewer than `base`: the power-gating logic not added, and different replication.

What changed, from the log and `clock_util.rpt` (`examples/aoa_detect/timing_diag/nobufg/`):

- With nothing buffered before placement, `place_design`'s timing-driven BUFG insertion looked at 21 candidate
  nets. It **buffered 7** and **skipped 14 "due to possible timing degradation"**. The skipped include the
  26,358-load enable that failed in `base` (`ap_CS_fsm_reg[9]_10[0]`) and the other search-unit enables. They
  were left in the fabric, and its very-high-fanout optimization replicated their drivers (15 cells on 2 nets).
- The 57K-load DSP reset / state net that `opt_design` had buffered in X4Y3 was buffered by the placer in
  **X4Y4**, in the middle of its loads (19 load clock regions).
- The placement is different altogether. The search unit now occupies rows Y1 to Y4, 31 clock regions, mostly
  X0-X3. Congestion is a little higher, at most level 6 (an East short window and a North long window), and timing
  closes anyway.
- The worst path is no longer an enable. It is the STEP pipeline's `ap_loop_init_int_reg` (fanout 869) into a
  DSP's B input, 2 levels, 3.4 ns of route inside one clock region (X2Y3): the same moderate-fanout kind as `base`'s
  second group, now at +0.034.

**The margin is small (+0.034 ns)** and the closure depends on placement. The design that fails is a knife
edge too, and the pool with two search units closed at +0.050 by default. So the same settings are checked
next on the other two designs before anything is called robust.

### `nobufg_bpo`: the BRAM power optimization put back, and it fails again

`opt_design -retarget -propconst -sweep -shift_register_opt -bram_power_opt`, the rest as `nobufg` (2026-12-02
04:47; 2,106 s, peak 8.2 GB): **WNS -0.119 ns, TNS -16.665 ns, 458 failing endpoints, WHS +0.012 ns**. 108,200 LUT,
155,293 FF. The placer again buffered 5 of 20 candidate nets and skipped 15 for timing. The failures are the core's
control fanout once more: `p_196_in` (fanout 3,818, one level, 95% route, X1Y4 -> X1Y2) into the CE of
`ar_158_reg`, -0.119; the placer-buffered `v_1_reg_133887[41]_i_1` (49 endpoints, -0.106); and single endpoints on
the step loop's state outputs (`acc_r_*_out_o`, `sh_r_*_out_o`, `sh_i_*_out_o`). Diagnosis in
`examples/aoa_detect/timing_diag/nobufg_bpo/`.

**So `nobufg`'s closure cannot be credited to skipping the BUFG insertion.** Putting back only the BRAM power
gating moved the same design from +0.034 to -0.119. That gating is a few hundred LUTs on block-RAM enables, far
from the core. Three implementations of one synthesized netlist now span -0.419 / +0.034 / -0.119, all failing or
passing on the same kind of path. **`nobufg` closes 4 ns, as a run; it is not a setting that makes the design
close.**

| run (tag) | settings | WNS / TNS (failing endpoints) | WHS | worst path | wall / peak |
|---|---|---|---|---|---|
| `nobufg_bpo` | `nobufg` + `-bram_power_opt` | -0.119 / -16.7 (458) | +0.012 | `p_196_in` (fanout 3,818) -> CE of `ar_158_reg`, 1 level, 95% route | 2,106 s / 8.2 GB |
| `explore` | default `opt_design`; `place_design -directive Explore`, `phys_opt_design -directive AggressiveExplore`, `route_design -directive Explore`, post-route `phys_opt_design -directive AggressiveExplore` | -0.039 / -1.99 (63) | +0.021 | `sh_i_166` again: `and_ln561_2_reg_..._iter6_reg` -> CE of `sh_i_4_fu_3300_reg`, through the BUFGCE in X4Y2, 3 levels, 95% route | 2,504 s (opt 107, place 730, phys_opt 545, route 808, post-route 111) / 8.0 GB |
| **`explore_nobufg`** | **`opt_design -retarget -propconst -sweep -shift_register_opt -bram_power_opt`** (the default without `-bufg_opt` only) and `explore`'s directives | **+0.012 / 0 (0)** | **+0.012** | the store task's `eng_out_U/full_n_reg` (fanout 395) -> CE of `select_ln172_reg`, 1 level, 94% route | 2,214 s (opt 116, place 872, phys_opt 33, route 976, post-route 18) / 8.1 GB |
| **`explore_pin`** | default `opt_design` (BUFG insertion and all); `timing_tcl/pin_handoff_bufg.tcl` before `place_design` (the hand-off enable's BUFGCE kept in X4Y5); `explore`'s directives | **+0.022 / 0 (0)** | **+0.019** | the core's `kk_fu_9118_reg[2]` (fanout 107) -> `eng_b_9`'s block RAM `CASDOMUXB`, 3 levels, 0.392 logic + 3.464 route | 2,197 s (opt 106, place 776, phys_opt 34, route 1,058, post-route 18) / 7.7 GB |

### `explore`: the directive set nearly closes, and what is left is the one misplaced buffer

The user's first set of tool fixes, on `base`'s netlist (2026-12-02 05:37): **WNS -0.039 ns, TNS -1.989 ns, 63
failing endpoints, WHS +0.021 ns**. 108,641 LUT, 155,458 FF. Where the time went, from the log:

| after | WNS |
|---|---|
| `place_design -directive Explore` | -0.620 (estimated) |
| `phys_opt_design -directive AggressiveExplore` | -0.063 |
| `route_design -directive Explore` | -0.040 |
| post-route `phys_opt_design -directive AggressiveExplore` | -0.039 |

`phys_opt_design`'s aggressive mode did nearly all of it, in 545 s against the default's 93.

**All 63 failing endpoints are the original culprit**: the 26,358-load enable `sh_i_166_fu_39480`, driven
through `opt_design`'s BUFGCE. **The global buffers are placed exactly as in `base`**: BUFGCE_X0Y71 in X4Y2 for this
net, BUFGCE_X0Y72 in X4Y3 for the 66K-load net, the placer's eight in X4Y5 (`timing_diag/explore/global_clocks.txt`).
So the buffers `opt_design` inserts are placed early and identically whatever the placement effort, and with
`Explore` the only thing still failing is the route through the one in X4Y2. The worst path is from SLICE in X3Y4 to
X0Y6, its 26,358-fanout net, 3 levels, 3.727 ns of route of 3.936.

### `explore_nobufg` closes 4 ns as well: the directive set and no `opt_design` buffer

`opt_design` without the BUFG insertion only (`-bram_power_opt` kept, so this differs from the default in that
alone), then `explore`'s directives (2026-12-02 06:14): **WNS +0.012 ns, TNS 0, WHS +0.012 ns, THS 0, 0 failing
endpoints**. 108,200 LUT, 155,293 FF (the netlist after `opt_design` is `nobufg_bpo`'s, which failed at -0.119 with
the default directives). The placer buffered 5 of 20 candidate nets (`Place 46-56`), all in X4Y5 and X4Y6; the
26,358-load enable stayed in the fabric. After placement the estimate was +0.176, so `phys_opt_design
-directive AggressiveExplore` had nothing to do (33 s). The router brought it to +0.012 (its intermediate
summaries -0.063, -0.040, +0.012), and the post-route `phys_opt_design` changed nothing (18 s). The worst path is
the search unit's store task: `eng_out_U/full_n_reg` (a FIFO's full flag, fanout 395) into the CE of
`select_ln172_reg_1009_reg`, one LUT, 3.66 ns of route (94%), X2Y6 -> X3Y5. Diagnosis in
`examples/aoa_detect/timing_diag/explore_nobufg/`.

Two settings now close the paper's pool, both by a few tens of picoseconds: `nobufg` (+0.034) and `explore_nobufg`
(+0.012). The next run keeps `opt_design` entirely default and pins only the one buffer that is all `explore`
still fails on (`timing_tcl/pin_handoff_bufg.tcl`: that BUFGCE in X4Y5).

### `explore_pin` closes 4 ns: the default flow, the directive set, and one buffer kept in place

Everything as `explore` (default `opt_design`, so its BUFG insertion and BRAM power optimization run), plus one
placement constraint before `place_design`: `timing_tcl/pin_handoff_bufg.tcl` sets `CLOCK_REGION X4Y5` on the
BUFGCE that `opt_design` puts on the search unit's 26,358-load hand-off enable (it pinned that one and left the
other opt_design buffer, on the DSP reset / state net, alone: `timing_diag/explore_pin/pinned.txt`). 2026-12-02
06:51: **WNS +0.022 ns, TNS 0, WHS +0.019 ns, THS 0, 0 failing endpoints**. 108,198 LUT, 155,959 FF.

- The buffer is at BUFGCE_X0Y140 in X4Y5, its clock root X4Y5. Its 26,358 loads no longer appear among the 20 worst
  paths. The 67K-load net's buffer is in X4Y3 as before. The placer's own five are in X4Y5 / X4Y6.
- After placement the estimate was +0.165, and routing brought it to +0.022 (`phys_opt_design` 34 s, the
  post-route one 18 s: nothing left to fix).
- The worst path is now the core's tile-step counter `kk_fu_9118_reg[2]` (fanout 107) into the cascade-mux
  select (`CASDOMUXB`) of the B bank `eng_b_9`'s block RAM: 3 levels, 90% route, X2Y6 -> X2Y5. The first
  block-RAM cascade to show up; the bank's cascade is the synthesis default (`max_bram_cascade_height` not set).

**Three settings close the paper's pool at 4 ns, each by a few tens of picoseconds**: `nobufg` +0.034,
`explore_nobufg` +0.012, `explore_pin` +0.022. In the three, the estimate after placement was +0.165 to +0.176
(where reported) and routing took all but 0.01 to 0.03 of it. `explore_pin` is the one closest to the default
flow: one placement constraint on one buffer, and the directives the user listed. So it is the setting checked on the
other two designs (section 3).

## 3. The same settings on the other two designs

Vivado 2025.1, one at a time. Each design was synthesized once (in its `nobufg` run, the same synthesis as
`base`'s) and later runs reuse that `post_synth.dcp`.

### 3a. `nobufg`'s settings (the first to close the paper's pool)

#### The ring at R = 4 (`--which 1`, `ringcu_2b_a16_1s1c_r4_c16_s1_b1000`): does not close, and not in the search unit

**WNS -0.164 ns, TNS -2.266 ns, 23 failing endpoints of 633,110, WHS +0.024 ns** (2026-12-02 02:41; 2,833 s wall,
implementation 1,850 s: opt 35, place 880, phys_opt 83, route 838; peak 14.9 GB with synthesis). 109,358 LUT,
158,159 FF, 1,192 DSP, 402 RAMB36 + 108 RAMB18. Diagnosis in `examples/aoa_detect/timing_diag/nobufg_ring/`.

- **The search unit closes**: none of the 23 endpoints is in it.
- **21 of the 23 are the ring capture's sample arithmetic**:
  `u_cap/.../grp_samples_2x512_12_256_4_axis_Pipeline_samples_fu_114/e_3_reg_3932_reg[*]` and `e_1_reg_3927_reg[*]`,
  from `add_ln140_*_reg`. That is **13 logic levels (8 CARRY8, 4 LUT3, 1 LUT5)**, logic 1.18 ns (28%), route 2.97 ns
  (72%), fanout at most 3. The other two endpoints are a block RAM of the ring memory at -0.012.
- **The kind: a long logic path, made worse by the spread.** The adder chain is laid out across 33 slice columns
  (SLICE_X50 to X83, clock region X2Y5 to X4Y5). One hop between its fourth and fifth adders is 0.785 ns. The
  capture's logic spreads over 13 clock regions, beside its ring memory (402 RAMB36 here against 274 in the pool).
- The same path family (`add_ln115 -> e_3`, 12 levels) closed when the ring's capture was implemented alone at
  R = 4: +0.091 ns (`capture_impl.json`, `c12_2b_r4`, default flow). In the whole DUT it is -0.164.
- `opt_design`'s BUFG insertion has nothing to do with this path, so `nobufg` neither causes nor fixes it. What
  the default flow does on the whole ring was not run.

**The ring, post-route optimization** (`nobufg_ppo`: `--routed-from nobufg`, `phys_opt_design -directive
AggressiveExplore` on the routed checkpoint, so the same placement; 2026-12-02 04:55, 465 s, 7.2 GB): **WNS -0.142
ns, TNS -1.980 ns, the same 23 endpoints, WHS +0.024**. It shaved 0.022 ns off the adder chain (`e_3_reg[35]`
still worst, 13 levels) and fixed nothing. A post-route optimizer cannot shorten a chain laid out across two clock
regions; that needs the placement (a pblock on the capture) or the logic (synthesis retiming) to change.

#### The pool with two search units (`--which 2`, `poolcu_2b_a16_2s1c_r2_s1_b1000`): closes by default, fails with `nobufg`

**WNS -0.268 ns, TNS -499.68 ns, 6,793 failing endpoints of 1,137,113, WHS +0.019 ns** (2026-12-02 04:11; 5,399 s
wall, implementation 4,003 s: opt 64, place 1,732, phys_opt 67, route 2,106; peak 15.6 GB with synthesis).
196,432 LUT, 283,664 FF, 2,258 DSP, 420 RAMB36 + 181 RAMB18. Diagnosis in
`examples/aoa_detect/timing_diag/nobufg_2s/`.

**The same design closed with the default flow** (section 0: +0.050 ns). So skipping `opt_design`'s BUFG
insertion is not a fix in general: it moves the paper's pool from -0.419 to +0.034 and this one from +0.050 to
-0.268. The failures are the search units' control fanout again, spread over many nets in **both** units: 3,097
endpoints in `u_srch0`, 3,424 in `u_srch1`, 272 elsewhere. By endpoints:

- enables that the placer's own insertion did buffer (`ap_CS_fsm_reg[9]_10[0]_bufg_place`, 563 endpoints, -0.219;
  `ap_CS_fsm_reg[0]_bufg_place`, 540, -0.229);
- enables left in the fabric (`v_1_reg_133887[41]_i_1`, 648, -0.213; `ax_i_100_fu_10018`, 549, -0.229;
  `sh_i_166_fu_39480`, the paper's pool's culprit, 420, -0.213; `ac_on_load_reg_589850`, 333, -0.252);
- the STEP pipeline's `ap_start_reg` (fanout 999) into DSP `B` inputs, the worst at -0.268, 2 levels, route 94%.

**What this says about the failure**: with one search unit or two, at 4 ns the systolic core's control nets (stage
enables and valids of fanout in the hundreds to tens of thousands) leave a margin of a few hundred picoseconds
either way, and **the placement, not any one setting, decides which side a run lands on.** The core alone was
+0.044 (step 4). Across the five whole-DUT runs so far the worst slack ranges from -0.419 to +0.050, and every
time the worst paths are of this one kind (or, in the ring, the capture's adder chain).

### 3b. `explore_pin`'s settings (the closest to the default flow that closes the paper's pool)

From each design's `nobufg` synthesis (`--synth-from nobufg`), with `explore_pin`'s implementation: default
`opt_design`, `timing_tcl/pin_handoff_bufg.tcl`, `place_design -directive Explore`, `phys_opt_design -directive
AggressiveExplore`, `route_design -directive Explore`, post-route `phys_opt_design -directive AggressiveExplore`.

#### The ring at R = 4: -0.077 ns, closer, and failing on both of its problems

**WNS -0.077 ns, TNS -23.636 ns, 851 failing endpoints, WHS +0.019 ns** (2026-12-02 07:40; 2,873 s: opt 138, place
783, phys_opt 688, route 860, post-route 195; 8.1 GB). 109,685 LUT, 156,959 FF, 1,192 DSP, 402 RAMB36 + 108 RAMB18.
After placement -0.644; `phys_opt_design` brought it to -0.012, and routing undid some of it. Diagnosis in
`examples/aoa_detect/timing_diag/explore_pin_ring/`.

- **810 endpoints on the search unit's hand-off enable** (`acc_r_8_fu_2440`, through the pinned BUFGCE, now
  in X4Y5): -0.077 ns, 3 levels, 94% route, from X3Y4 to **X1Y0**. In this placement the search unit occupies
  rows **Y0 to Y5** (27 clock regions), so X4Y5 is at its top edge: the mirror image of `base`, whose buffer was at
  the bottom edge of rows Y3 to Y7. **The pin is right only where the unit happens to be placed**, and the ring's
  unit went lower.
- **41 endpoints in the capture**: the adder chain `e_1` / `e_3` (13 levels) at -0.076 and better, and the ring
  memory's replicated read addresses (`u_cap_ring0_mem/addr_q_reg[16]_*_repN`) and two of its block RAMs, -0.072 to
  -0.068. The directives took the chain from -0.164 to -0.076 but not through.

#### The pool with two search units: unroutable

**`route_design -directive Explore` failed** after 9,709 s: "2,476 signals failed to route due to routing
congestion", "Design is not legally routed. There are 1,646 node overlaps" (2026-12-02 07:40 to 11:06; 12,397 s in
all: opt 194, place 1,398, phys_opt 929, route 9,709; 11.1 GB). It never got to timing. After placement the estimate
was -0.462 and `phys_opt_design` brought it to -0.054, so timing was not what stopped it. **Routability was.**
`pin_handoff_bufg.tcl` pinned both units' hand-off buffers to the same region X4Y5. Placement left two global
congestion windows at **level 6**, one at each search unit: around CLE Y96-Y130 (DSPs 72-76% used) and
Y361-Y439 (96-100%). The router's initial estimate was level 6 as well (`timing_diag/explore_pin_2s/`). The default
flow routed this design and closed it at +0.050 (section 0). Whether the pin or the directives made it unroutable
was not separated.

## 4. What would make 4 ns hold, and what is for the user to decide

**Where things stand (Vivado 2025.1).**

- The paper's pool **closes 4 ns in three runs**, each by a few tens of picoseconds: `nobufg` +0.034, `explore_pin`
  +0.022, `explore_nobufg` +0.012.
- The pool with two search units closed with the **default** flow (+0.050), failed with `nobufg` (-0.268), and
  with `explore_pin`'s settings could not be routed (level-6 congestion).
- The ring at R = 4 has not closed: `nobufg` -0.164, its post-route optimization -0.142, `explore_pin` -0.077.
- Every setting that closed one design missed on another. Within one design, one netlist moved from -0.419 to
  +0.034 to -0.119 with changes far from the failing paths.
- A closing run is a real result: its routed checkpoint meets 4 ns, kept in `/tmp/claude-1000/wf/timing/<tag>/`.
  But **no tool setting found makes these designs close 4 ns reliably**. The margin is a few hundred picoseconds
  either way, and the placement decides.

**Why** (sections 1 and 3, and `plans/aoa_devices_rtl.md`, *The engine's timing against the array's size*). In the
16 x 16 systolic core, Vitis keeps the step loop's state (the array's shift registers and accumulators) in the
core task. All of it, about 26K bits here, loads under **one enable**, computed by LUTs from the loop's stage
valid and the task's state. The loop's own stage enables and valids fan out to hundreds or thousands of
registers more. The enable goes through a BUFGCE or a replicated tree, and either way it is 3.2 to 3.7 ns of route at
4 ns. That earlier study found that the core's options do not remove it: `free_run` (`style=frp`) moves the
enable to `frp`'s stage valid, and binding the DSPs at latency 0 moves it to the hand-off. Its recommendation 4 was
"the array's state out of that hand-off -- the array as a dataflow of row tasks, each with its own control --
a plan of its own". The ring adds a second, independent limit: the capture's 13-level adder chain at R = 4.

**For the user to decide** (none of this is done; each is a stop under the brief):

1. **Take the closing runs as the result.** The paper's pool closes 250 MHz in Vivado 2025.1 with
   `explore_pin`'s settings (the default flow, the user's directive set, one `CLOCK_REGION` on one buffer) or
   `explore_nobufg`'s (the same directives, `opt_design` without its BUFG insertion). The pool with two search
   units closes with the default flow. Say so with the margin (+0.01 to +0.05 ns) and the caveat that another
   implementation may not close. The ring at R = 4 then stands at about 245 MHz at best, **estimated** from
   its best WNS (-0.077 ns: 1 / 4.077 ns), not measured at a longer period.
2. **A slower clock.** The worst runs seen, -0.419 (the paper's pool by default) and -0.268 (two search units with
   `nobufg`), suggest that about 4.5 ns (222 MHz) would close all three with margin. **That is an estimate, not a
   measured Fmax**: no run at a longer period was made, because the paper's pool closes at 4.0. The study's cycles
   would be unchanged, and its times x 4.5 / 4 = 1.125.
3. **The design change that removes the cause, in the search unit's systolic core**
   (`waveflow/build/systolic_engine_core_task.h`, the `STEP` loop). The failing net is the core task's load of the
   step loop's state. It needs a **register between the decision to load and the 26K enables**, so that the
   enable is a flip-flop next to its buffer: the path would be one register into the buffer, about 2.3 ns against
   4.3 now. In C this is not one pragma, because the hand-off is Vitis's own control. The earlier study's way is
   the array as row tasks, each with its own control, and that is a plan of its own. **The cycles**: one more
   pipeline stage in the step loop costs **+1 cycle a command, +2 a search** (two commands a search), as measured
   for `no_store` (`units.ENGINE_FED_OPT_CYCLES`: 1,715 -> 1,717 after the block at 16 x 16; the unit alone 2,033
   -> 2,035). In the study's cycle model that is the search unit's service time +2 of about 1,717 (0.1%):
   `ENGINE_FED_CYCLES[16]` and the C = 12 search constants move by 2, and the exact-cycle gates and RTL records
   are re-measured. The block error should be all but unchanged. Row tasks would cost more: about R = 16 steps
   of fill a command if each row is its own pipeline, as `systolic_drain`'s run-out (+32 a search). That number
   is a guess until built.
4. **The ring's capture** (`aoa_capture_samples_2b_w2_task`, the `samples` pipeline at R = 4: `add_ln140_* ->
   e_1 / e_3`, 13 levels). Split across two stages, it is +1 cycle on the capture's pipeline depth, so the ring's
   end of block at R = 4 (`capture.RING_CU_SCAN_C12[4]` and the v8 end of block) +1. Tool-only, synthesis
   `-retiming` could move a register into the chain without changing cycles. Not tried.

**Tool-only options from the brief not run** (the brief says to stop at the first closure; the runs after it
checked whether the closure holds): the synthesis options (`-retiming`, `flatten_hierarchy`,
`max_bram_cascade_height 4`, the search unit's hierarchy kept), a pblock for the search unit, and an Fmax run at a
longer period. If the user wants to push tool-only further, the two most likely to help are:

- a **pblock** that keeps the search unit in four clock-region rows, with its hand-off buffer pinned at their centre
  (the pin alone is right only where the placer happens to put the unit: `base` X4Y2 at the bottom, the ring's run
  X4Y5 at the top);
- **synthesis retiming** for the ring's adder chain.

## 5. Summary for the user (to paste into the cloud session)

Branch `lab/aoa-timing` (from `lab/aoa-site-v8` 6b1b96ff). Vivado 2025.1, `xczu48dr-ffvg1517-2-e`, whole DUT out of
context, 4 ns. Record: `plans/aoa_timing_closure.md`, `examples/aoa_detect/dut_timing.json`,
`examples/aoa_detect/timing_diag/`. Tool: `examples/aoa_detect/dut_timing.py`. No HLS or design change was made.

**The failure.** The paper's pool (`dut_impl --which 0`) fails at -0.419 ns. It reproduced exactly from a
checkpointed re-run. All 14,800 failing endpoints are in the 16 x 16 search unit's systolic core. 13,104 of them are
one 26,358-load clock enable: the core task loading the step loop's state. `opt_design` puts that enable on a
BUFGCE before placement, and the placer leaves the buffer in X4Y2, two rows below its driver. The path is 4 levels
with 94% route. The rest are registers of fanout 100 to 1,000 into the same core, in a level-5 congested part.
**A fanout failure made worse by the spread, not logic depth or a cascade.**

**What closed** (WNS / WHS, Vivado 2025.1; the same synthesized netlist, no cycle change):

| design | settings | WNS | WHS |
|---|---|---|---|
| the paper's pool | `nobufg`: `opt_design -retarget -propconst -sweep -shift_register_opt` (no BUFG insertion, no BRAM power optimization) | **+0.034** | +0.020 |
| the paper's pool | `explore_pin`: default flow; `place_design -directive Explore`, `phys_opt_design -directive AggressiveExplore`, `route_design -directive Explore`, post-route `phys_opt_design -directive AggressiveExplore`; and the hand-off enable's BUFGCE kept in X4Y5 (`timing_tcl/pin_handoff_bufg.tcl`) | **+0.022** | +0.019 |
| the paper's pool | `explore_nobufg`: the same directives, `opt_design` without its BUFG insertion only | **+0.012** | +0.012 |
| pool, two search units | the default flow (`dut_impl`, the previous session's run) | **+0.050** | +0.010 |

**What did not close.**

- The paper's pool: default -0.419; `nobufg` with the BRAM power optimization put back -0.119; the directive set
  alone -0.039.
- Pool with two search units: `nobufg` -0.268; `explore_pin` unroutable (level-6 congestion).
- Ring at R = 4 (`--which 1`, never implemented before): `nobufg` -0.164, its post-route optimization -0.142,
  `explore_pin` -0.077. Its search unit passed under `nobufg`; it fails on the capture's 13-level adder chain
  (`e_1` / `e_3`) and, under `explore_pin`, on the hand-off enable again.

**No tool setting closes all three, and none closes even one design reliably.** One netlist of the paper's pool went
-0.419 / +0.034 / -0.119 / -0.039 / +0.012 / +0.022 across six implementations. A few hundred picoseconds either way,
decided by placement. The closures are real (their routed checkpoints meet 4 ns) but thin.

**Fmax.** The paper's pool closes at 4.0 ns (250 MHz) in the three runs above. A shorter period was not tried. The
rest are estimates from WNS, not runs at a longer period:

- the paper's pool by default, about 226 MHz;
- the ring's best, about 245 MHz;
- the worst seen (-0.419 and -0.268) suggests about 4.5 ns (222 MHz) for all three with margin.

**Resources against `dse.space.resources`** (the run named):

| design | LUT | FF | DSP | block RAM (RAMB36) |
|---|---|---|---|---|
| paper's pool (`explore_pin`) | 108,198 / 93,712 = x1.155 | 155,959 / 133,162 = x1.171 | 1,192 / 1,132 = x1.053 | 327.5 / 311.5 = x1.051 |
| ring R = 4 (`explore_pin`) | 109,685 / 93,712 = x1.170 | 156,959 / 133,162 = x1.179 | 1,192 / 1,132 = x1.053 | 456.0 / 425.5 = x1.072 |
| pool, two search units (default) | 196,441 / 182,993 = x1.073 | 283,713 / 262,301 = x1.082 | 2,258 / 2,198 = x1.027 | 510.5 / 494.5 = x1.032 |

The excess is about constant: 13.4K to 16.0K LUT, 21.4K to 23.8K FF, 60 DSP. The second search unit is priced right (+87.3K
LUT against the model's +89.3K). The model does not price the capture's logic (12.0K LUT, 14.1K FF, its 64 DSP),
the controller (1.3-1.8K LUT), the memory read and write streams (3.6K LUT, 6.9K FF) or the glue FIFOs. Resources
barely move with the tool settings (the paper's pool's LUT within 0.5% across its six runs).

**For the user to decide** (section 4):

1. Report the paper's pool as closing 250 MHz with one of the settings above, with its margin, and the ring as
   not closed.
2. A slower clock, about 4.5 ns, estimated: cycles unchanged, times x 1.125.
3. The design change that removes the cause. A register between the core task's state-load decision and the
   26K enables, so that the enable is one flip-flop into its buffer: about 2.3 ns against 4.3. One more pipeline
   stage in the step loop costs +1 cycle a command, **+2 cycles a search** (as `no_store` measured:
   `ENGINE_FED_CYCLES[16]` 1,715 -> 1,717, the unit alone 2,033 -> 2,035; 0.1% of the service time; the exact-cycle
   gates move). Vitis's hand-off is not one pragma: the earlier study's structural fix is the array as row tasks,
   a plan of its own. Its cost, about R = 16 steps a command (+32 a search) if like `systolic_drain`, is a guess.
4. The ring capture's adder chain: one more stage is +1 on the ring's end of block at R = 4. Tool-only, synthesis
   retiming was not tried.

Not run, from the brief's tool list: the synthesis options (`-retiming`, `flatten_hierarchy`,
`max_bram_cascade_height 4`, keeping the search unit's hierarchy), a pblock, and an Fmax run at a longer period.
