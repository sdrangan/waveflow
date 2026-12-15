# Plan: SsrFft's timing in the platform ledger; examples calibrate only their own stages

**Status (2026-12-15): Stages 1-5 MERGED (PR #415, Stage 3 in PR #416). Stages 6-11 done on the lab
machine, on branch `ssr-fft-finish` (PR #417, not merged): see [§4](#4-hand-off-to-the-lab-machine-stages-6-11)
and the report, `plans/ssr_fft_finish.md`.**
Follows `plans/ssr_fft_gap_throughput.md` (merged, PR #414). Measure with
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

**Record (2026-12-15; RTL = the XSI gate's recordings and a traced `test` run, Vitis HLS / xsim 2025.1,
xczu48dr, 250 MHz).** `python -m examples.fft_corr.fidelity`.
- **It did not compose, and not because of the FFT.** pysim was late on every status: +36% at the first
  answer, +161% on `long`, and `stream`'s interval 513 cycles against 264. The same with the FFTs on
  `"flat"` and on `"tasks"`. All three of the example's own stages were store-and-forward, where their HLS
  bodies forward a word a cycle -- `docs/guide/timing_model/composites.md`'s item 3:
  - `rx` read the command's whole burst (`n` frames) before writing its first frame to the FFTs;
  - `mult` read all of `xhat`, then all of `yhat`, then wrote -- a frame of latency, and the two inputs
    serialised (the 513-cycle interval);
  - `tx` wrote the command's `m_out` burst after its last frame and its `Status` after that burst, a
    burst's length late (+3,072 cycles on `long`'s 12-frame command).
- **Made cut-through** with the begun-burst primitives, as `os_filterbank`'s `pre` / `post`: `rx` takes its
  burst at its first word and starts each frame as it arrives, the tag with the frame's last word; `mult`
  starts `z` at both inputs' first words and defers its write (`call_after`, as `SsrFft`'s tasks), so its
  depth is a latency and not a cost per frame; `tx` starts its burst at its first frame's first word
  (`write_pipelined`). With nothing else: every status within -1.3%, `stream` 258 against 264.
- **Then the stages' own cycles** (`fc.STAGE_CYC`), each read hop by hop off traced runs (`test`, `long`,
  `bad_n`: `fidelity.run_rtl`, `work/fft_corr_fidelity/`), each named in the table: `rx`'s first command
  after reset and its header to its WORDS loop; `mult`'s element-loop depth (a latency: the write is
  deferred, or it opened a gap between every frame); `tx`'s tag to `Resp`, `Resp` to data (or, on
  `BAD_N`, to its `Status`), and `Status` to the next command. Every link's gaps then match the RTL's.
- **Result:** every status of `test`, `early`, `bad_n`, `stream` **-6 cycles (-0.13 to -0.22%)**, `long`
  **-15 (-0.26%)**; intervals between statuses exact.
- **Attributed, every cycle.** The -6 is the two FFTs in series, 3 cycles each, the library's own (its
  timing page's table at `L = 1024`): with the FFT's pysim latency +3 (a scratch run, not kept) every
  status of those four scenarios is **exact to the cycle**. `long` then -3: its first command has more
  frames than the tag link's 8, so `rx` stalls on a full tag FIFO until `tx` reads the next tag -- a loop
  through the whole chain, so the FFTs' -6 is counted twice (-12 of the 15). The last 3: at RTL the tag
  write is in the same iteration as the frame's last word, so `rx` holds frame 9's last word for the
  186-cycle stall; pysim moves frames whole and holds frame 10's first -- burst granularity, the limit
  `composites.md` names, not modelled.
- **Gates** (fast, no vendor tools): `test_pysim_timing_is_within_tolerance_of_the_rtl` (every scenario's
  last status, 1%: the user, 2026-12-15) and `test_pysim_streams_commands_at_the_rtl_interval` (264
  exactly).
- **So the FFT records are not what this example needed first**: its error was entirely its own stages.
  What is left is the library's -3 a transform at `L = 1024` (`latency_cycles`' fixed 3 for a stage where
  csynth's depths are 3-5): Stage 2's per-configuration records, or `pysim="words"` at `L = 1024`, close it.
- **The general lesson, for the docs (Stage 5):** a composite whose stages are store-and-forward in pysim
  is not near its RTL -- here +36% to +161% -- and nothing failed: its RTL gates compare words. A new
  composite needs the cycle gate from the start (`composites.md` item 4).
