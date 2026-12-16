# Report: SsrFft's platform ledger, Stages 6-11 on the lab machine

The report `plans/ssr_fft_platform_ledger.md` §4 asks for. Each stage's Status in that plan has the detail.

- **HEAD:** the Stage 11 commit on branch `ssr-fft-finish` (the full XSI run measured `98b048fe`, Stage
  10's head; Stage 11 changed only docs and a comment), PR #417 (not merged).
- **Machine:** nyu-wirelesslab914 (Ubuntu 24.04, 8 cores).
- **Tools:** Vitis HLS / Vivado / xsim 2025.1, system g++ 13.3 for XSI. Every number below is from
  2025.1 on `xczu48dr` at 250 MHz unless it says otherwise.
- **Date:** 2026-12-15. The user was away, and every decision is recorded in its stage's Status.

## Per stage

| stage | state | commit | numbers (Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz) |
|---|---|---|---|
| 6. Environment and the limited XSI check | done | `28eae26a` | fast suite 7,295 passed / 13 failed (environment or pre-existing); SsrFft XSI 16 / 16; `fft_corr` + `os_filterbank` 18 gates, 12 passed in one run and the other 6 passed alone; nothing from #416 |
| 7. `pysim="auto"` (the word chain) as default | done | `e545e4b8` | no pinned number moved; `fft_corr` on `"words"` (for information) within -2 to +1 cycles of RTL on every status |
| 8. sob and lanes at `L = 256`, `1024` | done | `ad6efeb5` | 4 records (`942a9d6f`, `719b2e7b`, `2ca05ff7`, `0c19fb32`), 24 backpressure runs, every beat of all 63 runs replayed exactly |
| 9. `commutator="delay"` | done at `L = 64`, `256` | `9d0372ac` | 2 records (`12ab6c3f`, `f6fa33e5`), 12 runs, every beat replayed on the first try; 14 BRAM_18K vs the buffered 34 at `L = 256` |
| 10. Older items | done, all four | `98b048fe` | dispatch pool 522 / 524 and 681 / 682 cycles (pysim / RTL; was 601-602 and 721); `StreamBroadcast` 1 word / cycle (was 2 cycles a word); `WANT_XSI_GATES` 652 -> 653 |
| 11. Full XSI gates | done | this report's commit | 636 gates: 506 passed in the run; 616 once a fresh tree's prerequisites were built; 14 not passing (10 environment, 4 pre-existing); nothing from this branch or #416 |

### Stage 6

- **Fast suite** (main at `de142289`): 7,295 passed and 13 failed. Every failure is the environment or
  was already there:
  - the golden digests were not re-recorded for #415's 30 new tops, and none of the 386 recorded tops
    moved;
  - an XSI workspace count;
  - `ltbf_cg_mem_dse` data that is not in the checkout;
  - two figures that are build products;
  - `test_init_project`'s interpreter, which has no `mcp`;
  - two index tests in a fresh tree.
- **The limited XSI check**, 34 gates:
  - The 16 SsrFft gates, each csynth'd from scratch with #416's per-port widths: 16 passed.
  - The 18 `fft_corr` / `os_filterbank` gates: all 18 failed at first, because a fresh tree has no csynth
    RTL (environment). With `WAVEFLOW_RESYNTH=1`, 12 passed and 6 failed. The six were each a
    scenario's second pysim run on one system object (the known trap, pre-existing), and each passed when
    run alone.
  - Nothing came from #416, so there was nothing to fix and nothing to compare on `d8e5f274`.

### Stage 7

- `SsrFft.pysim` now defaults to `"auto"`:
  - `"words"` for a timed build the chain models, when the platform has its record;
  - `"tasks"` otherwise.
- One trap was fixed on the way. `calib.identity`'s fresh copy recursed on `"auto"`, so the copy is now
  told `"tasks"`, and every module key is unchanged.
- Fast suite: 7,308 passed, 12 failed (Stage 6's, less `test_usage_index`).
- For information, `fft_corr` with its FFTs on `"words"` lands within -2 to +1 cycles of the RTL's
  statuses ("flat": -2 to -6). It was not made the example's default, because `stream`'s interval wobbles
  263-265 against the RTL's exact 264 (finding 6 below).

### Stage 8

Four records filed on the packaged platform, which now has 13 configurations:

| configuration | record | est. clock (ns) | BRAM_18K | DSP | FF | LUT |
|---|---|---|---|---|---|---|
| `L = 256`, sob | `ssr_fft-942a9d6f` | 2.901 | 40 | 36 | 10,503 | 14,074 |
| `L = 1024`, sob | `ssr_fft-719b2e7b` | 2.901 | 60 | 48 | 25,689 | 22,216 |
| `L = 256`, lanes | `ssr_fft-2ca05ff7` | 2.901 | 34 | 36 | 10,940 | 14,409 |
| `L = 1024`, lanes | `ssr_fft-0c19fb32` | 2.901 | 54 | 48 | 26,526 | 22,703 |

- 24 backpressure runs, all bit-exact.
- `test_chain_reproduces_every_rtl_beat` replays every input and output beat of all 63 runs. `SobModel`,
  which was built at `L = 64`, needed nothing at 256 or 1024.
- The SOB reader's latency is 5 at 64, 256 and 1024.

### Stage 9

- Records:
  - `L = 64`: `ssr_fft-12ab6c3f` (2.855 ns; 6 BRAM_18K, 24 DSP, 8,306 FF, 10,396 LUT);
  - `L = 256`: `ssr_fft-f6fa33e5` (2.901 ns; 14 BRAM_18K, 36 DSP, 13,335 FF, 15,005 LUT).
- 12 backpressure runs, all bit-exact.
- `chain.DelayModel` is `cycle_ref.CommutatorTask` reduced to timing, with no constant fitted:
  - ticks in groups of `R*D`, the mode decided at each group's start;
  - a word valid on tick `n` iff tick `m - k*D` was a data tick, with `m = n - (R-1)*D` and
    `k = (m mod R*D) // D`;
  - the depth group is `(R-1)*D`.
- It replays every beat of all 12 runs on the first try, and it matches `cycle_ref` tick for tick at
  `D = 1, 4, 16`.
- `chain.modelled()` now accepts every structure the block builds.

### Stage 10

- **Row 21:** closed. It is an attribution artifact (finding 2).
- **Row 9:** closed.
  - The arbiter and the dispatcher are measured in their calibration shell and filed as
    `<component>_internal`, keyed by width and frame. `timing.attach` uses them inside a synthesized
    composite.
  - The pool, 40 jobs, one credit: 522 cycles against the RTL's 524 (was 601-602), and 681 against 682
    (was 721). Same workers, same order.
  - One new XSI gate.
- **`StreamBroadcast`:** it was II=2 and is fixed to II=1 (finding 3, fidelity row 31).
- **The pysim-twice trap:** fixed.
  - `freshness.pin_records_digest` keeps the digest a system ran with, so a second build in one process
    finds pysim fresh.
  - A second run after a change is refused by name.
- **On the way:** the trace binder now binds Vitis 2025.1's `<body>_id_U0` task names (finding 5).
- **A decision:** the shell tables are keyed by width and frame, not by function alone (finding 4).
- **Fast suite:** 7,354 passed, 12 failed (Stage 7's twelve, nothing new).

### Stage 11

- `pytest -m xsi` on `98b048fe` with `WAVEFLOW_RESYNTH=1`, 4 h 36 min: **506 passed, 13 failed, 82
  errors, 29 skipped, 6 xfailed** of 636 selected. With the quarantined ones, `WANT_XSI_GATES` = 653 is
  met. The session gate failed on the 29 skips.
- Every failure, error and skip was triaged: by building what a fresh worktree lacks with each example's
  own build and rerunning, and, where in doubt, by rerunning on the base `de142289` (an export).
- **Result: 616 passed, 6 xfailed, 14 not passing**, none from this branch or #416, and no fix needed.
  The table below has each one.
- **On the way:** `rf_relayout`'s build regenerates four committed generated files that main's framework
  has moved past (`read_msg` and the `last` flag in `streamutils_hls.h`, the array utils, `-Isrc` in its
  tcl). They were restored, not committed.

## XSI

| run | collected | passed | failed | skipped | time |
|---|---|---|---|---|---|
| Stage 6 limited, SsrFft (`tests/dsp/ssr_fft/test_xsi.py`) | 16 | 16 | 0 | 0 | |
| Stage 6 limited, `fft_corr` + `os_filterbank`, fresh tree | 18 | 0 | 18 | 0 | |
| the same with `WAVEFLOW_RESYNTH=1` | 18 | 12 | 6 | 0 | |
| the six alone | 6 | 6 | 0 | 0 | |
| Stage 11 full `-m xsi` (`WAVEFLOW_RESYNTH=1`) on `98b048fe` | 636 | 506 | 13 (+ 82 errors) | 29 (+ 6 xfailed) | 4 h 36 min |
| Stage 11 after triage (prerequisites built, reruns) | 636 | 616 | 14 | 0 (+ 6 xfailed) | |

Stage 6's failures:

| test | error | cause | what was done |
|---|---|---|---|
| the 18 example gates, first run | no csynth RTL with `synth="check"` | environment (a fresh tree) | rerun with `WAVEFLOW_RESYNTH=1` |
| `fft_corr` `test_rtl_timing_is_exact[test, long, stream]`, `test_rtl_streamed_commands_keep_the_frame_rate`; `os_filterbank` `test_rtl_timing_is_exact[bank, long]` | `wait_any: another reader is already waiting` / `begin_read while transfer 5 is still being read` | pre-existing: a scenario's second pysim run on one system object | each passed alone; the trap was fixed in Stage 10 |

Stage 11's failures:

| test | error | cause | what was done |
|---|---|---|---|
| 82 errors: `state_toy` (2), `fir_block` (2), `rf_blk_delay` (7), `rf_circ_play` (7), `rf_samp_buf_rx` (5), `rf_samp_buf_tx` (4), `rf_shot_rx` (7), `rf_shot_rx_abs` (6), `rf_shot_tx` (29), `rf_shot_tx_abs` (13) | `the <x>_system system run failed: {'include': 'Source file not found: examples/<x>/include'}` | environment: these examples write `include/` and `gen/` in a hand-run step, which the gates' system DAG names only as a source; a fresh tree never ran it (`state_toy` identical on the base) | each example's own build (through `csynth`, `csynth_abs`, `pysim`), then rerun: **all passed** |
| `test_rf_shot_rx_abs_xsi` / `test_rf_shot_tx_abs_xsi` `..._carries_the_MODE_in_its_template_arguments` (2 failures) | `FileNotFoundError: examples/rf_shot_*/gen/rf_shot_*_abs.cpp` | environment (as above) | built, rerun: **passed** |
| 29 skips: `test_mm_queue_memw_xsi` (2), `test_trace_steps` (4), `test_xsi_snapshot_xsi` (6), `test_xsi_bfm` (4), `test_rf_relayout_xsi` (2), `test_rf_shot_rx_xsi` / `tx` (2 + 2), `test_rf_shot_rx_abs_xsi` / `tx` (2 + 2), `test_vitis_fft_xsi` (3) | `XSI gate prerequisite missing: no csynth RTL / report / pysim result` | environment: a fresh tree | built (`interleaver`'s two tcls, `mem_copy`, `rf_relayout`, `rf_shot_*`, `vitis_fft`): **26 passed**. `mem_copy_build --through csynth` wrote no stamp, so two snapshot gates read a stale one (the known trap) until `mem_copy_system_build --through csynth` restamped it |
| `test_vitis_fft_xsi` (3, errors once built) | `LoweringError: stream link 'in_if_0' (32 bits, a 42-bit net on a 42-bit bus): u_vitis_fft.s_in_0 is 42 bits, wider than the net` | pre-existing: `system_top._check_net_width` (`323dd224`, 2026-11-28) rounds the 42-bit port up to 48 and compares it with the 42-bit net; identical on the base | reported, not fixed (`plans/stream_width_and_views`'s) |
| `test_markov_routes::test_a_fresh_run_reproduces_the_documented_area` | `routes.json's global moved`: opt / synth LUT 6,229 / 6,284 vs the documented 6,233 / 6,286 (Vivado 2025.1) | pre-existing: identical on the base; markov uses nothing the branch changed | reported, not re-recorded (the user's call) |
| `test_ltbf_cg_mem_dse_xsi` (9), `test_dse_cg_live` (1) | `FileNotFoundError: data/drops/drop_00001.npz`; with the data copied in, `ImportError: Tracing a scene needs Sionna RT` (`mitsuba`) | environment: git-ignored data not in a worktree, and Sionna RT not installed in the shared venv | data copied (ignored, not committed; the tarball untouched); Sionna not installed |

## Modelling findings, with their trace evidence

1. **The delay-line commutator's timing** (Stage 9, a model added rather than a miss). The RTL's
   traced beats at `L = 64` and `256` (12 runs, 0-75% stalls, back to back and random gaps) agree beat for
   beat with the C++ body's tick machine. Hops are `cm0 15, cm1 6` at 64 and `cm0 51, cm1 15, cm2 6` at
   256, so `p = hop - (R-1)D - 1 = 2` for every delay commutator.
2. **Row 21 (`os_filterbank`) is an attribution artifact, not a pysim error** (Stage 10).
   - Re-traced: `test` 1,073 against the RTL's 1,081 (-0.7%), `long` 2,384 against 2,381 (+0.1%).
   - The last inverse frame's answer starts within 2 cycles of the RTL's.
   - The walk still charges cause C +14, 13 of it on one hop (frame (1,10,2,1)'s answer: 58 cycles after
     its first word at RTL, 45 in pysim).
   - `post`'s outputs around that frame run a steady 5-6 cycles early in pysim (RTL / pysim: fb 660 / 654,
     700 / 694; ans 720 / 714; fb 762 / 757; ans 782 / 777), with every gap between them equal within a
     cycle.
   - The answer waits on `post`'s previous output on another link (`fb`). `fidelity.py`'s predecessor set
     does not include that link, so the wait is charged to the frame's arrival.
3. **`StreamBroadcast` ran at half rate (a design flaw; fidelity row 31).**
   - At RTL in its own harness (2 x 32 and 3 x 64 bits, the source offering every cycle), every word of a
     burst left 2 cycles after the last.
   - The body was one unpipelined `hls::task` firing a word. Its gates compare recordings only, so they
     passed.
   - Rewritten as a `PIPELINE II=1` element stage: a word every cycle, 3 cycles in to out, 32 words in 32
     cycles (was 64).
4. **A stream block costs less in its shell than alone (row 9, calibration context); whether the shell
   cost depends on the width is unmeasured.**
   - In the shell, the dispatcher's job gap / credit firing are 2 / 3 at 2 workers first-free and 4 / 5
     at 4 round-robin; alone they are 3 / 4 and 5 / 5. The arbiter is a cycle less at every point.
   - Applied by function alone, the 32-bit shell table moved `aoa_detect`'s 128-bit DUT pysim a cycle off
     its study model (`test_aoa_dut.py::test_the_system_is_the_study_model`, two pysims: 420 against
     421, ...).
   - Nothing measured the shell at 128 bits. Alone, the width mattered at 2-burst frames (every job gap a
     cycle longer) but not at 1-burst ones (`stream_blocks --spot`). So the shell table is keyed by width
     and frame rather than stretched, and 128 bits keeps the alone table until it is measured. Which `aoa`
     pysim is nearer the RTL is open.
5. **Trace binding** (framework). Vitis 2025.1 named the pool's tasks `stream_dispatch_task_id_U0` /
   `stream_arbiter_task_id_U0`, which none of `load_trace`'s rules matched. It now binds the one unclaimed
   instance whose pins carry `<body>_`.
6. **Unexplained, reported:** with its FFTs on `"words"`, `fft_corr`'s `stream` scenario gives intervals
   264, 264, 265, 264, 263, 264, 264 against the RTL's 264 exactly (Stage 7). It looks like a one-cycle
   wobble of the chain's frame-at-a-time coupling inside the correlator. It was not chased, and
   `fft_corr` keeps `"flat"`.

## What is left, in order

1. ~~**`vitis_fft`'s three XSI gates** (Stage 11)~~ -- **done** on `cleanup-after-ssr-fft`. The check was
   right; `VitisFft` lacked `endpoint_port_widths = True`. Its csynth top always had per-port widths, but
   the system top took every port as the bus width (42 bits at `L = 16`), so a 32-bit input link was
   refused. With the flag, the three gates pass (Vitis HLS / xsim 2025.1). A fast test now lowers the
   system top at `L = 16` and 64.
2. **The shell tables at the widths the examples use.** Measure the arbiter and the dispatcher in their
   shell at 128 bits and 2-burst frames (`stream_blocks --context internal`, extended to those points).
   Then `aoa_detect`'s pools and `os_filterbank`'s arbiter take them, and finding 4's one-cycle question
   is settled against RTL. This needs one command, plus each point added to `INTERNAL_NS` / an
   `EXTRA`-like list for the shell.
3. **`fft_corr` on `"words"`**: trace `stream`'s 263 / 265 intervals (finding 6). Then make `"words"` the
   example's FFT pysim, since its statuses are already within -2 to +1.
4. **The rest of the delay commutator:** `L = 1024`, and the inverse and runtime delay builds, each one
   `ssr_fft_calibrate.py --commutator delay` and one backpressure command. Then extend `gaps.json`'s
   frame-latency gate to the delay build.
5. **`fidelity.py`'s attribution walk:** add a task's previous output on another link to the predecessor
   set (finding 2), so a FIFO server's cross-link wait is not charged to arrival.
6. ~~**Stale records to decide or re-record**~~ -- **done** on `cleanup-after-ssr-fft`:
   - `test_system_top_unchanged`'s digests: the 30 new tops recorded, none of the 386 moved;
   - markov's `routes.json`: re-recorded on this machine with the user's approval (Vivado 2025.1: global
     6,229 LUT, per device 6,259, +0.48%), and its three pages follow;
   - `rf_relayout`'s committed generated files: regenerated and committed, with `bundle_tb.h`.
   - Also: `test_vitis_fft.py` no longer rewrites two packaged `rfsoc4x2_bfm_250mhz` corpora on each run.
7. **A fresh tree should run `-m xsi` with no hand steps.**
   - Nine examples' system DAGs should build their own `include/` and `gen/`, not name them as a source.
   - `mem_copy`'s `CSynthStep` should write the RTL stamp, as the system flow's does.
   - Then a fresh run has none of Stage 11's 82 errors and 29 skips, short of `vitis_fft`'s real error.
8. **The stand-in sink's stalls are burst-level**, so `backpressure.json`'s `pysim` fields do not show the
   stalls. A word-level sink would let the whole `SsrFft` pysim, not just the chain replay, be gated on
   stalled runs.
