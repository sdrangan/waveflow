# Plan: SsrFft's throughput after a gap -- buffered commutators

**Status: ACCEPTED 2026-12-14 -- build fix 5 (buffered commutators), in the stages of "The work" below.
Stages 1 and 2 passed 2026-12-14 (Record, at the end).**
Proposed 2026-11-22 and parked; found by `plans/osfb_pysim_fidelity.md` (cause A, Sections 5-6 of its
record), where the pysim *model* of today's behaviour was built. This plan is the hardware fix. The
2026-12-14 revision added fix 5 and reranked; the findings and the mechanism below are unchanged.

**The decision (the user, 2026-12-14):** accept a fixed extra latency on every frame for `L/R + g` at every
gap. **Keep timing closure at 4 ns**: if the fix cannot close, fall back (fix 3); do not lower the clock.

## The finding (lab machine, Vitis / xsim 2025.1, `SsrFft` alone, every frame bit-exact)

At `L >= 64` the RTL's interval between frames, for a gap of `g` idle cycles before a frame, is piecewise:
`L/R` at `g = 0` (back to back, as designed), and `max(2L/R, L/R + g)` for `g >= 1` -- so **any gap from 1 to
`L/R` costs a whole frame time** (the max form alone would wrongly give `2L/R` at `g = 0`). Exact and deterministic (constant and random gaps, `L = 64, 256, 1024`). Set by the last transposer
commutator (`tp{S-2}`, block size `L/16`): its input frame stretches to `2L/R - L/16` cycles, and every
stream after it carries a frame every `2L/R`. At `L = 16` there is no throughput loss (an arrival-phase
latency jitter of 40-43 cycles instead). `L = 4096` not yet measured.

*Update (lab machine, 2026-11-22, `plans/osfb_pysim_fidelity.md` Section 6):* `L = 4096` is measured since -- the
same rule, exact on every constant gap and 23 of 23 random intervals, set by `tp4`. And at `L = 16` constant
gaps of 1-3 cycles do cost throughput, a little: the RTL alternates intervals of 8 and 4 at a 1-cycle gap
(68 cycles over 11 frames against 55 for `L/R + g`); on random gaps its total is `L/R + g`'s.

**What it costs at `L = 1024`, `R = 4`** (a frame is 256 cycles, 1.02 µs at 250 MHz):

| gap before a frame | RTL interval | ideal `L/R + g` | throughput lost |
|---|---|---|---|
| 0 | 256 | 256 | none |
| 1 | 512 | 257 | ~50% |
| 16 | 512 | 272 | 47% |
| 128 | 512 | 384 | 25% |
| >= 256 | 256 + g | 256 + g | none |

Random gaps (a third 0, the rest uniform 1..512): RTL 9,587 cycles against the ideal 8,299, +15.5%. In a
shared-FFT loop whose frames arrive a cycle or so apart -- `examples/os_filterbank`, where `pre` leaves at
least a cycle -- the FFT runs at **half its rated throughput**.

## Why it matters

A shared FFT is the pattern Waveflow teaches (`docs/guide/systems/shared_kernels.md`, `os_filterbank`), and a
shared FFT seldom gets its frames back to back. The FFT's documented interval, "`L/R`, by construction"
(`docs/guide/dsp/ssr_fft/timing.md`), holds only back to back. The FFT-sharing evaluation problems in
`plans/dse_matrix_sched.md` Section 11 (spectrum sensing, delay-Doppler) depend on it.

## The mechanism (read from `ssr_fft_commutator_task`, `waveflow/dsp/ssr_fft/src/ssr_fft_tasks.h`)