- **What this does not show (the user's question, 2026-12-15).** `STAGE_CYC` was read off the composite's
  own traces, so the gate shows the structure is right (cut-through, the FFT's library timing composing
  with the rest) but the stages' constants were fitted on the whole, not calibrated alone. The stages have
  harnesses for bits only, no timing model and nothing in the ledger. **Stage 1b** below does it the
  intended way.

### Stage 1b. `rx`, `mult`, `tx` calibrated alone, then composed

- Declare each stage's timing as a timed phase (`docs/guide/timing_model/timed_phases.md`), calibrated in
  its own harness at RTL (`harness(fc.ConjMult)` etc. through the system flow), the result a record the
  stage's pysim looks up -- not `STAGE_CYC`.
- Rerun the composite gate with only those (no constant read off the composite). Within 1%: fft_corr
  composes from parts calibrated alone. If not, the difference is the finding (a stage that costs less or
  more in context, `composites.md` item 2's last point).

**Record (2026-12-15; Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz).** Done: **fft_corr composes from parts
calibrated alone.**

- **The harnesses.** Each stage gets its own free-running top (`fft_corr_build.STAGES`), a `calib`
  workload (five commands of 1-3 frames back to back, then `n = 0`) and `add_calib_steps` into the store
  `examples/fft_corr/calib/` (`<stage>_calib_phases`). A stand-alone csynth plus a traced XSI run is about
  a minute a stage.
- **The phases.**
  - `mult`: Pattern 2 with two loads, `lat_x` = `lat_y` = 5, fill 255.
  - `rx`: one phase of two leads to the command's first `x`: `cmd` 7 from the command, `after` 9 from the
    previous command's last `x`.
  - `tx`: one phase of two leads to the Resp (`tag` 2, `after` 2 from the previous Status), `bad` 2,
    `status` 1.
  - Each fit's rows are all equal: no residual.
- **Two framework extensions it needed** (`waveflow/hw/timed_phase.py`, tests in `test_timed_phase.py`):
  - `pipeline(load=(a, b), overlap=k)`: several aligned loads, and a free-running stage whose next frame
    is read while its store leaves.
  - `timeout()` on a phase of several spans that end at one event: leads, each a lower bound; a lead
    whose start has no new transfer (the first command) is absent.
- **The finding that made it transfer.** The first calibration used one span a step (`tx`: tag -> Resp,
  Resp -> z, Status -> next tag). Its rows were 2 to 522 cycles and negative. Alone, a stage's ports carry
  Vitis's register slices, so an input is accepted up to two words before the body reads it, and a span
  from it measures the queue. Declaring what the body waits on (two leads, the envelope) gave constant
  rows. Rule in `composites.md` item 1.
- **The gate.** With only these records and the FFT's platform records, every status is −2 (`bad_n`'s
  last −4, `long` −6 / −5): at most −0.14%, inside the 1% gate. The stream interval is exactly 264, and
  the residual is uniform. Stage 1's constants, read off the correlator, were exact but for `long` −3.
  The −2 is mostly the reset: the correlator's RTL accepts its first word at cycle 2, the pysim driver at
  0. Plus a cycle of the register slices (`mult`'s latency is 5 alone, 6 between the FFTs' FIFOs).
  `STAGE_CYC` is deleted.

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

**Record, part 1 -- the task latencies (2026-12-15; Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz).** Started
here because Stage 1 left exactly the FFT's -3 a transform at `L = 1024`.
- **Where it was.** Every task's hop traced at RTL (`ssr_fft_gaps.trace_task_hops`: each channel's first
  write less the one before, and the two boundary hops), at `L` = 16, 64, 256, 1024, 4096 forward, 1024
  inverse, 64 runtime. The commutators were already exact. **A stage's hop is csynth's pipeline depth**
  (its `PipelineDepth`, 3 to 5), where pysim charged a fixed 4 (3 + its hop); and the ping-pong reorder's
  output hop is `L/R + 3` against pysim's `L/R + 2`. Together they are the whole of pysim's per-length
  constant (0, 0, -1, -3, -5) -- to the cycle.
