# The guide mapped to examples

**Status:** draft, 2026-12-19, for review. Follows stage 7 of `plans/examples_restructure.md`.

**The idea.** Every guide section names **one** example as its worked case: the smallest current design
that shows what the section teaches. An example that no section needs goes to `archive/`: kept for
reference, but out of the sidebar, the knowledge base and the default tests. Where a section has no
current example, a small new one is written when that section is next worked on, not before.

The table was drawn from the links each guide page makes today (a count of `examples/<name>` per page)
and from the review of the 25 reference examples (2026-12-19).

## The verdicts in one place

**Core: keep as each section's worked case**

- **Patterns:** `stream_kernel`, `stream_kernel_mm`, `block_eq`, `state_toy`, `mm_fir`, `markov`,
  `ring_stub`, `bram_access`, `rf_blk_delay`, and `stream_inband` (the one legacy example).
- **Blocks:** `memcpy`, `ssr_fft`, `systolic`, `vecunit`, `cg_pool`, `rf_shot_tx`, `rf_shot_rx`,
  `cpu_sched`, `xbar_profile`.
- **Showcases:** all nine stay. They are for users, and current.

**Keep, but cut down or bring up to date**

- `firblock`: the worked case of the resource-model and platform chapters. Trim its 12 subpages to the
  pattern shape, and fix the link to the old `pysilicon` repository.
- `bram_ring`: the worked case of the BRAM window (an AXI-MM slave view). Switch its readback to the
  in-band `MemRStream`.
- `xbar_profile`: **the interconnect block.** It already profiles AMD's `axi_crossbar` in both modes, SAMD
  (a crossbar) and SASD (a shared bus), at shapes 1x2 to 4x4 and widths 32 and 64: routed area and
  slack, and XSI latency probes (single, burst, pairs in parallel, all to one slave). Missing: its
  records live in an untracked work tier, so publish them into the platform; a default test that renders
  its tables from the committed records; and a check that the pysim crossbar (`AXIMMCrossBarIF`) takes its
  latencies from those records, and models SASD as well as SAMD (not yet checked). The part is `xczu7ev`, the closest the no-cost Vivado
  synthesizes; `xczu48dr` needs a licence.
- `interleaver`: **the stream-of-blocks pattern**, the worked example of both
  `interface/primitive/sob.md` (the interface) and `timing/sob.md` (its trace); `SystolicEngine` uses
  SOBs inside, but as a library block, not a lesson. Collapse its 13 subpages to the pattern shape around
  the SOB (load, compute, store on blocks of BRAM), and move the `MemRStream` unit gate it holds next
  to memcpy.

**Archive**

| folder | why | what must move first |
|---|---|---|
| `regmap` | host-launched; about 47 guide links | the host-launched guide pages point to `stream_inband` |
| `rf_loopback` | superseded by `rf_blk_delay` | rt_sounder imports it; rf_blk_delay's page links its counterexample |
| `simdcore`, `simdcore_cg`, `simdcore_mf` | a frozen core | `docs/guide/dsp/simdcore/` is archived with them |
| `vecmult` | an old build, no tool version on its records | the resource-model chapter points to `firblock` (or a new template) |
| `vitis_fft` | `SsrFft` supersedes it; its records carry no tool version | the `vitis_l1/fft` chapter (6 pages) is archived with it, or kept as "wrapping vendor IP" |
| `rf_shot_loopback` | optional: becomes a page under `rf_shot_rx` | `rf/rfshotbuf` links it five times |

**Write when a section needs it (the gaps)**

| new example | for which section | size |
|---|---|---|
| `stream_blocks`: broadcast, framer, pass, and a demux routing results back by tag, each in a harness | `streams/` (7 pages, today only os_filterbank) | small |
| `var_len`: a kernel whose output length depends on the data (START, items, END as a tagged union) | `schema/python/tagged_union.md`, `systems/command_response.md` | small |
| a timeline and `estimate_system` on `stream_kernel` or `block_eq` | `timing/activity*.md`, `resource/systems.md` | an addition, not a new example |
| the free-running basics: running a simulation, logging, and a VCD of a stream, on `stream_kernel` | `sim/`, `timing/vcd.md`, `timing/axistream.md` | page edits; today they use `stream_inband` |

## The map, section by section

