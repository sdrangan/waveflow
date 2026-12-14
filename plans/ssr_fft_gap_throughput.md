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