- **No analytic rule.** On the fixed builds the depths fit a rule (3 for the last stage; 5 when the
  twiddle ROM is in BRAM or the stage's input is 23 bits or more; 4 otherwise), but the runtime build's
  `st1` is 5 where it says 4: they are csynth's choices. So they are measured, per configuration.
- **The record** (`waveflow/dsp/ssr_fft/calib.py`): one `target="timing"`, `source="xsi"` record in the
  platform's module store (`modules/ssr_fft-<key>/timing/records.jsonl`), keyed by the FFT's build
  parameters (its `module_key`, which excludes `pysim`), payload the traced hops and each task's pysim
  latency (`hop - 1`; the input task `hop - 2`). Written by
  `python -m examples.ssr_fft.ssr_fft_calibrate --length ... [--inverse] [--direction runtime] [--reuse]`.
  Seven configurations filed on the packaged `xczu48dr_250mhz_vitis2025_1`.
- **Lookup:** `SsrFft(platform_dir=...)` -- each task's latency from the record, an unmeasured
  configuration refused (`LookupError` naming the command); `None` keeps the analytic latencies. Not a
  build field (changes no hardware).
- **Result:** pysim on the RTL's cycle on **every frame** -- `gaps.json`'s back-to-back, constant-gap and
  random-gap runs at `L` = 16, 64, 256, 1024; the traced runs at 4096, 1024 inverse and 64 runtime (the
  analytic latencies -1 to -5). `tests/dsp/ssr_fft/test_calib.py`.
- **`fft_corr` with it** (its FFTs given the packaged platform): **every status of `test`, `early`,
  `bad_n`, `stream` exact; `long` -3** (Stage 1's burst granularity).
- **Not yet:** the chain depths for `pysim="words"` (still `chain.DEPTHS`), resources and the estimate in
  the record, a DAG step, and the trace-freshness fix. The traces here were each the first traced run of
  their scenario in that root or re-traced the same RTL; the hops agree with csynth's depths and with
  pysim to the cycle, so none is stale -- but the fix is still owed before a fit reads traces unattended.

**Record, part 2 -- the trace freshness and the chain's depths (2026-12-15).**
- **Trace freshness fixed** (`system_dag.SystemXsiStep`): the trace options join the digest it is fresh by
  (only when tracing, so every untraced stamp is unchanged), and a traced run is fresh only while its VCD
  and `hazards.json` exist. `test_turning_the_trace_on_reruns_system_xsi_and_a_lost_waveform_too`.
- **The chain's depths from the same records, no second fit.** The traced hops already in each record give
  them: `hop = group + p + 1` (a pass-through's group 0; a ping-pong's its half, `R*D` or `L/R`), the
  output task's hop a cycle more for the port's slice (`calib.depths_from_hops`, `calib.chain_depths`). The
  two `L = 64` records give back the hand-fitted `DEPTHS` exactly; `chain.DEPTHS` is deleted.
  `chain_for(geo, depths)` takes them; `SsrFft(pysim="words")` reads them from `platform_dir`, or the
  packaged platform when that is `None` (the chain has no analytic fallback), and refuses an unmeasured
  configuration naming `ssr_fft_calibrate`.
- **Coverage it bought, measured:** `pysim="words"` now runs at every configuration on the platform
  (`L` = 16 to 4096 forward, 1024 inverse, 64 runtime). Replayed against `gaps.json` (Vitis HLS / xsim
  2025.1), **every frame's latency and interval at `L` = 16, 64, 256, 1024, 4096** -- back to back, each
  constant gap, random gaps -- comes out exact (`test_chain_gives_every_frames_latency_and_interval`), as
  do the nine `backpressure.json` runs beat for beat.

### Stage 3. Coverage: the lengths the examples use, and the others the library ships

Measure at least the configurations below (`L = 1024` already traced in Stage 1: published here). For each, the gate is the same nine-run replay as
`test_chain.py`: every beat. A miss there is a modelling finding to report, not a refit.

| configuration | used by |
|---|---|
| `L = 1024`, fixed and inverse, ping-pong | `fft_corr` |
| `L = 256` | the largest-`L` ROM path; its own regression history |
| `L = 64`, `sob` | |
| `L = 64`, `lanes` | |

**Status (2026-12-15): done.** All Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz. Each configuration got the
backpressure set: the sink stalling 0, 25, 50 and 75% back to back, then 25 and 50% with random gaps. That
is 6 runs each, 30 new (`examples/ssr_fft/backpressure.json`, `ssr_fft_backpressure.py --inverse / --reorder
sob / --lanes`), every one bit-exact. **The chain replays every input and output beat of all 39 runs**
(`test_chain_reproduces_every_rtl_beat`). Two model findings, both structural rules from the traces and
neither a refit:

- **The output port freezes its writer on an idle cycle too** (fidelity row 29). At `L = 256` and `1024`,
  the stall-25 random-gap run missed by one cycle once, forward and inverse. The reorder stopped reading
  while it had nothing to write: its write to the `axis` port blocks on the slice's ready, where a FIFO
  write between tasks is predicated. The rule is applied to the output task only; applied to every task it
  breaks 9 runs.
- **The stream-of-blocks reorder** (row 30) is a new element of the chain, `SobModel`, built from the lock
  nets (`TraceView.block_events`) of the calibration trace and of two traced reruns:
  - the writer commits a cycle after its last read, and not before the reader has released the previous
    block;
  - the reader takes a block 2 cycles after its commit, and the writer may begin the next block from then;
  - the reader is a pipeline of `p - 2` slots, frozen by a full port slice;
  - **its firing ends only once the port's slice has drained** (Vitis holds a task's done until its `axis`
    slices empty): a cycle after the last output beat, or on it if the sink stalled the cycle before.

  The record's reader latency had charged the writer's block fill (20 against 5). It is now subtracted when
  the record is filed (`latency_from_hops(hops, fill)`), and pysim with the record runs the RTL's `L/R + 5`.
- **Lanes** needed nothing new in the chain: the four lanes move together. `SsrFft` now sets
  `endpoint_port_widths`, so a lanes build's 32-bit input ports lower in the system top. Its csynth top
  always had each port at its own width; the RadixWord builds' nets are unchanged. `pysim="words"` runs
  the lanes boundary, bit-exact and on the RTL's beats (`test_words.py`).

New records: `L = 64` lanes (`ssr_fft-9584e9ba`) and `L = 64` sob (`ssr_fft-f5563b13`), nine
configurations on the packaged platform. `L = 256` and `1024` (forward and inverse) were already filed in
Stage 2. They have their backpressure runs now.

Read with care: the backpressure runs' `pysim` fields. The pysim stand-in sink does not drop TREADY
cycle by cycle. It holds its next burst off by the average stall (`stream_tb.TimedSink.rx_proc`), and
this testbench's sink queue holds the whole run. So at 25-50% stalls pysim's output ends where it would
with no stall, in both `"tasks"` and `"words"`. The chain's replay drives the RTL's own stall pattern, so
the gate is unaffected. Back-pressure exactness in `"words"` holds where the FFT's consumer is a modelled
block, as in `os_filterbank`.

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

**Status (2026-12-15): done.** `STAGE_CYC` is gone. Every stage is timed phases, fitted alone at RTL, and
the bank is composed from those records with nothing read off it: `test` -0.60 / -0.93 / -0.45%, `long`
-0.04 / 0.00 / +0.04% (Vitis HLS / xsim 2025.1). The xfail is removed and the bounds are unchanged. On the
way:

- **The begun-read bug** (framework; fidelity row 27). A span from a read's first word, taken while the
  read was begun and not ended, started at the previous transfer. `post`'s answer span was fitted at 38
  cycles; it is 6. Fixed in `timed_phase.py` (`_held_first`), with a test.
- **Calibration context** (row 28). Alone, a stage's ports are a top's AXI-Stream ports with register
  slices. In the bank they are internal FIFOs, and its loops are 1-2 cycles shorter there (`post`'s
  feedback 22 cycles against 23). Hence the **calibration shell**:
  - `waveflow/hw/shell.py`: `shell_of(cls)` puts a `StreamPass` on every port (`waveflow/streams/passthru.py`;
    numbered copies, so the trace manifest names each);
  - `harness(..., context="internal")`;
  - records carry `context`, and a module inside a composite loads the `internal` one.
- **Fronts 1 and 2 had no record.** `ch` is a template argument, so each is a module of its own. On seeds,
  their first frames went 12 cycles early, and the arbiter's tie (all three at cycle 25 at RTL) broke the
  other way. `OsFront.kernel_name_params = ("ch",)`, and every channel's front is calibrated.
- **The arbiter, the demux.** No change was needed. With the fronts calibrated, the arbiter's order
  matches the RTL's, and each frame's FFT latency is within a cycle of it.

### Stage 5. Docs

- A guide page for `pysim="words"` and the ledger record: what is measured, how to measure your own
  configuration, and what is refused.
- `docs/examples/os_filterbank/index.md`'s pysim table.
- `docs/examples/fft_corr/timing.md`.
- The timing-fidelity rows.
- Only numbers already measured.

**Status: done in PR #415.**

## 3. Questions for the user, answered

1. **`fft_corr`'s pysim bounds.** 1% on every scenario's last status (the user, 2026-12-15; Stage 1).
   `PYSIM_TOL = 0.01` in `tests/examples/test_fft_corr.py`.
2. **`pysim="words"` as the default.** Yes, where the build is modelled and has a record, now that Stage
   3's coverage is in (the user, 2026-12-15). Built in Stage 7.
3. **The packaged platform.** The published records ship in the packaged platform
   (`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`), as Stages 2 and 3 did.

## 4. Hand-off to the lab machine (Stages 6-11)

> **LAB AGENT: START HERE.** Everything above is done and merged. Read it for context, especially
> Stage 3's Status. Your work is Stages 6-11 below, in order. The laptop session that wrote this plan
> stopped at the end of §3.

The user is away for about 8 hours. Make as much progress as you can without them. The aim is to finish
this feature. Expect Stages 6-8 to finish, Stage 9 to be partial, and Stage 11 to run past the 8 hours.
That is fine.

**Read first:**
- `CLAUDE.md`, `AGENTS.md`, and this machine's `CLAUDE.local.md` (the venv, the toolchain, how XSI runs
  here);