Status: **ok**, the worked case is current; **legacy**, it is the host-launched path (`stream_inband`);
**repoint**, it uses an example due for archiving; **gap**, there is none.

### Concepts and the flow

| section | what it teaches | worked case today | proposed | status |
|---|---|---|---|---|
| `systems/` (17 pages) | architecture, kernels, devices, command-response, the flow, pysim, RTL, verification | stream_kernel, block_eq, markov, stream_kernel_mm, memcpy, os_filterbank | the same | ok |
| `systems/shared_kernels.md` | one kernel, several clients | os_filterbank, ring_stub | ring_stub, cg_pool | ok |
| `systems/library.md` | the library blocks and their records | ssr_fft, systolic, vecunit, cg_pool | the same; memcpy gains adaptor records | ok |
| `flows/units*.md` (7) | module by module: harness, calibration, composing, hostile stand-ins | memcpy, markov, stream_kernel_mm | the same | ok |
| `flows/sequential*.md`, `flows/board_packaging.md` | the sequential flow, board packaging | regmap | stream_inband | legacy, repoint |
| `flows/parametrization.md` | `HwParam` | stream_inband | stream_kernel | repoint |

### Building blocks

| section | what it teaches | worked case today | proposed | status |
|---|---|---|---|---|
| `schema/python/` (8) | fields, lists, arrays, unions, fixed point, complex | snippets, stream_inband | snippets; `var_len` for tagged unions | gap (tagged union) |
| `schema/hls/` (4) | serialization, codegen, test data | none | stream_kernel | gap (a link only) |
| `streams/` (7) | arbiter, broadcast, demux, dispatch, framer, pass | os_filterbank (a showcase) | `stream_blocks` (new); cg_pool for dispatch | gap |
| `interface/primitive/` (5) | FIFO, AXI-Stream, BRAM interface, stream of blocks | bram_access, stream_inband, interleaver | bram_access, stream_kernel, interleaver (SOB) | ok |
| `interface/axi_mm/` (10) | memory adaptors, slave views, crossbar, register maps | mm_fir, memcpy, bram_ring, markov, interleaver | mm_fir, memcpy, bram_ring, markov | ok (bram_ring to update) |
| `memory/` (4) | HwState, MemMgr, MemoryMod | snippets, state_toy | the same | ok |
| `rf/rfdc/` (11) | the converters and their edges | rf_loopback, rf_blk_delay | rf_blk_delay | repoint |
| `rf/rfshotbuf/`, `rf/rfstreambuf/` | the shot and stream buffers | rf_shot_tx, rf_shot_rx, rf_shot_loopback, gates | the same | ok |
| `rf/rfenv/` | the ray-traced channel | rt_sounder | rt_sounder | ok |
| `cpu/` (4) | the processor model | cpu_sched | cpu_sched, its accelerator made free-running | repoint (it imports regmap) |

### DSP blocks

| section | worked case today | proposed | status |
|---|---|---|---|
| `dsp/ssr_fft/` (8) | ssr_fft | ssr_fft | ok |
| `dsp/systolic/` (4) | systolic | systolic | ok |
| `dsp/vecunit/` (10) | vecunit, vecunit_cg, vecunit_mf | the same | ok |
| `dsp/simdcore/` (3), `dsp/legacy/` (2) | simdcore, simdcore_cg, simdcore_mf, mimo_cg | archive with the code | archive |
| `vitis_l1/fft/` (6) | vitis_fft | archive, or keep as the vendor-IP case | decide |

### Code generation and HLS

| section | what it teaches | worked case today | proposed | status |
|---|---|---|---|---|
| `comp_codegen/freerunning*.md` (3) | a free-running kernel and composite in HLS | snippets/toy, memcpy, block_eq | the same | ok |
| `comp_codegen/` host-launched pages (`hostactivated`, `host_launch`, `testbench`, `automatic`, `codegen`, `interface`, `structure`) | the host-launched kernel and its sequential testbench | regmap (20 links) | stream_inband; the pages under Legacy flows | legacy, repoint |
| `comp_codegen/rtl_module.md` | a module realized as Verilog | bram_access | bram_access | ok |
| `comp_codegen/xsi_tb.md` | the XSI testbench | state_toy | state_toy | ok |
| `custom_hooks/` (9) | hand-written bodies: block, stream, complex, body-only | regmap, stream_inband, block_scale, fft_corr, firblock | the host-launched hooks under Legacy; complex stays on fft_corr and firblock | legacy, repoint |
| `vectorization/python/` (6) | lane packing in Python | snippets/basic_vec | the same | ok |
| `vectorization/hls/` (6) | loop patterns for HLS bodies | mm_fir, markov, fft_corr | the same | ok |

