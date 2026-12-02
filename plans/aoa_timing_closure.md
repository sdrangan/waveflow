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

Its record is `examples/aoa_detect/logs/dut_timing/<design>__<tag>.json`, collected into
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

## 1. Diagnosis

(in progress)