A commutator ticks in **groups of `R*D` ticks** and decides each group only at its first tick: **data** if a
word is waiting; a **bubble group** if the last group was data ("one is always enough to push a group's tail
out"); idle otherwise. A bubble group runs all `R*D` ticks even if data arrives meanwhile, because the switch's
slot is a function of the tick count, so a frame can start only at a group boundary. The flush is deliberate
-- an isolated frame must leave without a next one pushing it (the shared-kernel return-path rule) -- but it
is a whole group long. For the **last transposer commutator** `D = L/16`, so a group is `R*D = L/R` ticks,
**exactly a frame**: a frame missing the boundary by one cycle finds a frame-long bubble group committed, hence
`2L/R`. Earlier commutators have smaller `D` (shorter bubble groups, smaller stretch, as traced); at `L = 16`
the only one has `D = 1` (a 4-tick group: the arrival-phase jitter). Inside a data group a missing word only
stalls (no tick), so gaps *within* a frame cost only the gap.

The vendor core is no counter-example. `VitisFft`'s commutators run a fixed window per call and so pay a drain
on every frame -- 2.5 `L/R` at best, 7.5-10 `L/R` as `VitisFft` calls it -- with a latency that depends on
arrival phase (`docs/guide/vitis_l1/fft/index.md`). It is the same tension any delay-line commutator has when
its input stops: *stall* (a gap costs only the gap, but a lone frame's tail never leaves) or *flush with
bubbles* (the tail leaves, but data cannot enter mid-flush). Neither FFT in this repository reaches
`L/R + g`; fix 5 is meant to, and is unproven until measured.

## Fix 5, the chosen one: buffered commutators (added 2026-12-14)

The flush exists only because a delay-line commutator releases a frame's tail when *more ticks* push it, and
ticks carry the phase. Replace the delay lines by a **ping-pong buffer of one group** (`R*D` words):

- **write side**: each arriving word into the filling half, at its natural address; no word, nothing happens
  (a gap stalls, it never ticks);
- **read side**: when a half is complete, read it out transposed, one word a cycle -- output lane `l` of slot
  `k` takes input lane `(k - l) mod R` (the switch the delay-line body already has) -- while the next group
  fills the other half.

Then there is no flush (the read starts when the group is complete, not when more input arrives), no phase
(every group starts at word 0 of its half), a gap of `g` costs `g`, and **the latency is fixed** -- it does not
depend on arrival phase, so the pysim stays exact (fix 4 and the vendor core lose that).
*Corrected 2026-12-14 (Stage 1):* the `R` samples of an output word come from **one** input lane, not `R`
(`model.block_transpose_index`: output slot `j`, lane `l` is input slot `l`, lane `j`), so a buffer
partitioned by input lane would collide on every read. The banks are **skewed**: sample (slot `i`, lane `j`)
in bank `(i + j) mod R`, at word `i*D + e`. A write rotates the input word by its slot, a read rotates by
the output slot, each bank at its own address `{l, e}`: still two counters, and the two rotations are
today's switch. The pattern is in the repository already: the reorder buffer is a
ping-pong between two tasks (`reorder="sob"`, a `stream_of_blocks`) or inside one (`reorder="pingpong"`),
bit-exact and closing at 4 ns.

**What it costs (estimated from the block sizes; to measure):**

| | delay line (today) | buffered |
|---|---|---|
| latency, one commutator | `(R-1)*D` | `R*D`: `D` more |
| memory, one commutator | `12*D` samples | `2*R*R*D = 32*D` samples (~2.7x) |

Commutator block sizes (`Geometry.transposer_ds`, `stage_d(s)`, `model.reorder_d`):

| L | tp | cm | rc | added latency, all buffered (`sum D`) |
|---|---|---|---|---|
| 64 | 1, 4 | 4, 1 | 4 | 14 |
| 256 | 1, 4, 16 | 16, 4, 1 | 16 | 58 |
| 1024 | 1, 4, 16, 64 | 64, 16, 4, 1 | 64 | 234 (+18% on 1,276) |
| 4096 | 1, 4, 16, 64, 256 | 256, 64, 16, 4, 1 | 256 | 938 |

**Every large commutator must be converted, not just `tp{S-2}`.** At `L = 1024`, `tp3`, `cm0` and `rc` all have
`D = L/16`: each commits to a frame-long bubble group, so converting `tp3` alone most likely moves the loss
to `cm0`. Converting only `D >= 16` saves almost no latency (224 of 234 at `L = 1024`), only the BRAM of the
small ones; decide that from measurement.

**Timing closure (judgment, to check by csynth first):** the decision logic gets *simpler* -- the writer stores
when a word arrives, the reader waits on a "group complete" handshake; nothing like the sample count that once
cost 1.3 ns sits in a decision path. The read side's lane select is today's switch. The risk is
`examples/fft_corr`: csynth's estimate there is 2.901 ns against the 4 ns clock less 27% uncertainty, slack
+0.02 ns; the new tasks must stay under 2.901 ns or fft_corr misses.

## Fixes, ranked (revised 2026-12-14)

1. **Fix 5, buffered commutators** -- the chosen fix, above.
2. **Fix 3, defer the flush by `W`** -- the fallback if fix 5 cannot close at 4 ns or costs too much BRAM.
   Covers the gaps the known designs have (1 cycle in `fft_corr` and `os_filterbank`) with `W` of 8-16.
3. **Fix 1, feed the FFT back to back** -- still good practice, but it cannot remove a gap that is in the data:
   in `fft_corr` the in-band command word *is* the gap (the input carries one word a cycle).
4. **Fix 2, shorten the flush** -- only 512 to 448 at `L = 1024`. Dropped.
5. **Fix 4, start a frame at any tick** -- a redesign that loses the fixed latency. Dropped.

## Fixes as first ranked (2026-11-22; superseded by the revised ranking above)

1. **Feed the FFT back to back -- no FFT change.** Throughput is lost only when the FFT is the bottleneck,
   and then frames are waiting: the gap comes from the stage in front. In `os_filterbank`, `pre` spends a cycle
   or more a frame deciding (reading `m_sel`, writing `s_dir` and the tag). Overlap that with the end of the
   previous frame and the gap is 0 whenever a frame waits (`docs/guide/vectorization/hls/loop_optimization.md`:
   "do not decide, compute and commit in one iteration"). When nothing waits the FFT is not the bottleneck, and
   a gap costs only latency (up to `L/R`). Cheapest, probably sufficient; becomes a guide rule: whatever feeds
   `SsrFft` keeps it back to back when a frame is ready.
2. **Shorten the flush (HLS).** The tail is out after `(R-1)*D` bubble ticks, not `R*D`; everything inside is a
   bubble then, so the commutator can return to a group boundary and take a waiting frame. Worst case at
   `L = 1024`: 448 cycles instead of 512 (~12%). Keep it a fixed tick count: a count of samples inside once
   cost 1.3 ns of slack at 250 MHz (the body's comment). The pysim cycle reference (`cycle_ref.CommutatorTask`)
   changes with it, statement for statement.
3. **Defer the flush with a timeout `W`** (a build parameter): at a boundary with nothing waiting, wait up to `W`
   cycles before committing to a bubble group. Gaps up to `W` cost only the gap, but an isolated frame leaves `W`
   later -- `W` added to every feedback pass in a loop -- and gaps just over `W` still pay the full group. For a
   design that knows its gap pattern, not a default.
4. **Start a frame at any tick** (a rotation offset tracked through the transpose): a redesign, and the road
   to the vendor core's arrival-phase jitter. Not recommended.

Do 1 first; 2 if a design cannot keep its feeder back to back.

## Two fixes, to compare (as first written; superseded by the ranking above)

1. **The design pattern (no FFT change).** The loss needs a gap; a producer that holds the next frame whole
   and starts it the cycle after the previous one ends gives `g = 0`. Check whether `os_filterbank`'s `pre`
   (and the arbiter in front of it) can feed the FFT back to back when a frame is waiting, and what that
   costs (a frame of buffering, a cycle of decision). If it works, it is a rule for the shared-kernel guide:
   "feed a streaming unit back to back".
2. **The FFT's HLS.** Make `tp{S-2}` (and any other commutator with the same behaviour) accept a frame that
   follows a gap without losing a frame time -- the interval `L/R + g`. Read the commutator's body and its
   csynth schedule first: why a gap makes it wait for a full window. The usual cause is a loop that restarts
   per frame and only re-enters at its window boundary; the fix keeps the window running across the gap.
   Then: the gap sweep at every `L` (16 to 4096), the back-to-back interval and latency pins unchanged, every
   frame bit-exact, resources and timing at 250 MHz on `xczu48dr` (the RFSoC probe), the pysim model and
   `timing.md` updated to the fixed hardware.

Do 1 first (cheaper, and it may be enough); do 2 if a design cannot keep its producer back to back.

## The work (fix 5), in stages -- each stage's gate before the next

Vitis / xsim **2025.1**, `xczu48dr` at 250 MHz; name the version beside every number. One branch, one PR,
a commit per stage.

**Stage 1 -- one length, behind an option.** A buffered commutator task (or writer + reader pair, following
the reorder's `sob` / `pingpong` pair -- pick one and say why) for every commutator, selected by a new
`SsrFft` build option (e.g. `commutator: str = "delay"` / `"buffer"`), **default `"delay"`**, so every existing
number and gate is unchanged. A string option must be in the build fields or the harness copy drops it (see
the `reorder` option). `cycle_ref.CommutatorTask` gets its buffered twin, statement for statement, gated
against `model.commute` as today's is. At `L = 1024`, RTL:
- interval `L/R + g` at constant gaps 0, 1, 16, 128, 255, 256, 384, and on the existing random sweep;
- every frame bit-exact against the model;
- latency of an isolated frame = today's + `sum D` (234), and **independent of arrival phase** (the same
  check as `timing.md`'s "It does not depend on arrival phase");
- csynth: every loop II = 1; timing estimate per task, none above 2.901 ns; BRAM / DSP / FF / LUT against
  the delay-line build.

**Stop rule:** if the estimate cannot be held at or under 2.901 ns (fft_corr's critical) without lowering the
clock, stop, record why here, and build fix 3 instead. If BRAM grows past what `fft_corr` (three FFTs)
can hold on `xczu48dr`, record it and try converting only `D >= 16`.

**Stage 2 -- every length.** The same sweep at `L = 16, 64, 256, 4096`, including `L = 16`'s arrival-phase
intervals (row 19 of `docs/evaluation/timing_fidelity/index.md`: say what they become, do not assume).
The pysim: drop the `max(2L/R, L/R + g)` rule (`plans/osfb_pysim_fidelity.md` built it) for the buffered
build; a commutator's latency becomes `R*D` plus its pipeline. pysim against RTL per frame.

**Stage 3 -- the default, and the users.** If stages 1-2 hold, make `"buffer"` the default (or say why not).
Re-measure and re-pin what changes: `examples/ssr_fft` (`measured.json`, latency table in
`docs/guide/dsp/ssr_fft/timing.md`), `examples/os_filterbank` (its FFT busy fraction and end cycles; today
39-48% busy, ends at 1,067 / 2,424), `examples/fft_corr` (`LAST_STATUS` pins, resources, estimate).
In `fft_corr` add a scenario that is a stream of one-frame-pair commands and show at RTL it runs at about
257 cycles a command (today about 512).

**Stage 4 -- the docs, from the measurements.** Nothing may still teach the gap rule as a property of
streaming FFTs; where it is described at all, it is the old delay-line commutator's flaw and its fix.
- `docs/guide/dsp/ssr_fft/timing.md`: the interval and latency sections, from Stage 2.
- `docs/evaluation/timing_fidelity/index.md`: rows 11, 13 and 19, and `os_filterbank` cause A -- closed with
  this fix, the numbers before and after.
- `examples/os_filterbank` pages; `docs/guide/systems/shared_kernels.md` if it states the rule.
- `docs/examples/fft_corr/`: `timing.md` (rewritten: a gap of `g` costs `g`); learning objective 5 in
  `index.md` (frames still stream; a gap now costs its length, not a frame); drop "each command costs one
  frame more", the advice to move the command onto a second stream, and the gap-rule reasoning in
  `architecture.md`'s 128-bit exercise; `mult.md`'s argument for no frame loop -- keep it only if it still
  holds when one idle cycle costs one cycle; the numbers table re-measured.
- `docs/guide/dsp/ssr_fft/architecture.md`: the commutator section describes the buffered form.

## Done when

- At RTL, the frame interval is `L/R + g` for every gap at `L = 64 ... 4096`, constant and random gaps; every
  frame bit-exact; isolated-frame latency fixed and as predicted.
- Timing estimate at or under today's (2.901 ns in `fft_corr`) at 250 MHz; latency and resource cost stated.
- pysim models the buffered FFT and matches the RTL per frame; gates (`-m xsi`, fast suite) pass.
- `fft_corr`'s one-frame-pair stream runs at about 257 cycles a command at RTL; the docs above are rewritten.
- Or: the stop rule fired, its reason recorded, and fix 3 built in its place under the same checks.

## Record

### Stage 1 (2026-12-14) -- `L = 1024`, behind `SsrFft(commutator="buffer")`: passed

**Built.** `ssr_fft_commutator_buf_task` (`src/ssr_fft_tasks.h`): **one free-running task, the ping-pong inside**,
the shape of `reorder="pingpong"`, not a `sob` writer / reader pair -- a single-firing `sob` reader hands its
lock over once a block (the reorder's: `L/R + 3` a frame), and here a block is a group, as short as 4 words
(`D = 1`). Banks skewed (the correction in "Fix 5" above). Only the intra-iteration dependence on the banks is
declared false; the inter-iteration one is left to the scheduler, because it is real at `D = 1` (the word
written last is read on the next cycle) -- csynth still reaches II = 1. Its twin
`cycle_ref.BufferedCommutatorTask`, gated against `model.commute` with and without gaps
(`tests/dsp/ssr_fft/test_model.py`). The option: `SsrFft.commutator`, default `"delay"`, in `build_fields`;
through `hls.task_instances` (task kind `commutator_buf`), `FftBuild`, `rtl.generate`, `SsrFftTB`. pysim: the
buffered build has no `GapRhythm`, latency `4D + 3` (untrimmed; Stage 2 trims it against RTL). Gate:
`tests/dsp/ssr_fft/test_xsi.py`, the buffered build at `L = 64` (4 gates; `WANT_XSI_GATES` 642 -> 646).

**Measured** (`python -m examples.ssr_fft.ssr_fft_gaps --lengths 1024 --commutator buffer delay`, recorded in
`examples/ssr_fft/gaps.json`; Vitis HLS / xsim **2025.1**, `xczu48dr` at 250 MHz, ping-pong reorder, `RadixWord`
boundary, fixed direction; both builds measured the same day by the same script):

| gap before a frame | delay line: interval | buffered: interval | `L/R + g` |
|---|---|---|---|
| 0 | 256 | 256 | 256 |
| 1 | 512 | **257** | 257 |
| 16 | 512 | **272** | 272 |
| 128 | 512 | **384** | 384 |
| 255 | 512 | **511** | 511 |
| 256 | 512 | 512 | 512 |
| 384 | 640 | 640 | 640 |
| random, 24 frames (total) | 9,587 | **8,299** | 8,299 |

- **Interval: `L/R + g` on every interval of every run**, constant and random (excess 0 everywhere; the delay
  line's random run: excess up to 222 a frame).
- **Bit-exact**: every frame of every run, both builds.
- **Latency: 1,497 cycles, every frame of every run** (first input beat to last output beat), so it does not
  depend on arrival phase. The delay line: 1,276 back to back, and 12 different values (1,276 .. 1,531) over
  the same runs. Added: **221**, not the predicted 234 (`sum D`): the buffered tasks' pipelines are shallower
  (depth 2-3 against 4-5, below), ~13 cycles over the nine commutators.
- **csynth: every loop II = 1. Timing per commutator (ns), delay -> buffered:** `tp0` 2.484 -> 2.662, `tp1` 2.733
  -> 2.662, `tp2` 2.717 -> 2.066, `tp3` 2.701 -> 2.066, `cm0` 2.701 -> 2.066, `cm1` 2.717 -> 2.066, `cm2` 2.733 ->
  2.662, `cm3` 2.484 -> 2.662, `rc` 2.701 -> 2.066. None above 2.901; the top's estimate stays **2.901 ns** (`st3`,
  unchanged). `D >= 16` goes to BRAM (2.066 ns), `D <= 4` to registers (2.662 ns). **The stop rule does not fire.**
- **Resources, the top, delay -> buffered:** BRAM_18K 50 -> **54** (+4), DSP 48 -> 48, FF 24,713 -> 26,203 (+6.0%),
  LUT 21,400 -> 22,519 (+5.2%), URAM 0 -> 0. Per commutator: `D = 64` 12 -> 8 BRAM each, `D = 16` 0 -> 8, `D <= 4`
  0 -> 0 (FF and LUT fall there). Far below the `~2.7x` of the estimate: the delay lines at `D = 16` sat in FFs,
  and at `D = 64` the BRAMs were under-filled. `fft_corr`'s three FFTs: +12 BRAM_18K of the device's 2,160, so
  converting only `D >= 16` is not needed.
- Fast tests: `tests/dsp/ssr_fft` all pass; `test_xsi.py` 16 / 16 (the 12 existing and the 4 new).

### Stage 2 (2026-12-14) -- every length: passed

**Measured** (`python -m examples.ssr_fft.ssr_fft_gaps --lengths 1024 16 64 256 4096 --commutator buffer delay`,
`examples/ssr_fft/gaps.json`; Vitis HLS / xsim **2025.1**, `xczu48dr` at 250 MHz, the Stage 1 configuration).
Constant gaps `0, 1, L/64, L/8, L/4 - 1, L/4, 3L/8` (at `L = 16`: 0, 1, 2, 3, 4, 6) over 12 frames, and the
random gaps of the original finding (`RTL_GAPPED`, 24 frames):

| L | interval `L/R + g` | bit-exact | latency, delay -> buffered | random run (cycles): delay / buffered / `L/R + g` |
|---|---|---|---|---|
| 16 | every interval | every frame | 40-43 (by arrival) -> **37** | 156 / 156 / 156 |
| 64 | every interval | every frame | 109-124 -> **113** (+4) | 636 / **589** / 589 |
| 256 | every interval | every frame | 350-413 -> **397** (+47) | 2,198 / **1,936** / 1,936 |
| 1024 | every interval | every frame | 1,276-1,531 -> **1,497** (+221) | 9,587 / **8,299** / 8,299 |
| 4096 | every interval | every frame | 4,938-5,961 -> **5,861** (+923) | 44,264 / **39,760** / 39,760 |

The delay line's latency is a range because it moves with the gaps (its back-to-back value first); the buffered
build's is one value for every frame of every run at each length. Added latency against `sum D` (14, 58, 234,
938): +4, +47, +221, +923 -- less, by the shallower pipelines. **At `L = 16` the buffered build is 3 cycles
faster** (`sum D` is 2 there).

**`L = 16`'s arrival phase (`docs/evaluation/timing_fidelity/index.md` row 19)** is gone with the buffered build:
the delay line alternates intervals of 8 and 4 at a 1- or 2-cycle gap (8, 8, 8, 4 at 3) and moves each frame's
latency over 40-43; the buffered build runs 5, 6, 7 -- `L/R + g` -- with a latency of 37 on every frame.

**csynth, delay -> buffered** (every loop II = 1 in both, at every length; the buffered commutators' estimates
are 2.066 ns where `D >= 16` and 2.662 where `D <= 4`, at every length):

| L | top estimate (ns) | BRAM_18K | FF | LUT | DSP |
|---|---|---|---|---|---|
| 16 | 2.81 -> 2.81 | 5 -> 5 | 4,612 -> 3,016 (-34.6%) | 5,752 -> 5,414 (-5.9%) | 12 -> 12 |
| 64 | 2.855 -> 2.855 | 6 -> 6 | 8,306 -> 5,601 (-32.6%) | 10,396 -> 9,837 (-5.4%) | 24 -> 24 |
| 256 | 2.901 -> 2.901 | 14 -> 34 | 13,335 -> 10,633 (-20.3%) | 15,005 -> 14,225 (-5.2%) | 36 -> 36 |
| 1024 | 2.901 -> 2.901 | 50 -> 54 | 24,713 -> 26,203 (+6.0%) | 21,400 -> 22,519 (+5.2%) | 48 -> 48 |
| 4096 | 2.916 -> 2.916 | 122 -> 154 | 54,815 -> 76,740 (+40.0%) | 34,458 -> 43,444 (+26.1%) | 60 -> 60 |

- **No buffered commutator sets a top's estimate.** At `L = 4096` the top is 2.916 ns in **both** builds, set by
  the stages `st3` / `st4` / `st5` (2.913-2.916), unchanged: the stages' own over-2.901 path, before and after
  this plan. `fft_corr` uses `L = 1024`, where nothing is over 2.901.
- **Memory:** `D = 16` goes from FFs to BRAM (8 BRAM_18K a task: `L = 256` +20, its three); at `L = 4096` the
  three `D = 256` tasks (`tp4`, `cm0`, `rc`) add BRAM (16 -> 24/32) **and** FF (each ~9.4k -> ~16.7k) and LUT
  (~4.0k -> ~6.8k), which is the +40% / +26% there. Not looked into: csynth estimates, and `L = 4096` is used by
  no example; for the record if a design needs it.

**The pysim, frame by frame.** The per-commutator latency traced at RTL (channel write to channel write,
`ssr_fft_gaps.py --trace-hops`, at `L = 64, 256, 1024`): buffered **`4D + 2`** where the banks
are registers (`D <= 4`) and **`4D + 3`** where csynth put them in BRAM (`D >= 16`); the delay line `3D + 4`
everywhere (pysim's `3D + 3`: the hop is a cycle). So `latency_cycles` gives the buffered commutator
`4D + 1` / `4D + 2` (the Stage 1 guess `4D + 3` was 10 cycles late at `L >= 64`). With it, **pysim minus RTL is
a constant on every frame of every run** -- constant gaps and random -- at each length: 0, 0, -1, -3, -5 at
`L = 16 ... 4096`, exactly the delay build's own back-to-back offset (from the stages and the reorder, which both
builds share, and inside the 5 cycles `test_composite_pysim_tracks_the_rtl` allows). So pysim is the RTL's
interval exactly and its latency to that offset. The `max(2L/R, L/R + g)` rule (`GapRhythm`) applies to the
delay build only (Stage 1). Pinned: `tests/dsp/ssr_fft/test_hw.py::test_buffered_pysim_is_the_rtl_frame_by_frame`
(`L = 16 ... 4096`, `RTL_GAPPED`'s random gaps).

### Stage 3 (2026-12-14) -- the default, and the users: in progress

**The default.** `"buffer"` is the default (`hls.DEFAULT_COMMUTATOR`, used by `SsrFft`, `task_instances`,
`FftBuild`, `write_sources`, `rtl.generate`, `SsrFftTB`). The tests that pin the delay line's RTL record
(`RTL_FIRST_FRAME`, `RTL_GAPPED`, the `GapRhythm` tests) now ask for `commutator="delay"` by name.

**`examples/os_filterbank`** (`L = 64`, `direction="runtime"`; rebuilt through every `*_compare`, Vitis / xsim
2025.1, xczu48dr at 250 MHz; every recording still equal to pysim's). Each channel's last status:

| scenario | delay line | buffered | FFT busy (frames x 16 over the run) |
|---|---|---|---|
| `test` | 821 / 1,067 / 888 | 827 / 1,081 / 893 | 39% -> 38% |
| `long` | 2,349 / 2,371 / 2,424 | 2,315 / 2,337 / 2,381 (-1.4 to -1.8%) | 48% -> 48% |

The FFT keeps its rate now -- in the traced RTL its output frames are as close as 20 cycles (`pre`'s 4-cycle
gap: `L/R + 4`), median 23 on `long`, where the delay line gave exactly 32 throughout -- but the bank barely
moves: `post` (about 30 cycles a frame) binds, as the example's page predicted. `test` is a few cycles later:
it is short, and the FFT's latency is 4 cycles longer at `L = 64`. `LAST_STATUS` re-pinned.

**The pysim gate fails** (`test_pysim_timing_is_within_tolerance_of_the_rtl`, 3% / 1%, the user's bounds of
2026-11-22): pysim is now short on every channel, `test` -3.5 / -4.5 / -5.4%, `long` -1.8 / -1.9 / -2.2%
(before: within -2.7% / -0.6%). Attributed (`fidelity.py --rtl --timeline --attribute`), `long` timed, gap 50:
the FFT's hops A +45 and A2 +40, `post` C -6, the demuxes F -14, the arbiter E -13. Read from the timelines:
- **A is back-pressure.** When `post` is writing its 17-word product it does not read the FFT; at RTL the FFT
  then holds a frame and emits it whole and late (span 16, latency up to 132 against 98), in pysim the frame
  leaves on time and stretches as `post` reads it (span up to 40) -- the last word 13 cycles later at RTL.
  pysim's links take a burst at a time and do not stall a source word by word: ledger row 18's limit, not
  modelled by decision (2026-11-22). With the delay line it was hidden, the FFT's own half rate binding first.
- **A2: one cycle a pass** (RTL 98, pysim 97 from the FFT's first word in to its first word out), from the
  runtime build: its `st1` hop is 5 cycles against the fixed build's 4 (traced at `L = 64`; the stages' pysim
  latency is a flat 3 where csynth's depths are 3-5 by stage, length and direction -- also the -1 / -3 / -5 of
  Stage 2). **Worth only ~6 cycles of the gap**: patched in one process (the runtime input register a cycle
  later), `test` -4.2 / -3.2 / -5.2%, `long` -1.6 / -1.7 / -1.9%. Not changed in the code.

**Investigated further (2026-12-14, after the user: a composite that does not compose is a key outcome).** The
attribution's causes are large and cancel (`test`: A +34, C -44, D +17, E +32), so the hops were read one by
one along the RTL's critical path (`long`, 115 hops):
- **A pysim error in `post`, fixed.** `post`'s answer pass was timed from the FFT frame's first word
  (`post_ans`, 5), right only when `post` is idle as the frame comes. When it was busy and the frame waits in
  `y`, the RTL's `OUT` loop still spends its entry and the `PW` dropped words after the `Resp`: the answer
  spans 18 cycles at RTL on **every** frame, 16 in pysim. Now the first answer word leaves at the later of
  `post_ans` after the frame and `post_out` (7, from the `Resp` write begun) after the `Resp`
  (`STAGE_CYC["post_out"]`); the answer hop is exact on every frame. Per channel, `test` **-3.5 / -2.8 /
  -3.8%**, `long` **-1.1 / -1.2 / -1.3%**. The gate still fails.
- **Two small real costs, sized by patching each alone (not kept).** The runtime FFT's +1 a pass (above):
  `test` -3.3 / -2.4 / -3.6%, `long` -0.9 / -0.9 / -1.0%. The credit demux (`dmx_crd`, 1-word frames at 32 bits)
  routes in 2 cycles at RTL and is charged 4 -- its table was calibrated on 8-word frames (ledger row 17's
  kind of coverage gap); charging it right makes pysim **shorter**, not longer. Both belong in calibration, not
  in the example: the per-stage FFT table and a demux point at 1-word frames
  (`plans/ssr_fft_platform_ledger.md`, to be written).
- **What remains, about -3% on `test` and -1.3% on `long`, is back-pressure on the FFT.** Hop pairs show it:
  where `post` is busy, the RTL's FFT latency is 117 against 98 and `post`'s "frame in" 23 cycles shorter;
  the FFT's next frame leaves 25 cycles after the last at RTL, at once in pysim, where the frame stretches
  (`y` spans 39 against 15). At RTL a stalled output freezes the FFT as one rigid pipeline, every frame inside
  it waits and its input stops; pysim's per-task FFT keeps going. This is option (b) below, now with the
  evidence that it is the residual. Before modelling it: measure `SsrFft` alone at RTL with a stalling sink
  (the harness's `StandInPolicy`, `stall_pct`) against pysim, to confirm the rigid-pipeline model.

**`SsrFft` alone behind a stalling sink (2026-12-14, the user chose option (a)).** `SsrFftTB` and the RTL
scenario gained `sink_stall_pct` / `stall_seed` (the testbench only, the same RTL);
`python -m examples.ssr_fft.ssr_fft_backpressure` runs `L = 64` (buffered, ping-pong) with 24 frames back to
back or `ssr_fft_gaps`'s random gaps, the sink dropping TREADY on 0-75% of cycles, at RTL and in pysim
(`examples/ssr_fft/backpressure.json`; Vitis HLS / xsim **2025.1**, `xczu48dr` at 250 MHz; every run
bit-exact).
- **The RTL FFT holds at most 105-109 words (6.6-6.8 frames); with no stall, 98 (its latency).** Once full,
  its input runs at the sink's pace: at 75%, frame 7 is in at cycle 192 against 127. **pysim takes every
  frame at full rate whatever the sink does**: each of its ten tasks may hold `MAX_INFLIGHT = 4` frames.
- **Not a FIFO, a chain of rigid tasks.** Back to back, a word-count law fits every beat (word k enters 11
  cycles after word k-109 leaves); with gaps it misses by up to 18 cycles a frame, and so does a rigid
  conveyor with output slack (grid-searched). A traced run (50%, random gaps) gave every internal
  channel's beats; from them, a **word-level model of the task chain** -- each task a pipeline of `p` slots
  behind its input side (pass-through, or the ping-pong of two groups of `4D` words / two frames), frozen
  whole for a cycle when its next write cannot go; depth-2 FIFOs between tasks whose room frees the cycle
  after a read; a 2-word register slice on each AXI-Stream port; `p` = in_reg 1, commutators 1, st0 / st1 3,
  st2 2, rp 1 -- **reproduces every beat**: all 384 on each port and each of the nine internal channels of
  the traced run, and all 2,688 input and 2,688 output beats of the seven runs (0/25/50/75% back to back,
  25/50% with gaps), with no refitting. The register slices matter: without them the output side misses by
  up to 9 cycles.
- So the residual in `os_filterbank` is this: when `post` holds `y`, the RTL FFT absorbs a few words (its
  FIFOs, its half-empty ping-pongs, the slices) and then stops taking input; pysim's keeps absorbing frames.
- **The runtime-direction build** (what `os_filterbank` uses) was traced the same way: the same chain with
  `st1` a slot deeper (4) fits every beat; three more runs recorded (0% and 50% with random gaps, 75% back to
  back), all reproduced.  `tests/dsp/ssr_fft/test_chain.py` replays all nine recorded runs beat for beat.
- **In pysim: `SsrFft(pysim="words")`** (the user's choice, 2026-12-14). `waveflow/dsp/ssr_fft/chain.py` is
  the model, its depths a table of measured builds (`chain.DEPTHS`: `L = 64`, fixed and runtime); any other
  build is refused, naming the measured ones. One process steps the chain a cycle at a time while anything
  moves and sleeps otherwise (on a frame begun, a direction word, the next word's arrival, or room at the
  consumer -- never polling a consumer that may not read again); the bits are the model's, a frame at a
  time (the flat pysim's `_transform`). Coupled at the boundary a frame at a time: an input frame is begun
  (`begin_read`) and released (`end_read`) when the chain has taken its last word; an output frame is
  written as one burst at its first word, once the consumer would admit it. Inside the testbench, polite
  sink: every input and output beat on the RTL's cycle (`tests/dsp/ssr_fft/test_words.py`). Cost, counted
  not timed: `os_filterbank` `long` processes 5,613 SimPy events against 8,529 with the per-task FFT (one
  process instead of ten), the chain stepping 2,280 cycles in plain Python.
- **`os_filterbank` with it** (`OsFilterBank`'s FFT now `pysim="words"`): `test` **-3.02 / -2.04 / -3.36%**,
  `long` **-0.60 / -0.64 / -0.76%** (were -3.5 / -2.8 / -3.8% and -1.1 / -1.2 / -1.3%). `long` passes its 1%;
  `test` still misses its 3% on channels 0 and 2. Re-attributed (`fidelity.py --kind test --attribute`): the
  FFT's hops on the critical path now come out *longer* in pysim (-45 cycles), because its input arrives
  earlier -- the blocks around it are fast in pysim: `post` +26, `front`'s block read after the credit +17,
  the arbiter's decision cycles +27. With the FFT exact, those are the residual: each a calibration of its
  own block, the platform-ledger plan's work.
- Found on the way: a traced `rtl.run_xsi(root, trace=True)` of a scenario identical to the last untraced
  run is skipped as fresh and writes no VCD, and a reader of `<top>_trace.vcd` then reads a stale one
  (`ssr_fft_gaps.trace_hops` would). The trace flag is not in the XSI run's freshness key.

**`examples/fft_corr`** (`L = 1024`, three FFTs; both builds through the system flow at RTL by
`python -m examples.fft_corr.fft_corr_delay`, recorded in `examples/fft_corr/delay.json`; the delay build in its
own root, `work/fft_corr_delay`, through the new `FftCorr.fft_commutator`; Vitis HLS / xsim **2025.1**,
`xczu48dr` at 250 MHz; every recording equal to pysim's in both). The new scenario `stream` is eight one-pair
commands back to back. Status cycles:

| scenario | delay line | buffered |
|---|---|---|
| `stream`, interval a command | 512 (all seven) | **264** (all seven) = `L/R + 8` |
| `stream`, last status | 5,895 | **4,601** (-22%) |
| `test` (statuses) | 2,311 / 3,079 / 3,591 / 4,615 | 2,753 / 3,273 / 3,537 / 4,313 |
| `long` | 5,127 / 5,639 | 5,755 / 6,019 |
| `early` / `bad_n`, last | 3,079 / 2,317 | 3,273 / 2,759 |

- **A command now costs its gap, not a frame**: 264 = a frame time (256) plus the 8 cycles between one
  command's data and the next's at the FFTs, against the plan's "about 257". Read from the traced `test` run
  (`fft_corr_figures.py`): at each command boundary `rx` leaves the forward FFTs 5 idle cycles (its header), and
  they pass exactly 5 on (`xhat`'s gaps); `tx` then idles the inverse FFT's output 8 cycles while it writes the
  status and the next `Resp`. So `tx` binds a stream of one-pair commands at `L/R + 8`; the FFTs cost nothing
  beyond the gaps they are given. The delay build reproduces the old pins exactly (`test` 4,615, `long`
  5,639).
- **The first answer is 442 cycles later** (2,311 -> 2,753): the forward and the inverse FFT in series, 221
  each (Stage 1's latency cost). So the scenarios of one or two commands end later (`long` +380, `bad_n`
  +442); those with frames to stream end sooner (`test` -302, `stream` -1,294).
- **csynth, the correlator's top, delay -> buffered:** estimate **2.901 -> 2.901 ns**; BRAM_18K 150 -> 162
  (+12, three FFTs x 4, of 2,160), DSP 176 -> 176, FF 80,070 -> 84,540 (+5.6%), LUT 67,761 -> 71,118 (+5.0%).
- `tests/examples/test_fft_corr.py`: `LAST_STATUS` re-pinned (buffered), `stream` added to the recordings and
  timing gates, and `test_rtl_streamed_commands_keep_the_frame_rate` (an interval of 264 on every command);
  `WANT_XSI_GATES` 646 -> 649.

**For the user** (the gate is left failing, Stage 3 uncommitted): the tolerance is the user's. Options: (a)
re-set the bounds to the new numbers (say 6% / 2.5%) and name back-pressure as the reason in the gate; (b)
model what a stall does to an `SsrFft` frame (hold it, emit it whole), a change to the FFT's pysim only, at the
risk ledger row 18 rejected for links; (c) a calibrated per-stage latency table (`(L, direction, s)` from
`--trace-hops`), which closes A2 and Stage 2's offsets but not this gate.
**Resolved 2026-12-15:** (b), built as `pysim="words"` (above); Stage 3 merged in PR #414 with `test` a
strict xfail; the rest is `plans/ssr_fft_platform_ledger.md`.