### Timing, resources, calibration

| section | what it teaches | worked case today | proposed | status |
|---|---|---|---|---|
| `timing/` trace pages (`trace_steps`, `trace_pitfalls`, `aximm`, `activity`) | RTL traces and bursts | memcpy, snippets/timing | the same | ok |
| `timing/vcd.md`, `axistream.md`, `cosim_timing.md` | a cosim VCD of a stream | stream_inband | stream_kernel (an XSI trace) | legacy, repoint |
| `timing/sob.md` | a stream of blocks | interleaver | interleaver (cut down) | ok |
| `timing/activity_trace.md` | pysim and RTL activity side by side | stream_inband | stream_kernel or block_eq, with a timeline | repoint |
| `timing_model/` (14) | timed phases, fitting, composites, the mem-stream residual | stream_inband, os_filterbank, memcpy, fft_corr | stream_kernel for the phase and fit pages | repoint (fit, timed_phases) |
| `calib/` (8) | records, models, the corpus | vecmult (one link) | memcpy or ssr_fft | repoint |
| `resource_model/` (9) | fitting and predicting resources | vecmult (9 links), firblock | firblock, or a new template | repoint |
| `resource/` (5) | csynth reports, composites, systems | firblock, markov, mm_fir | the same, plus `estimate_system` on block_eq | gap (estimate_system) |
| `platform/` (5) | platforms and their records | memcpy, firblock | the same | ok |

### Tools

| section | worked case today | proposed | status |
|---|---|---|---|
| `build/` (13) | stream_inband (12 links), markov, memcpy, vecmult, interleaver | stream_inband for the Vitis/TCL pages (legacy); `sweep.md` from vecmult to ssr_fft or systolic | repoint (sweep) |
| `sim/` (7) | stream_inband, memcpy | stream_kernel | repoint |
| `ai_tooling/`, `dse/`, `installation/`, `developer/` | no example needed | none | ok |

## What it costs

- **Archive** (mechanical, a session): move the folders to `archive/`, exclude them from the sidebar,
  the knowledge base and the default tests, and repoint links with the stage-7 script. First,
  rt_sounder off rf_loopback and cpu_sched off regmap: a session each.
- **Repoint the legacy pages** (a session): the host-launched pages move under Legacy flows and point
  to `stream_inband`.
- **Repoint the basics to `stream_kernel`** (sim, timing VCD, parametrization, timing-model fit): page
  edits, a session or two. Some need a trace run of stream_kernel at RTL (Vitis 2025.1, on your machine).
- **Resource model** off vecmult: firblock already has a resource fit (`resource_fit.md`); if not enough, a small template.
- **New examples** (`stream_blocks`, `var_len`): a session each, when their sections are worked on.

## Decided (2026-12-19)

1. `vitis_fft` and its six-page chapter were to be archived. **Reversed the same day** (see *Archiving*
   below): `SsrFft` is checked against it, so it stays as the vendor-IP block.
2. `rf_shot_loopback` stays as it is; its references to `rf_loopback` go.
3. The host-launched codegen and hook pages move under Legacy flows and point to `stream_inband`.
4. Blockers and archiving first, then the gaps chapter by chapter. Runs that need the lab's licensed
   Vivado are in `plans/lab_runs.md`.

## What starting found

- **cpu_sched** is off regmap: its accelerator is its own module (`examples/cpu_sched/accel.py`),
  behaviour unchanged.
