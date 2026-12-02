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

## 1. Diagnosis

(in progress)
