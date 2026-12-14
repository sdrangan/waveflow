# Plan: SsrFft's timing in the platform ledger; examples calibrate only their own stages

**Status: ACCEPTED 2026-12-15, Stage 1 in progress (branch `ssr-fft-platform-ledger`).** Follows `plans/ssr_fft_gap_throughput.md` (merged, PR #414). Measure with
Vitis HLS / xsim **2025.1** on `xczu48dr` at 250 MHz, and name the version next to every number. One branch,
one PR, a commit per stage.

## 1. Why

`SsrFft`'s cycle model is in the right shape now. `pysim="words"` steps a word-level chain of its tasks
(`waveflow/dsp/ssr_fft/chain.py`), and it reproduces every RTL beat of the nine recorded runs:
- stall 0-75%;
- frames back to back, or with random gaps;
- fixed or runtime direction.

The chain's depths, though, are a table typed into the source (`chain.DEPTHS`). It has two entries,
`L = 64` fixed and `L = 64` runtime, both read from one hand-fitted trace each. Every other build is refused.
That leaves three problems:

- **A user cannot extend it.** Another `L`, the `sob` reorder or the `lanes` input each need a trace, a
  fit by hand, and an edit to the library.
- **It is the wrong place for it.** Measured cycles belong to the platform, as the stream blocks' decision
  tables already do (`components/stream_arbiter_task.decision`, `stream_demux_task.decision`, …) and the
  per-configuration module records (`modules/<snake>-<hash>/module.json`, keyed by
  `waveflow.calib.module_key`). The platform is the one that says "measured with 2025.1 on xczu48dr at
  250 MHz".
- **Examples re-derive library timing.** Each example then calibrates what is not its own. The user's
  direction (2026-12-14): the FFT ships with a harness and a ledger entry on the platform. If its
  parameters have been synthesized, an example looks the timing up, and builds a harness and model only for
  its own tasks (`fft_corr`'s multiply, `os_filterbank`'s front / post).

There is also an open gate. `os_filterbank`'s pysim gate on `test` is **-3.02 / -2.04 / -3.36%** against a
3% bound, marked strict xfail in `tests/examples/test_os_filterbank.py`. On `long` it is
-0.60 / -0.64 / -0.76% against 1%, and passes. `fidelity.py --kind test --attribute` (with the FFT on
`"words"`) puts the residual in the bank's own stages:

| stage | cycles |
|---|---|
| `post` | +26 |
| `front` (block read after the credit) | +17 |
| arbiter decision | +27 |

All three are pysim faster than RTL; the FFT's hops are now -45, because its input arrives early.
`plans/ssr_fft_gap_throughput.md` lists two more small costs, each sized by patching it alone:

- the credit demux charged 4 cycles for 2 on 1-word frames (its table has no 1-word point);
- the runtime FFT's +1 cycle a pass, which the `"words"` chain now carries.

## 2. Stages

**Order (the user, 2026-12-15): composition first.** Before any ledger work, find out whether `fft_corr`
composes: its pysim against its RTL, cycle for cycle, with the FFT modelled as well as it can be today.
Whatever does not compose is found before time goes into the records. That is Stage 1; the ledger stages
follow, renumbered.

### Stage 1. Does `fft_corr` compose?

- **Measure.** Every status and every output burst's first and last beat, pysim against RTL, on all five
  scenarios, with the FFTs on `"flat"` and `"tasks"`. Script `examples/fft_corr/fidelity.py`, as
  `examples/os_filterbank/fidelity.py` does it; the RTL cycles from the XSI gate's recordings.
- **Isolate the FFT.** Trace the `L = 1024` builds at RTL (forward and inverse; `ssr_fft_backpressure.py` at
  `--length 1024`, polite sink and stalled), fit the chain's depths by the same rule as `L = 64`, and run
  `fft_corr` with `pysim="words"`. If the FFT is then exact, what remains is `rx` / `mult` / `tx`.
- **Calibrate the three stages** from a traced RTL run of `fft_corr` (their header and loop-entry cycles,
  as `os_filterbank`'s `STAGE_CYC`), naming each cost.
- **Done when:** every scenario's statuses are within a bound the user sets, with every remaining cycle
  attributed, and a `test_pysim_timing_is_within_tolerance_of_the_rtl` gate in `test_fft_corr.py`. Anything
  that does not compose is reported before Stage 2 starts.

### Stage 2. An SsrFft record per synthesized configuration

- **The record.** A module record `modules/ssr_fft-<hash>/` keyed by `SsrFft`'s resolved parameters
  (`L`, `direction`, `reorder`, `commutator`, `lanes`, widths). It holds:
  - the chain: each task's `p` and group;
  - the latency;
  - the interval law, with `g` per gap;
  - the csynth estimate and resources per task.
- **The harness.** It produces those fields from a csynth and two traced XSI runs: a stalling sink at 50%
  with random gaps, as `examples/ssr_fft/ssr_fft_backpressure.py` does. Put it under `waveflow/dsp/ssr_fft/`
  (`calibrate.py`), on the DAG as a step. A user can run it for their own parameters.
- **Fitting the depths.** The hand fit becomes code: for each task, the smallest `p` that reproduces the
  channel beats of the traced run. A refit of the two existing builds must give back today's `DEPTHS`.
- **Lookup.** `chain_for` reads the record through the platform resolver (the stream blocks' `platform_dir`
  pattern, `waveflow/streams/timing.py`). It refuses an unmeasured build and names the command that
  measures it. `chain.DEPTHS` is deleted.
- **Fix the trace staleness first.** The trace flag is not part of the XSI run's freshness key, so a traced
  run of an unchanged scenario writes no VCD and the fit would read a stale one. The fix: put `trace` in the
  key, and test that a traced rerun writes a fresh VCD.
- **Done when:** `test_chain.py` and `test_words.py` pass from the records alone; the two `L = 64` records
  are published.

### Stage 3. Coverage: the lengths the examples use, and the others the library ships

Measure at least the configurations below (`L = 1024` already traced in Stage 1: published here). For each, the gate is the same nine-run replay as
`test_chain.py`: every beat. A miss there is a modelling finding to report, not a refit.

| configuration | used by |
|---|---|
| `L = 1024`, fixed and inverse, ping-pong | `fft_corr` |
| `L = 256` | the largest-`L` ROM path; its own regression history |
| `L = 64`, `sob` | |
| `L = 64`, `lanes` | |

### Stage 4. `os_filterbank`: calibrate its own stages, and close the `test` gate

- **The demux.** Add a 1-word-frame point to `stream_demux_task.decision` (the platform's table, not the
  example). Remeasure.
- **`front` and `post`.** Calibrate their stage cycles from a traced RTL run, the way `STAGE_CYC` was
  pinned. In particular, `front`'s read after the credit and `post`'s product write, which are the
  attributed +17 and +26.
- **The arbiter.** Check its +27 against its decision table. If the table is right and the RTL differs,
  that is a composition finding to report: a block calibrated alone that does not compose.
- **Done when:** `test` is within 3% on every channel with the xfail removed, and `long` is still within
  1%. No cycles may be absorbed that the attribution cannot name (`plans/osfb_pysim_fidelity.md`'s rule).

### Stage 5. Docs

- A guide page for `pysim="words"` and the ledger record: what is measured, how to measure your own
  configuration, and what is refused.
- `docs/examples/os_filterbank/index.md`'s pysim table.
- `docs/examples/fft_corr/timing.md`.
- The timing-fidelity rows.
- Only numbers already measured.

## 3. Open questions for the user

1. **`fft_corr`'s pysim bounds.** Use the same 3% / 1% as `os_filterbank`?
2. **`pysim="words"` as the default.** Should it become `SsrFft`'s default where a record exists? It is
   exact, and on `os_filterbank` it processes fewer SimPy events than `"tasks"` (5,613 against 8,529,
   counted). Or should it stay opt-in until Stage 3's coverage is in?
3. **The packaged platform.** Do the published records ship there, or does a user's run write a local
   overlay only?