- **Every other archive candidate is a fixture.** Tests and even package code import them:
  - `regmap`: 16 test files (codegen check, hw testbench, regmap, host-activated, board packaging,
    kernel resources, frames, usage index), `waveflow/build/resource_steps.py`, three snippets.
  - `vecmult`: 11 test files (the sweep, calibration tiers and keys, documented numbers) and
    `waveflow/calib/device_rules.py`, `vitis_model.py`.
  - `vitis_fft`: `waveflow/vitis_l1/rtl.py`, `testbench.py`, `waveflow/simulation/stream_tb.py`.
  - `rf_loopback`: `rt_sounder` (its DUT and RTL), five test files, the RF gates' prose.
  - `simdcore*`: only `tests/simdcore/` and its own example tests: the one clean case.
  So moving their code out of `examples/` breaks tests and the package. **Archive should mean the
  docs**: their pages leave the sidebar and the knowledge base (to `docs/archive/`, unpublished), the
  catalog marks them archived, and the code stays where it is as the fixtures it has become, until
  each fixture is replaced. `simdcore*` can go whole.

## Archiving (2026-12-19)

Decided with the user: archive the code too, not only the pages, since code also occupies tests. A
top-level `archive/` keeps each file at its original path (`archive/README.md`); tests of an archived
example go with it, and a test that used it as a fixture for a feature still in use gets a fixture of
its own under `tests/fixtures/`. Order: simdcore, vitis_fft, vecmult, regmap, rf_loopback.

- **simdcore**: archived whole (package, HLS body, three examples, tests, guide pages).
- **vitis_fft: kept.** `SsrFft`'s bit-exact model is `waveflow.vitis_l1.fft` / `cxquant` / `twiddle`;
  `tests/dsp/ssr_fft/test_hw.py` and `test_xsi.py` check it against `VitisFft`'s testbench and golden;
  its guide pages and `ssr_fft_figures.py` compare against `VitisFft`'s calibrated records; and
  `os_filterbank` imports `cxquant`. It stays as the vendor-IP block (the catalog's `vendor-ip`
  pattern). Only the unused Vitis BLAS `gemv` model (`gemv.py`, `fixed.py`, `tests/vitis_l1/gemv/`) was
  archived.
- **vecmult, regmap, rf_loopback: stopped, not archived.** Each is the worked example a guide
  chapter is written on, not a leftover:
  - `vecmult`: the resource-model chapter (9 pages quote its measured fits), `build/sweep.md`, and the
    calibration golden tests' corpus (`tests/calib/golden/`, `device_rules.py`, `vitis_model.py`);
  - `regmap`: about 20 pages (host-launched codegen, custom hooks, the sequential flow, board
    packaging with its notebooks) and 8 test files that use `SimpFun` as a fixture;
  - `rf_loopback`: the RF converter chapter (rules, fidelity, quickstart, converter, sampling) and the
    numbers `test_documented_numbers.py` recomputes from it; `tests/build/test_system_xsi.py` uses it
    as the system-flow fixture.
  Each is archived when its chapter is reworked onto its replacement (resource model onto `firblock`
  or a new template; the host-launched pages onto `stream_inband`; the RF converter chapter onto
  `rf_blk_delay` and the shot buffers), with its test fixtures moved to `tests/fixtures/` then.
- **vecmult: archived (2026-12-19)**, with the resource-model chapter reworked onto `firblock`.
  `MemArray` retired with it: memory is counted in `DesignStructure` with plain calls to the device
  rules (`bram_estimate`, `fifo_blocks`, `lutram_luts`), and `bram_estimate` now lays out an UltraScale+
  array in its cheapest shape, the systolic engine's measurements (Vitis HLS 2025.1, xczu48dr), so
  `engine_bram18` and the framework share one rule. Its 16 records are the fixture
  `tests/fixtures/calib/zynq7020_vecmult/` (the negative integration term). The skill
  `waveflow-performance` suggests the basis terms. New resource measurements go on the RFSoC part;
  `fir_block`'s records stay on xc7z020 until its sweep is re-run there.
- **aoa_detect's earlier study (C = 8): its gates archived (2026-12-19).** The paper is the C = 12
  site; the C = 8 study (models v1 to v3) is a record on its five "Earlier study" pages. Its 57 XSI gates
  and three HLS test files went to `archive/tests/examples/` (`WANT_XSI_GATES` 654 -> 597): a quarter of
  the aoa group, the one that bounds a parallel `-m xsi` run, and about 7 GB of build folders. The code
  stays (shared, `C` a parameter); its C = 8-only scripts (`dut_system`, `dut_build`, `dut_real`,
  `dut_designs`, the `*_system_build` scenarios at C = 8) can follow if nothing at C = 12 needs them.
