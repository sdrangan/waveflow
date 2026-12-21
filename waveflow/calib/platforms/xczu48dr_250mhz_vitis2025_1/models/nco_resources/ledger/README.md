# The NCO resource sweep: a ledger

csynth's estimates for the NCO blocks -- `SinCos`, the mixer `Nco` and the tone source `Nco(source=1)`
-- at 39 configurations: 34 measured on the lab machine by `python -m waveflow.dsp.nco.calib sweep <dir>
fit|holdout` (`plans/nco_cordic.md`, Stage 6c), and the five RTL gates' own csynth (`calib file-gates`).  A record of measurements, kept so the resource model
can be rebuilt elsewhere; the model filed beside it (`../params.json`) is fitted on all 39 rows
(`python -m waveflow.dsp.nco.calib fit`), with its evaluation, and answers EXACT for any of them.
A point measured later is added as `rows/added_<label>.json` (`calib measure`) with its `reports/<label>/`.

**Tool, part, clock**: Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e, a 4 ns target (csynth's default
uncertainty of 1.08 ns leaves its scheduler 2.92 ns).  Each point was built alone through its block's own
build DAG (`waveflow.dsp.nco.rtl.build_dag`, `--through csynth`), one csynth at a time.

## Files

- `rows/<set>_<i>.json` -- the sweep's rows, unchanged: `point` (the kind and the block's parameters),
  `label`, `features` (as `calib.features` computed them then; `calib.rows` recomputes them from
  `point`), and `csynth`: LUT, FF, DSP and BRAM_18K (csynth's estimate for the top), the part, the
  target, the estimated clock (`clock_ns`) and the sample loop's achieved II.  The order of each set is
  `calib.RESOURCE_FIT` / `calib.RESOURCE_HOLDOUT`.
- `reports/<label>/` -- the point's csynth XML reports, unchanged (`<top>_proj/solution1/syn/report/*.xml`):
  `csynth.xml` and `csynth_design_size.xml` for the top, the top's `*_csynth.xml`, and one `*_csynth.xml`
  per module (the task and its pipelined sample loop).  The text reports (`*.rpt`) and HLS's schedule
  reports are not here.

## Builds

| points | what | built (EST) | from |
|---|---|---|---|
| `fit_0`-`fit_23`, `holdout_0`-`holdout_4` (29) | `SinCos` and the mixer: the first sweep | 2026-12-20, 06:29-06:44 | `67421a7f` |
| `fit_24`-`fit_27`, `holdout_5` (5) | the tone source, re-measured after its body took a phase register a lane | 2026-12-20, 07:55-07:57 | `71b32102` (the tree committed so at 08:26) |

| `added_*` (5) | the five RTL gates (`tests/gates/nco/`), each from its own build by `python -m waveflow.scripts.xsi_prereqs --only nco` (no csynth for the ledger): the csynth each gate's timing record was calibrated on (`../../nco_timing/ledger/<label>.json`, `csynth_rebuilt` false), filed by `calib file-gates` | 2026-12-21 | `fad9531e` |

The first sweep measured the five source points too; those rows were deleted and the points re-measured
after `nco_src_task` changed.  Their clocks and DSPs before and after are in the plan's log
(2026-12-20).

**The 29 first-sweep points still describe the current bodies** (checked 2026-12-20, nothing
resynthesized):

- `git diff 67421a7f 71b32102 -- waveflow/` touches `waveflow/dsp/nco/src/nco_task.h`, `calib.py` and
  `params.json`, nothing else.
- A fresh codegen of all 34 points at `71b32102` (`waveflow.dsp.nco.rtl.generate_for`: headers, bodies,
  configuration, top and `.tcl`), compared file by file with the `include/` and `gen/` each point was
  built from: the five source points are identical in every file; the 29 others in every file but
  `include/nco_task.h`, which is `67421a7f`'s (by checksum).
- The `SinCos` tops (`fit_0`-`fit_11`, `holdout_0`, `holdout_1`) do not include `nco_task.h`: their top
  includes `nco_sincos_cfg.h` and `nco_sincos_task.h`, which include `wf_nco.h`, `fixed_utils.hpp` and
  `complex_utils.hpp`.  The copy in their `include/` is unused.
- The mixer tops (`fit_12`-`fit_23`, `holdout_2`-`holdout_4`) include it and instantiate `nco_task`
  only.  Between the two versions, `nco_task` and `offsets` are identical, text and line numbers; what
  changed is the file's header comment (one line for one line) and the body of `nco_src_task`, a template
  no mixer top instantiates.

So no point is affected.

**The held-out points.**  `holdout_0`-`holdout_5` were pre-registered and measured as a held-out set,
never fitted to and never scored.  They have since been seen -- `holdout_5`'s resources on 2026-12-20,
and all six in this ledger -- so they are ledger points like the others, not a clean test.

## The rows

Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e, 4 ns target; every sample loop at II 1.

| row | label | LUT | FF | DSP | BRAM_18K | est. clock (ns) | II | built from |
|---|---|---|---|---|---|---|---|---|
| `fit_0` | `sincos_implcordic_lut_addr10_n_iter10_out_w12_s1_wa14` | 2007 | 701 | 0 | 0 | 2.819 | 1 | 67421a7f |
| `fit_1` | `sincos_implcordic_lut_addr10_n_iter14_out_w16_s1_wa18` | 3163 | 1077 | 0 | 0 | 2.856 | 1 | 67421a7f |
| `fit_2` | `sincos_implcordic_lut_addr10_n_iter18_out_w18_s1_wa18` | 4406 | 1540 | 0 | 0 | 2.85 | 1 | 67421a7f |
| `fit_3` | `sincos_implcordic_lut_addr10_n_iter10_out_w16_s4_wa18` | 8756 | 2319 | 0 | 0 | 2.843 | 1 | 67421a7f |
| `fit_4` | `sincos_implcordic_lut_addr10_n_iter18_out_w12_s4_wa14` | 13624 | 3469 | 0 | 0 | 2.877 | 1 | 67421a7f |
| `fit_5` | `sincos_implcordic_lut_addr10_n_iter14_out_w18_s4_wa18` | 12818 | 3293 | 0 | 0 | 2.855 | 1 | 67421a7f |
| `fit_6` | `sincos_impllut_lut_addr8_n_iter16_out_w12_s1_wa14` | 483 | 307 | 2 | 1 | 2.74 | 1 | 67421a7f |
| `fit_7` | `sincos_impllut_lut_addr10_n_iter16_out_w16_s1_wa18` | 529 | 337 | 3 | 1 | 2.74 | 1 | 67421a7f |
| `fit_8` | `sincos_impllut_lut_addr12_n_iter16_out_w18_s1_wa18` | 549 | 349 | 2 | 5 | 2.74 | 1 | 67421a7f |
| `fit_9` | `sincos_impllut_lut_addr10_n_iter16_out_w12_s4_wa18` | 1345 | 816 | 12 | 4 | 2.74 | 1 | 67421a7f |
| `fit_10` | `sincos_impllut_lut_addr12_n_iter16_out_w16_s4_wa18` | 1525 | 920 | 8 | 16 | 2.74 | 1 | 67421a7f |
| `fit_11` | `sincos_impllut_lut_addr8_n_iter16_out_w18_s4_wa18` | 1605 | 992 | 12 | 8 | 2.74 | 1 | 67421a7f |
| `fit_12` | `nco_data_w12_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter10_out_w12_s1_wa18` | 2832 | 1150 | 2 | 0 | 2.742 | 1 | 67421a7f |
| `fit_13` | `nco_data_w16_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter18_out_w16_s1_wa18` | 5013 | 2115 | 2 | 0 | 2.887 | 1 | 67421a7f |
| `fit_14` | `nco_data_w18_datapathcordic_gain_comp0_implcordic_lut_addr10_n_iter14_out_w16_s1_wa18` | 4121 | 1465 | 0 | 0 | 2.879 | 1 | 67421a7f |
| `fit_15` | `nco_data_w16_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter14_out_w16_s4_wa18` | 14811 | 5914 | 8 | 0 | 2.742 | 1 | 67421a7f |
| `fit_16` | `nco_data_w18_datapathcordic_gain_comp0_implcordic_lut_addr10_n_iter10_out_w18_s4_wa18` | 11096 | 3142 | 0 | 0 | 2.879 | 1 | 67421a7f |
| `fit_17` | `nco_data_w12_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter18_out_w16_s4_wa18` | 16547 | 5148 | 8 | 0 | 2.773 | 1 | 67421a7f |
| `fit_18` | `nco_data_w16_datapathmultiply_gain_comp1_impllut_lut_addr10_n_iter16_out_w16_s1_wa18` | 1269 | 1089 | 6 | 1 | 3.392 | 1 | 67421a7f |
| `fit_19` | `nco_data_w12_datapathmultiply_gain_comp1_implcordic_lut_addr10_n_iter14_out_w12_s1_wa18` | 3528 | 1394 | 3 | 0 | 3.392 | 1 | 67421a7f |
| `fit_20` | `nco_data_w18_datapathmultiply_gain_comp1_impllut_lut_addr8_n_iter16_out_w18_s4_wa18` | 3461 | 2747 | 24 | 8 | 3.392 | 1 | 67421a7f |
| `fit_21` | `nco_data_w16_datapathmultiply_gain_comp1_implcordic_lut_addr10_n_iter10_out_w16_s4_wa18` | 10579 | 3854 | 12 | 0 | 3.392 | 1 | 67421a7f |
| `fit_22` | `nco_data_w18_datapathmultiply_gain_comp1_implcordic_lut_addr10_n_iter18_out_w16_s1_wa18` | 4895 | 1823 | 3 | 0 | 3.392 | 1 | 67421a7f |
| `fit_23` | `nco_data_w12_datapathmultiply_gain_comp1_impllut_lut_addr12_n_iter16_out_w16_s4_wa18` | 3341 | 2575 | 20 | 16 | 3.392 | 1 | 67421a7f |
| `fit_24` | `nco_src_implcordic_lut_addr10_n_iter10_out_w16_s1_wa18` | 2777 | 1127 | 0 | 0 | 2.742 | 1 | 71b32102 |
| `fit_25` | `nco_src_implcordic_lut_addr10_n_iter18_out_w12_s4_wa18` | 14833 | 3987 | 0 | 0 | 2.773 | 1 | 71b32102 |
| `fit_26` | `nco_src_impllut_lut_addr12_n_iter16_out_w18_s1_wa18` | 987 | 808 | 2 | 5 | 2.74 | 1 | 71b32102 |
| `fit_27` | `nco_src_impllut_lut_addr10_n_iter16_out_w16_s4_wa18` | 2217 | 1672 | 12 | 4 | 2.74 | 1 | 71b32102 |
| `holdout_0` | `sincos_implcordic_lut_addr10_n_iter14_out_w16_s4_wa16` | 11826 | 3021 | 0 | 0 | 2.843 | 1 | 67421a7f |
| `holdout_1` | `sincos_impllut_lut_addr10_n_iter16_out_w18_s1_wa16` | 549 | 349 | 2 | 2 | 2.74 | 1 | 67421a7f |
| `holdout_2` | `nco_data_w16_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter14_out_w18_s1_wa18` | 4145 | 1895 | 2 | 0 | 2.742 | 1 | 67421a7f |
| `holdout_3` | `nco_data_w12_datapathcordic_gain_comp0_implcordic_lut_addr10_n_iter14_out_w12_s4_wa18` | 12508 | 3414 | 0 | 0 | 2.877 | 1 | 67421a7f |
| `holdout_4` | `nco_data_w16_datapathmultiply_gain_comp1_implcordic_lut_addr10_n_iter14_out_w16_s4_wa18` | 13839 | 4502 | 12 | 0 | 3.392 | 1 | 67421a7f |
| `holdout_5` | `nco_src_implcordic_lut_addr10_n_iter14_out_w18_s1_wa18` | 3788 | 1323 | 0 | 0 | 2.742 | 1 | 71b32102 |
| `added_sincos_implcordic_lut_addr10_n_iter16_out_w16_s1_wa18` (gate `sincos_cordic_s1`) | `sincos_implcordic_lut_addr10_n_iter16_out_w16_s1_wa18` | 3575 | 1208 | 0 | 0 | 2.856 | 1 | gate |
| `added_sincos_impllut_lut_addr10_n_iter16_out_w16_s4_wa18` (gate `sincos_lut_s4`) | `sincos_impllut_lut_addr10_n_iter16_out_w16_s4_wa18` | 1525 | 928 | 12 | 4 | 2.74 | 1 | gate |
| `added_nco_data_w16_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter16_out_w16_s1_wa18` (gate `mix_cordic_s1`) | `nco_data_w16_datapathcordic_gain_comp1_implcordic_lut_addr10_n_iter16_out_w16_s1_wa18` | 4554 | 2004 | 2 | 0 | 2.742 | 1 | gate |
| `added_nco_data_w16_datapathmultiply_gain_comp1_impllut_lut_addr10_n_iter16_out_w16_s4_wa18` (gate `mix_multiply_lut_s4`) | `nco_data_w16_datapathmultiply_gain_comp1_impllut_lut_addr10_n_iter16_out_w16_s4_wa18` | 3341 | 2615 | 24 | 4 | 3.392 | 1 | gate |
| `added_nco_src_implcordic_lut_addr10_n_iter16_out_w16_s4_wa18` (gate `src_cordic_s4`) | `nco_src_implcordic_lut_addr10_n_iter16_out_w16_s4_wa18` | 14329 | 3897 | 0 | 0 | 2.742 | 1 | gate |