- `docs/guide/dsp/ssr_fft/calibration.md` and `timing.md`.

### Rules for the lab stages

- **Branch and PR.**
  - Work on branch `ssr-fft-finish`, cut from main (which must contain `83065a63`, the #416 merge).
  - Make one commit per stage. Push, and open **one PR, which you do not merge**.
  - Run `git push` and each `gh pr ...` as one standalone command.
  - Commit messages end with your model's Co-Authored-By line, and the PR body ends with the Claude Code
    line.
- **Toolchain.** Run one Vitis / Vivado / XSI job at a time, and run the tests serially.
- **Never refit.** Never lower the 250 MHz clock, loosen a gate, change an expected cycle count, or tune a
  constant to make something pass.
  - A miss is a modelling finding: find its cause in the RTL trace (VCD), as Stage 3 did, and record it in
    the timing-fidelity ledger (`docs/evaluation/timing_fidelity/index.md`).
  - If you cannot explain it, report it and move on.
- **Numbers.** Name the tool version next to every number (Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz).
  Docs carry only measured numbers.
- **Generated and ignored files.**
  - Never hand-edit a generated file, and never pack words by hand.
  - `*.json` is gitignored, so add records and JSON results with `git add -f`.
- **Skipped gates.** A skipped XSI gate fails the session (`WANT_XSI_GATES` in `tests/conftest.py`). Edit
  that list only when a gate is genuinely added or retired, with a comment saying why.
- **Keep docs current.** As you go, keep each stage's Status line in this plan, the timing-fidelity
  ledger and the guide pages up to date.
- **Oversized stages.** If a stage turns out much bigger than described, stop at a clean commit, write
  what is left into its Status, and go on to the next stage.

**Known traps (from past runs):**

- **A stale build can fake a pass or a fail.**
  - `*_build --through csynth` can leave the staleness stamp stale. `WAVEFLOW_RESYNTH=1` forces a
    resynth.
  - The calibration cache keys on workload and context, not on RTL. After changing a module's RTL, remove
    its old records or it will not refit.
  - Shrinking a step's sources can leave a consumer's RTL stale.
- **XSI discards the RTL's `$display` text.** Gate on the VCD.
- **The pysim stand-in sink's stalls are burst-level** (Stage 3's Status). So `backpressure.json`'s pysim
  fields do not show the stalls. Only the chain replay drives the RTL's stall pattern.
- **A DAG's pysim step cannot run twice on one system object.** It fails with "wait_any: another reader is
  already waiting". In `-m xsi` this can hit two tests in one process. Rerun the test alone before calling
  it a regression. (Fixed in Stage 10: the second run is fresh, and a change after a run is refused by name.)
- **Windows only:** a long build path makes csynth fail silently. Use a short root, e.g. `C:\wfsc`.

### Stage 6. The environment, and the limited XSI check

1. **Fast suite:** `pytest -m "not vitis and not xsi and not gem5 and not sionna"`. About 24 failures are
   known environment failures on the laptop, so expect some here. Note them; don't fix them.
2. **Limited check:**
   `pytest -m xsi tests/dsp/ssr_fft tests/examples/test_fft_corr.py tests/examples/test_os_filterbank.py`
   - **Why it is needed.** #416 set `SsrFft.endpoint_port_widths = True` (`waveflow/dsp/ssr_fft/hw.py`).
     A system top holding an SsrFft now declares each port at its own width instead of one assumed width.
     For the RadixWord builds that is 128 bits, not 216.
   - The SsrFft nets are unchanged, but those tops and their XSI testbenches regenerate, and nothing has
     checked them at XSI yet.
