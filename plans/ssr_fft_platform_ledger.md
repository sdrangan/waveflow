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

## 3. Open questions for the user

1. **`fft_corr`'s pysim bounds.** Use the same 3% / 1% as `os_filterbank`?
2. **`pysim="words"` as the default.** Should it become `SsrFft`'s default where a record exists? It is
   exact, and on `os_filterbank` it processes fewer SimPy events than `"tasks"` (5,613 against 8,529,
   counted). Or should it stay opt-in until Stage 3's coverage is in?
3. **The packaged platform.** Do the published records ship there, or does a user's run write a local
   overlay only?