3. **Triage each failure.** Decide whether it comes from #416, a stale build or the environment, or was
   already broken; to tell, rerun that test alone on `d8e5f274` (main before #416). Fix the ones #416
   caused, in this stage's commit.

**Status (2026-12-15, lab machine nyu-wirelesslab914, Vitis HLS / xsim 2025.1): done; nothing from #416.**
A fresh worktree of main at `de142289` (no build left from earlier runs).

- **Fast suite:** 7,295 passed, 13 failed, 142 skipped, 8 xfailed, 1 xpassed (384 quarantined), 9 minutes.
  Every failure is the environment or was already there, none from #416:
  - `test_system_top_unchanged::test_every_system_top_is_byte_identical` -- pre-existing: the golden digests
    were not re-recorded when #415 (Stage 4) added the `os_filterbank` calibration shells and
    `stream_kernel`'s calibration top -- 30 new cases, and **none of the 386 recorded tops moved**
    (compared case by case), the SsrFft-holding ones included;
  - `test_xsi_workspace_copies::test_there_are_workspaces_to_check` -- a fresh worktree has 2 example XSI
    workspaces, the test wants 3;
  - `test_dse_cg_run_agent` (3) -- `examples/ltbf_cg_mem_dse/data/drops/` is not in the checkout;
  - `test_markov_figures` (2) -- `sync_status.json` and a figure are build products a fresh tree lacks;
  - `tests/mcp/test_init_project.py` (4) -- the interpreter it selects, `/usr/bin/python3.12`, has no `mcp`;
  - `test_retrieval_eval`, `test_usage_index` (1 each) -- the index has no generated code in a fresh tree.
  The run rewrote the two `rfsoc4x2_bfm_250mhz` `vitis_fft` `corpus.csv` files again: restored.
- **Limited XSI check** (34 gates):
  - **The 16 SsrFft gates** (`tests/dsp/ssr_fft/test_xsi.py`), each csynth'd from scratch with
    `endpoint_port_widths`: **16 passed**.
  - **The 18 example gates** (`fft_corr` 11, `os_filterbank` 7) first failed at once, all 18: they run
    with `synth="check"`, and a fresh tree has no csynth RTL (environment). Rerun with `WAVEFLOW_RESYNTH=1`,
    which builds the missing tops: **12 passed, 6 failed** -- `fft_corr`'s `test_rtl_timing_is_exact[test,
    long, stream]` and `test_rtl_streamed_commands_keep_the_frame_rate`, `os_filterbank`'s
    `test_rtl_timing_is_exact[bank, long]`, every one in its scenario's **second** pysim run on one system
    object in that process (`wait_any: another reader is already waiting`, and for `fft_corr` the same
    re-entry seen by the timed phases: `begin_read while transfer 5 is still being read`, `span 'after' was
    open`). That is the known trap, pre-existing. **Each of the six rerun alone: passed.** So `fft_corr`'s
    and `os_filterbank`'s regenerated tops, with every SsrFft port at its own width, pass every recording
    and every pinned cycle (`LAST_STATUS`, the 264-cycle stream interval).
- No fix was needed; nothing to compare on `d8e5f274`. Logs: `work/logs/stage6_*.log` (not committed).

### Stage 7. `pysim="words"` as the default (§3, question 2)

- **The change.**
  - Today `SsrFft.pysim` defaults to `"tasks"` (`hw.py`). The words chain has measured depths only for the
    builds `chain.modelled()` accepts, and refuses the rest.
  - Make the default pick `"words"` where the build is modelled and a record exists for it, and `"tasks"`
    otherwise. An `"auto"` value or resolving the default at elaboration are both fine.
  - An explicit `"tasks"` or `"words"` keeps its meaning.
- **Test.** Run the fast suite, plus the `fft_corr` and `os_filterbank` tests and their pysim gates, and
  report every number that moved.
- **Docs.** Update the guide pages that call `"words"` opt-in.

**Status (2026-12-15): done.**
- **The change.** `SsrFft.pysim` defaults to `"auto"`, resolved when the FFT is built: `"words"` for a timed
  build the chain models (`chain.modelled()`) whose configuration the platform (`platform_dir`, else the
  packaged one) has a record for, `"tasks"` otherwise (`commutator="delay"`, an unmeasured configuration,
  `timed=False`). After the build `fft.pysim` names the one that runs. An explicit `"tasks"`, `"flat"` or
  `"words"` keeps its meaning; a `platform_dir` without the record still refuses the default, as it refuses
  `"tasks"`.
- **One trap, fixed on the way.** `calib.identity` elaborates a fresh `SsrFft` to key it, and a fresh one
  left at `"auto"` looked its own record up again: infinite recursion. The copy is now told `"tasks"`. And
  every instance attribute is structure to the module key (`elaborate._canon`), so a build that does not run
  the chain must carry no `_chain` attribute: with one (`None`) every packaged key moved. Keys are unchanged.
- **What moved: nothing pinned.** The examples name their FFT pysim (`fft_corr` `"flat"`, its own default;
  `os_filterbank` `"words"`), and `SsrFftTB` keeps `"tasks"` (its tests pin each pysim by name, `test_hw.py`
  the per-task one). The fast suite: 7,308 passed, the same 12 failures as Stage 6 less one
  (`test_usage_index`, which now finds generated code). 12 new tests in `test_words.py`; the "unmeasured sob"
  refusal moved from `L = 256` to `L = 16` (Stage 8 measures 256). `fft_corr`'s and `os_filterbank`'s pysim
  gates pass unchanged.
- **For information: `fft_corr` with its FFTs on `"words"`** (`python -m examples.fft_corr.fidelity
  --fft-pysim words`, RTL = Stage 6's recordings, Vitis HLS / xsim 2025.1): every status of the five
  scenarios within **-2 to +1 cycles** (`long` 0 / +1, was -6 / -5 on `"flat"`; `test` 0 / 0 / +1 / +1, was
  -2 each), against `"flat"`'s -2 to -6. Not made the example's default: `stream`'s intervals come out
  264, 264, 265, 264, 263, 264, 264, where the RTL and `test_pysim_streams_commands_at_the_rtl_interval` have
  264 exactly. A one-cycle wobble of the chain's frame-at-a-time coupling inside the correlator, not chased.

### Stage 8. Coverage: sob and lanes beyond `L = 64`

- **What to measure.**
  - Today sob and lanes are measured only at `L = 64`: records `ssr_fft-f5563b13` (sob) and
    `ssr_fft-9584e9ba` (lanes).
  - Measure `L = 256` and `L = 1024` for each, fixed direction, forward, with Stage 3's scripts:
    - `examples/ssr_fft/ssr_fft_calibrate.py --length N --reorder sob` (or `--lanes`) for the record;
    - `examples/ssr_fft/ssr_fft_backpressure.py --length N --reorder sob ...` (or `--lanes ...`) for the
      backpressure runs: stall 0/25/50/75 back to back, plus `--random-gaps` at 25 and 50.
- **The gate** is the beat replay in `tests/dsp/ssr_fft/test_chain.py`: every run, every beat.
  - Check that `chain.modelled()` accepts these lengths: `SobModel` was traced only at `L = 64`.
- **Commit** the new records with `git add -f`, and the runs in `examples/ssr_fft/backpressure.json`.
- **Docs.** Update `calibration.md`'s table and its "not measured" list.

**Status (2026-12-15): done.** Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz throughout. Four records filed on
the packaged platform (13 configurations now), each from a csynth and a traced XSI run of two frames:

| configuration | record | estimated clock (ns) | BRAM_18K | DSP | FF | LUT | output task's latency |
|---|---|---|---|---|---|---|---|
| `L = 256`, `reorder="sob"` | `ssr_fft-942a9d6f` | 2.901 | 40 | 36 | 10,503 | 14,074 | `rr` 5 |
| `L = 1024`, `reorder="sob"` | `ssr_fft-719b2e7b` | 2.901 | 60 | 48 | 25,689 | 22,216 | `rr` 5 |
| `L = 256`, `lanes=True` | `ssr_fft-2ca05ff7` | 2.901 | 34 | 36 | 10,940 | 14,409 | `lanes_out` 2 |
| `L = 1024`, `lanes=True` | `ssr_fft-0c19fb32` | 2.901 | 54 | 48 | 26,526 | 22,703 | `lanes_out` 2 |

Every other task's latency is the ping-pong build's of that length (the transposer and the stages are the
same RTL). The SOB reader's latency is 5 at all three lengths, so `pysim="tasks"`' fixed start-up of 5 holds
measured at 64, 256 and 1024.

- **24 backpressure runs** (4 configurations x stall 0 / 25 / 50 / 75 back to back, then 25 and 50 with
  random gaps), every one bit-exact, filed in `examples/ssr_fft/backpressure.json` (63 runs now). RTL peak
  words in flight: 336-397 at `L = 256` (5.2-6.2 frames), 1,228-1,458 at `L = 1024` (4.8-5.7 frames).
- **The gate:** `test_chain_reproduces_every_rtl_beat` replays **every input and output beat of all 63 runs**
  -- the 24 new included -- through the chain whose depths are the new records'. `chain.modelled()` takes
  no length, and `SobModel`, built from the `L = 64` lock traces, needed nothing at 256 or 1024. No miss, so
  no new fidelity row.
- **Docs:** `calibration.md`'s table (13 rows) and its "not measured" list; `timing.md`'s run count and its
  open item on the SOB start-up; `chain.py`'s docstrings.

### Stage 9. `commutator="delay"`

- **Today.** The calibration builds only the buffered commutators. The word chain does not model the delay
  lines, so a delay build is refused (`calibration.md`, "not measured").
- **Do what Stage 3 did for sob:**
  - add a `--commutator` option to both scripts, threaded the way `--reorder` was;
  - calibrate one delay build at `L = 64`, and trace its backpressure runs;
  - add the delay commutator to the chain as a model read from the traces, as `SobModel` was;
  - extend `modelled()`.
- **Then** `L = 256`, if time allows.
- **Size.** This is the largest stage. Commit whatever is complete and write the rest into its Status.

**Status (2026-12-15): done, `L = 64` and `256`.** Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz throughout.

- **Scripts.** `ssr_fft_calibrate.py` already took `--commutator`; `ssr_fft_backpressure.py` now does too,
  threaded as `--reorder` was (its runs keyed `L{n}_delay...`, its work roots `bp_L{n}_delay...`).
- **Records** (forward, fixed direction, ping-pong reorder): `L = 64` `ssr_fft-12ab6c3f` (2.855 ns, 6
  BRAM_18K, 24 DSP, 8,306 FF, 10,396 LUT) and `L = 256` `ssr_fft-f6fa33e5` (2.901 ns, 14 BRAM_18K, 36 DSP,
  13,335 FF, 15,005 LUT). The delay lines trade block RAM for registers: at `L = 256`, 14 BRAM_18K against
  the buffered build's 34, and 2,702 more FF. Hops `cm0 15, cm1 6` at `L = 64` and `cm0 51, cm1 15, cm2 6`
  at 256, so `p = hop - (R-1)D - 1 = 2` for every delay commutator.
- **12 backpressure runs** (each length: stall 0 / 25 / 50 / 75 back to back, then 25 and 50 with random
  gaps), all bit-exact. RTL peak words in flight 90-105 at `L = 64`, 287-301 at 256.
- **The model, `chain.DelayModel`.** It was not fitted to the traces. It is `cycle_ref.CommutatorTask` (the
  C++ body statement for statement) reduced to timing: ticks in groups of `R*D`, the mode (data, a bubble
  group, idle) decided at each group's start from the input FIFO alone, a data group pausing when no word
  waits, and a word valid on tick `n` iff tick `m - k*D` was a data tick (`m = n - (R-1)*D`,
  `k = (m mod R*D) // D`). That is followed by the rigid pipeline and the freeze rule of any task. Its group
  for the depths is `(R-1)*D`, the ticks from a word in to its first word out.
  - `test_the_delay_commutators_tick_is_cycle_refs` checks it against `cycle_ref` tick for tick
    (`D` = 1, 4, 16; random gaps inside and between groups).
  - `test_chain_reproduces_every_rtl_beat` replays **every input and output beat of all 12 delay runs** on
    the first try; no constant was tuned. Through the whole `SsrFft` (`pysim="words"` in the testbench), the
    stall-0 runs give every frame's input and output time exactly. The stalled runs' `pysim` fields differ
    by the known burst-level stand-in sink (Stage 3's Status); the six `L = 64` runs' `pysim` entries were
    recomputed after the model landed, because the runs were recorded while `"words"` still refused delay.
- **`modelled()`** now accepts every structure the block builds (either commutator, either reorder, either
  boundary), so `pysim="auto"` is `"words"` on a measured delay build. `fft_corr` pins `"flat"` (Stage 7)
  and is unaffected. `test_hw.py` names its pysims and passes.
- **Docs:** `calibration.md` (15 configurations, the "not measured" item), `timing.md` (the word pysim's
  delay element, 75 runs, the default), `parameters.md`'s pysim row, `chain.py` and `hw.py` docstrings.
- **Left:** `L = 1024` and the inverse or runtime delay builds, each one command; `gaps.json`'s
  frame-latency gate is still buffered-only (`test_chain.py` filters it). The delay build's gap rule is
  carried by the replay's random-gap runs.

### Stage 10. Older items from the same arc

- **Timing-fidelity row 21** (`os_filterbank` `post`, 14 cycles at `test`'s end).
  - Stage 4 closed the `test` gate (-0.60 / -0.93 / -0.45%), so this may be resolved.
  - Check it against the RTL, then close it or update it.
- **Row 9** (a pool inside a composite runs 2-4 cycles a firing faster than alone; `plans/stream_dispatch.md`,
  open question 5).
  - Stage 4's calibration shell (`harness(..., context="internal")`, `waveflow/hw/shell.py`) is the tool
    for this, but it has not been applied to the pool.
  - Apply it and measure.
- **`StreamBroadcast`.**
  - Stage 4 found that an HLS body taking one word per firing, unpipelined, runs II=2 into an `axis` port.
    The fix is the `while(1)` PIPELINE II=1 element-stage loop.
  - `StreamBroadcast`'s body has the unpipelined shape and has never been measured.
  - Measure it at RTL. If it is II=2, rewrite it in the element-stage shape and remeasure.
- **A DAG's pysim step run twice on one system object** (Known traps). Fix it only if the fix is small;
  otherwise describe it in the report.

**Status (2026-12-15): done, all four.** Vitis HLS / xsim 2025.1 throughout.

- **Row 21: closed.** `os_filterbank` re-traced (`python -m examples.os_filterbank.fidelity --rtl --timeline
  --attribute`): `test` ends at 1,073 against the RTL's 1,081 (-0.7%), `long` 2,384 against 2,381 (+0.1%).
  The row's own symptom is gone: the last inverse frame's answer starts within 2 cycles of the RTL's. The
  attribution still charges cause C +14 along the RTL's critical path, 13 of it on one hop (frame
  (1,10,2,1)'s answer, 58 cycles after its first word at RTL and 45 in pysim, beside an FFT hop of -19 on
  the same frame). That is the walk's, not pysim's:
  - `post` is a FIFO server, and its outputs around that frame run a steady 5-6 cycles early in pysim (fb
    660 / 654, fb 700 / 694, ans 720 / 714, fb 762 / 757, ans 782 / 777, RTL / pysim), with every gap
    between them equal within a cycle (22 / 22, 2 / 2, 23 / 24, 2 / 2);
  - the answer waits on `post`'s previous output on another link (`fb`), which `fidelity.py`'s predecessor
    set does not include, so the wait is charged to the frame's arrival.
- **Row 9: closed** with Stage 4's calibration shell.
  - `waveflow.streams.rtl.build_block_dag(..., context=)` and `stream_blocks.rtl_spans(..., context=)`
    build a block in its shell.
  - `python -m waveflow.calib.fixtures.stream_blocks --context internal` measures the arbiter and the
    dispatcher there, at 2 and 4 ports, both policies, 32 bits and 1-burst frames. It files each as
    `<component>_internal` (two new components on the packaged platform, converged in two passes, every
    point exact).
  - `timing.attach` gives a block inside a synthesized composite (`phase_context`) the shell table wherever
    it holds the block's points, and the alone table elsewhere. Both shell tables are keyed by width and
    frame (`timing.BASIS_INTERNAL`; the dispatcher's firings now carry them, which its alone table, keyed
    by function, ignores). **Decision:** the first cut keyed the dispatcher's shell table by function, as
    its alone table is. That reached `aoa_detect`'s controller, whose 128-bit dispatchers sit in its
    synthesized top, and moved its DUT pysim a cycle off its study model
    (`test_aoa_dut.py::test_the_system_is_the_study_model`, which compares two pysims). Nothing measured
    the shell at 128 bits, and alone the width mattered at 2-burst frames (a cycle on every job gap) though
    not at 1-burst ones (the fixture's `--spot`). Rather than stretch the table to an unmeasured width,
    the key was widened and the eight points re-measured (the same spans). Which `aoa` pysim is nearer
    the RTL stays open until the shell is measured at 128 bits. `os_filterbank`'s
    arbiter (128 bits, 2-burst frames) and demuxes (no shell table), and `aoa_detect`'s pools, are
    unchanged.
  - In the shell, the dispatcher's job gap / credit firing are 2 / 3 at 2 workers first-free and 4 / 5 at 4
    round-robin (alone 3 / 4 and 5 / 5); the arbiter is a cycle less at every point.
  - The pool at one credit, 40 jobs (`dispatch_timing --pool-fidelity`): 522 cycles against the RTL's 524
    at 2 and 4 workers first-free and 2 round-robin (was 601-602, +15%), 681 against 682 at 4 round-robin
    (was 721). Same workers, same order.
  - Tests: two fast tests (`test_the_shell_tables_cover_the_pools_points`,
    `test_inside_a_composite_a_block_takes_its_shell_table`), the pysim-reproduces test over both contexts,
    and one XSI gate (`test_rtl_decision_cost_is_the_platforms[dispatch4_rr_shell]`, the dispatcher
    re-measured in its shell): `WANT_XSI_GATES` 652 -> 653.
  - **On the way, a trace-binding gap** (framework). Vitis 2025.1 named the pool's two tasks
    `stream_dispatch_task_id_U0` / `stream_arbiter_task_id_U0`. That is neither the prediction, nor
    `<body>_U0`, nor the `<body>_<template args>` prefix, so `load_trace` refused the pool's trace.
    `waveflow/utils/trace.py` now binds the one unclaimed instance whose pins carry `<body>_`, with a test.
- **`StreamBroadcast`: II=2, fixed.**
  - Measured in its own harness at RTL (the gates' part at 100 MHz, 2 x 32 and 3 x 64 bits, the source
    offering every cycle): every word within a burst 2 cycles after the last, on every output.
  - Rewritten as a `while(1)` `PIPELINE II=1` element stage (`stream_broadcast_task.h`, as `StreamPass`'s).
    Remeasured: a word in and out every cycle, 3 cycles in to out (32 words in 32 cycles, was 64).
  - Its two gates and `block_eq`'s four (the one design using it; recordings only, nothing timed) pass at
    RTL. `broadcast.md` updated; timing-fidelity row 31 (a design flaw, closed).
- **The pysim-twice trap: fixed.**
  - Cause: a run moves the identities the stages' calibration records are found by (their counters), so
    the records digest taken after it named other records; the pysim step looked stale and ran the used
    object again.
  - Fix: `freshness.pin_records_digest` keeps the digest a system ran with (`PysimStep.run` pins it), and a
    second run of one object, which can only happen if something it depends on changed since, is refused
    by name ("Build the system again").
  - Test: `test_fft_corr.py::test_a_second_build_in_one_process_finds_pysim_fresh` (fresh the second time;
    refused after a change). Stage 6's six second-run failures were this.
- **Fast suite:** 7,354 passed, 12 failed: Stage 7's twelve known environment failures, nothing new.

### Stage 11. The full XSI gates, last

- Run `pytest -m xsi` on the branch head, with the output written to a log. It takes about 5 hours.
- Triage every failure as in Stage 6. Commit the fixes, and push.

**Status (2026-12-15): done; nothing from this branch or #416, no fix needed.**

- **The run:** `pytest -m xsi` on `98b048fe` (Stage 10's head) with `WAVEFLOW_RESYNTH=1`; Vitis HLS / Vivado
  / xsim 2025.1; 4 h 36 min.
  - 636 gates selected, which with the quarantined ones meets `WANT_XSI_GATES` = 653.
  - **506 passed, 13 failed, 82 errors, 29 skipped, 6 xfailed.** The session gate failed on the 29
    skips.
- **Triage**, each rerun on the branch after building what was missing, and the doubtful ones on the base
  `de142289` (an export):
  - **82 errors and 2 failures: environment.**
    - Nine examples generate `include/` and `gen/` in a hand-run step: `state_toy`, `fir_block`,
      `rf_blk_delay`, `rf_repeat_play` (`rf_circ_play`'s gates), `rf_samp_buf_rx` / `_tx`, `rf_shot_rx` /
      `_tx` and their `_abs` builds.
    - Their gates' system DAG only names `include/` as a source (`Source file not found: .../include`),
      and a fresh tree has never had the step. `state_toy` fails identically on the base.
    - Built by each example's own build (through `csynth`, `csynth_abs` and `pysim`): **every one passed**.
  - **29 skips: environment.** A fresh tree has no csynth RTL (`interleaver`'s `mem_r_stream` /
    `mem_w_stream`, `mem_copy`, `rf_relayout`, `rf_shot_*`, `vitis_fft`) or no pysim result. Built:
    **26 passed**; `vitis_fft`'s three then errored (below).
    - `mem_copy_build --through csynth` resynthesized but writes no stamp. So the snapshot gates read the
      RTL as another checkout's, by the stale stamp an earlier system csynth had left (the known trap).
    - `mem_copy_system_build --through csynth`, which stamps, cleared it, and both passed.
  - **10 failures: environment.** `ltbf_cg_mem_dse` (9) and `test_dse_cg_live` (1).
    - Their drop data is git-ignored (`examples/ltbf_cg_mem_dse/data/`): it is in the main checkout, not
      in a worktree.
    - With it copied in (ignored, not committed; the tarball was not touched), they need Sionna RT
      (`mitsuba`), which this venv lacks. It was not installed, because the venv is shared.
  - **1 failure: pre-existing.** `test_markov_routes::test_a_fresh_run_reproduces_the_documented_area`.
    - A fresh Vivado 2025.1 run gives the global route's opt / synth LUTs as **6,229 / 6,284** against
      the documented 6,233 / 6,286 (FF and BRAM equal).
    - The base gives the same, and markov uses nothing this branch changed.
    - Not re-recorded: which number stands is the user's call.
  - **3 errors: pre-existing,** seen once `vitis_fft` was built. In `test_vitis_fft_xsi.py`:
    `LoweringError: stream link 'in_if_0' (32 bits, a 42-bit net on a 42-bit bus): u_vitis_fft.s_in_0 is
    42 bits, wider than the net`.
    - `system_top._check_net_width` (`323dd224`, 2026-11-28, before #416) rounds the 42-bit port up to
      48 bits and compares it with a 42-bit net.
    - Identical on the base. Not fixed: it belongs to `plans/stream_width_and_views`.
- **After triage, on the branch: 616 passed, 6 xfailed, 14 not passing** (10 environment, for Sionna RT;
  4 pre-existing: markov 1, `vitis_fft` 3).
- **On the way:** `rf_relayout`'s build regenerates four committed generated files
  (`include/rf_*_elem_array_utils.h`, `include/streamutils_hls.h`, `rf_relayout.tcl`). Main's framework
  has moved past them (`read_msg` and the `last` flag, `-Isrc`). They were restored, not committed
  (pre-existing).
- Logs: `work/logs/stage11_*.log` (not committed).

### The report

Write it as `plans/ssr_fft_finish.md` on the branch, and repeat it in your final message:
- HEAD, the machine, the tool version.
- **Per stage:** done / partial / not started, its commit, and its numbers with the tool version beside
  them.
- **XSI, for Stage 6 and Stage 11:**
  - passed, failed and skipped counts;
  - per failure: the test, the error, its cause (#416 / pre-existing / environment / stale), and what you
    did about it.
- Every modelling finding, with its trace evidence.
- What is left, in the order you would do it.
