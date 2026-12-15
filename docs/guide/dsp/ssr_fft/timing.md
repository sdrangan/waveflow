---
title: SSR FFT timing
parent: The SSR FFT
grand_parent: DSP Blocks
nav_order: 5
audience: python
api: [SsrFft, latency_cycles, get_pipelined, write_pipelined, call_after]
summary: "Why SsrFft needs no calibrated timing table: its interval is L/R back to back and L/R + g after a gap of g cycles, at every length (measured at RTL, L = 16 to 4096, constant and random gaps); its latency is the sum of its tasks' -- a group (R D) per commutator, a frame for the reorder buffer, a few cycles of pipeline per task -- one value for every frame whatever arrived before it. The delay-line commutators it replaced, kept as commutator=\"delay\", and their gap rule. How the composite pysim reproduces it with one process per task, timed cut-through from each frame's first word, and how close it lands: a constant offset of 0 to 5 cycles on every frame, the interval exact.""
---

# Timing

A bit-exact model says what comes out. When it comes out takes two numbers -- the **interval**
between frames and the **latency** of one -- and for `SsrFft` neither needs a calibration table.

## The interval: `L/R`, plus the gap

**Back to back** every task moves one word a cycle and never stops between frames. A frame is `L/R`
words, so frames follow each other every `L/R` cycles through every task, and through the chain.
Measured in RTL, back to back, every length: 4, 16, 64, 256, 1024 cycles at `L` = 16 ... 4096.

**After a gap of `g` idle cycles a frame leaves `L/R + g` after its predecessor**: the gap, and nothing
more. Each commutator is a ping-pong buffer of one group whose read side starts when a half is full
([Architecture](architecture.md#what-a-commutator-is)), so it keeps no phase to lose. Measured in RTL
(Vitis / xsim 2025.1, xczu48dr at 250 MHz, ping-pong reorder, fixed direction; `examples/ssr_fft/gaps.json`,
written by `ssr_fft_gaps.py`), every frame bit-exact, 12 frames at each constant gap and 24 at random gaps
(a third 0, the rest 1 to `2L/R`):

| L | `L/R` | constant gaps | interval | random gaps: total (cycles) | `L/R + g` |
|---|---|---|---|---|---|
| 16 | 4 | 0, 1, 2, 3, 4, 6 | `4 + g`, every interval | 156 | 156 |
| 64 | 16 | 0, 1, 1, 8, 15, 16, 24 | `16 + g`, every interval | 589 | 589 |
| 256 | 64 | 0, 1, 4, 32, 63, 64, 96 | `64 + g`, every interval | 1,936 | 1,936 |
| 1024 | 256 | 0, 1, 16, 128, 255, 256, 384 | `256 + g`, every interval | 8,299 | 8,299 |
| 4096 | 1024 | 0, 1, 64, 512, 1023, 1024, 1536 | `1024 + g`, every interval | 39,760 | 39,760 |

The same holds with the direction chosen per frame (`direction="runtime"`): at `L = 64`, with forward and
inverse frames back to back in the pattern F I I F I, frames leave exactly 16 cycles apart
(`tests/dsp/ssr_fft/test_xsi.py`). Its frames take a cycle longer than a fixed build's: one stage of the
runtime build, `st1`, is a cycle deeper (traced at `L = 64`).

**The delay-line commutators** (`SsrFft(commutator="delay")`, the default until 2026-12-14) do not keep it.
After **any** idle cycle -- one is enough -- a frame leaves `max(2L/R, L/R + g)` after its predecessor, a
whole frame-time lost for a gap shorter than a frame, at `L = 64 ... 4096`: the transposer's last commutator
(`D = L/16`) runs a frame-long group of bubbles after its data, and a frame that misses it waits. The same
random runs took 636, 2,198, 9,587 and 44,264 cycles (`L = 64 ... 4096`) against the 589, 1,936, 8,299 and
39,760 above, and a shared FFT, which rarely gets its frames back to back, ran at half its rate. At
`L = 16` it lost no rate but jittered with **arrival phase**: intervals of 8, 4, 8, 4 at a 1-cycle gap and
each frame's latency 40 to 43 cycles, as `VitisFft`'s vendor core does ([its
timing](../../vitis_l1/fft/timing.md)); the buffered build runs 5, 5, 5 with one latency, 37.
(`plans/ssr_fft_gap_throughput.md` has the mechanism and both builds' records.)

## The latency is a sum

A frame's latency is what its tasks add up to:

| task | latency it adds |
|---|---|
| commutator, block size `D` | a group, `R·D` -- it holds a whole group before reading it out -- plus its pipeline |
| stage, lane adaptor | its pipeline depth: a few cycles |
| reorder buffer | a frame (`L/R`): a frame must be written before its first word can be read |

Summed over the chain -- the transposer's commutators (`D` = `1, 4, ..., L/16`) add about `L/3` between
them, the stages' commutators the same, the reorder's commutator `L/4`, the buffer `L/4` -- and with the
frame's own transfer out, the first output frame completes about `17L/12` cycles after its first input
word, plus 2-4 cycles per task. Measured (Vitis / xsim 2025.1; `examples/ssr_fft/measured.json`):

| L | tasks | first frame done (cycles from its first input word) | `17L/12` | delay-line build |
|---|---|---|---|---|
| 16 | 7 | 37 | 23 | 40 |
| 64 | 10 | 113 | 91 | 109 |
| 256 | 13 | 397 | 363 | 350 |
| 1024 | 16 | 1497 | 1451 | 1276 |
| 4096 | 19 | 5861 | 5803 | 4938 |

The buffered commutators cost a group each where the delay line cost `(R − 1)·D`: `D` more a commutator,
about `11L/48` over the FFT (221 cycles at `L = 1024`, a little less than `sum D` = 234 because their
pipelines are shallower). That fixed latency is the price of the `L/R + g` interval.

**It does not depend on arrival phase.** Every frame of every run above, back to back, at constant gaps
and at random ones, took exactly the latency in the table at its length. An isolated frame does too:
measured at every length, 12 frames each after a random idle gap long enough to empty the pipeline, the same
value as the first frame of a back-to-back run (`measured.json`'s `isolated_latency`), and one value from
last word in to last word out (`isolated_span`: 98 at `L = 64`). `VitisFft`'s vendor core, whose commutators
run a free-running window, spreads that second measure over 105 to 123 and needs a mean with a stated error
([its timing](../../vitis_l1/fft/timing.md)). The delay-line build gave one latency to an isolated frame
but not to a frame after a short gap (1,276 to 1,531 at `L = 1024`).

## The pysim: one process per task, cut-through

`SsrFft`'s pysim is its children's, one SimPy process per task, each handling a frame per firing:

```python
words, t_first = yield from self._get_words(self.s_in, n)   # the frame, and when its first word arrived
re, im = m.stage(self.geo, self.task.s, *self._unpack(words, e_in))   # the bits: the model's
start = t_first + self.lat * self.clk.period                # cut-through: from the FIRST word
self.call_after(0, self._store, self.m_out, out_words, start, self._wlock, slot=self._slots)
```

Two choices make it track the hardware:

- **Cut-through, not store-and-forward.** The output starts `lat` cycles after the frame's *first*
  word (`write_pipelined` with a start time), not after its last. The hardware streams; a pysim that
  waited for whole frames would charge every one of the 16 tasks a frame transfer, putting 16 frames
  of latency on a chain that has about one.
- **The write is deferred** (`call_after`), so a child reads its next frame while the previous one
  drains -- the interval comes out `L/R` by itself.

With the buffered commutators nothing else is needed: every task takes a frame when it comes, and the
interval after a gap comes out `L/R + g` by itself.

**The delay-line build** (`commutator="delay"`) adds its gap rule on the transposer's last commutator
(`hw.GapRhythm`, at `L >= 64`): `tp{S-2}` starts a frame that did not follow its predecessor back to back no
earlier than `2L/R` after the predecessor's start, and no earlier than it arrives. That build also stalls its
source -- at RTL a source the FFT holds back offers its next frame only its own gap after the FFT took its
last word, while pysim's links move a burst at a time and do not stall a source word by word -- so at random
gaps its pysim fell short of the RTL after each stalled frame, 4-8% over the run (`test_hw.py` pins it).
The buffered FFT never holds its source back, and that difference is gone.

**What is left of the stall limit: a consumer that stalls the FFT.** When the FFT's output is back-pressured,
at RTL it holds a frame and emits it whole and late; in pysim the frame leaves on time and stretches as the
consumer reads it. Word-by-word back-pressure in pysim's links, which would close it, is DECIDED (rejected,
2026-11-22, the user): too slow, it defeats the point of pysim. `examples/os_filterbank`'s `post` stage does
this to its FFT (`plans/ssr_fft_gap_throughput.md`, Stage 3).

`lat` per task is `latency_cycles`: `4D + 1` for a buffered commutator whose banks are registers (`D <= 4`)
and `4D + 2` where csynth puts them in BRAM (`D >= 16`) -- each traced at RTL as `4D + 2` / `4D + 3` from
channel write to channel write, less pysim's 1-cycle hop (`ssr_fft_gaps.py --trace-hops`) -- `3D + 3` for a
delay-line one, 3 for a stage, a frame plus one for the ping-pong reorder. The stages' fixed 3 is where pysim
leaves a few cycles: csynth's depths are 3-5 by stage, length and direction. Against the RTL (Vitis / xsim
2025.1), pysim minus RTL is **one constant on every frame of every run** at each length, back to back, at
constant gaps and at random ones (`examples/ssr_fft/gaps.json`):

| L | pysim first frame | RTL first frame | pysim − RTL, every frame | interval |
|---|---|---|---|---|
| 16 | 37 | 37 | 0 | exact, every frame |
| 64 | 113 | 113 | 0 | exact, every frame |
| 256 | 396 | 397 | −1 | exact, every frame |
| 1024 | 1494 | 1497 | −3 | exact, every frame |
| 4096 | 5856 | 5861 | −5 | exact, every frame |

`tests/dsp/ssr_fft/test_hw.py::test_buffered_pysim_is_the_rtl_frame_by_frame` pins it, at every length.

**Exact, from the platform.** The constant is the stages: each stage's latency at RTL is csynth's pipeline
depth for it, 3 to 5 cycles by stage, length, format and direction (more for a twiddle ROM in BRAM or a wider
input), where the analytic model charges a fixed 3; and the ping-pong reorder takes one cycle more than it
charges. Those depths are csynth's choices, so they are measured rather than modelled: a traced run of a
configuration gives every task's latency, filed on the calibration platform under the FFT's key, its build
parameters (`waveflow/dsp/ssr_fft/calib.py`). Give the FFT the platform and pysim takes them from there:

```python
from waveflow.calib.platform import packaged_platforms_dir

fft = SsrFft(name="fft", sim=sim, L=1024, reorder="pingpong",
             platform_dir=packaged_platforms_dir() / "xczu48dr_250mhz_vitis2025_1")
```

Then pysim is on the RTL's cycle on every frame, back to back and at any gap (`tests/dsp/ssr_fft/test_calib.py`;
Vitis HLS / xsim 2025.1). The packaged `xczu48dr` platform has `L` = 16, 64, 256, 1024, 4096 forward,
1024 inverse and 64 runtime (ping-pong reorder, buffered commutators), and at `L = 64` the lanes boundary
and the stream-of-blocks reorder; a configuration it has not measured is refused, naming the command that
measures it:

```text
python -m examples.ssr_fft.ssr_fft_calibrate --length 2048 [--inverse] [--direction runtime] [--reorder sob] [--lanes]
```

Without `platform_dir` the FFT keeps the analytic latencies of the table above. What a record holds, and
how to measure a configuration of your own, is on [Measuring a configuration](calibration.md).

**Cost.** One process per task per frame, so a frame costs about as many SimPy events as there are
tasks, plus the vectorized arithmetic: 0.1 s for four frames at `L = 64`, 1.6 s at `L = 1024`. The
XSI run of the same four frames costs a 1.5-2 minute csynth and 10-20 s of simulation.

## The flat pysim: one process for the FFT

`SsrFft(pysim="flat")` keeps the children -- their ports, their wrappers, their place in the
generated top -- but makes them passive, and runs one process for the whole FFT: read a frame at the
boundary, apply every task's model function in task order, write the frame at the boundary. The
internal edges, and the unpack and repack at each of them, are gone.

The timing is the per-task chain's, not an approximation of it. Each hop of the chain starts its
write `lat` after its frame's first word, and the next task sees that first word one cycle after the
write starts, so the chain's first-word-in to output-start latency is `sum(lat + 1)` over every task
but the last, plus the last task's `lat`. The flat process starts its write at exactly that offset.
`tests/dsp/ssr_fft/test_hw.py` pins it: the same bits at the same cycles as `pysim="tasks"`, with
and without lanes, forward and inverse, back to back and with idle gaps, both commutator forms. For the
delay-line build the gap rule is applied at the boundary, on the frames' arrival there: the chain's `tp{S-2}`
sees each frame a fixed number of cycles later, so the same rule on the boundary's times is the chain's.

Two limits, both stated by the class:

- **The ping-pong reorder only.** The stream-of-blocks reader takes `L/R + 5` cycles a frame against
  `L/R` in, so frames queue inside the chain, and that queue *is* the timing. `pysim="flat"` with
  `reorder="sob"` is refused.
- **An output that is not back-pressured.** The chain buffers more frames than one process does, so
  under a stalled consumer the two would fill differently.

**Cost.** A frame costs the model's arithmetic plus about a dozen SimPy events. At `L = 1024` that is
about half the per-task model's time (measured 2026-10-13: 4.1 against 7.8 ms a frame on one
machine), and most of what is left is the bit-exact arithmetic itself.

## The word pysim: the task chain a cycle at a time

`SsrFft(pysim="words")` steps the FFT's task chain one cycle at a time while the FFT holds data
(`waveflow/dsp/ssr_fft/chain.py`). **It is the default** wherever it can run: `pysim` left at `"auto"` is
`"words"` for a timed build whose configuration the platform has measured, and `"tasks"` otherwise (an
unmeasured configuration, `timed=False`); after the FFT is
built, `fft.pysim` names the one that runs. Ask for `"tasks"` or `"flat"` by name to get them. Each task is an input side and a rigid pipeline of `p` slots. The input
side is either a pass-through or a ping-pong of two groups. A blocked write freezes the whole task; the
task that writes the output port freezes whenever the port's slice is full, even on a cycle it writes
nothing. Between tasks are FIFOs of 2 words, and at each port a register slice of 2. The stream-of-blocks
reorder is an element of its own: a writer and a reader handing two blocks over by locks, the reader's
firing ending only once the port's slice has drained. So is a delay-line commutator: its loop ticks in
groups of `R·D`, deciding at each group's start from its input alone -- data if a word waits, a group of
bubbles if not and the last group was data, idle otherwise -- and a word leaves on the tick that completes
it, `(R - 1)·D` ticks after its frame's first came in; a word arriving during a bubble group waits for the
group's end, which is the delay-line build's gap rule (above). At the boundary the chain is coupled to pysim
a frame at a time.

It is the one pysim that is **exact under back-pressure**: a consumer that stalls the FFT, the limit
above. Against the RTL (Vitis HLS / xsim 2025.1) it reproduces:

- every input and output beat of 75 runs, with the sink stalling 0 to 75% of cycles, frames back to back
  or at random gaps: `L` = 64, 256, 1024, forward and inverse, the direction fixed or runtime, the lanes
  boundary and the stream-of-blocks reorder each at `L` = 64, 256 and 1024, and the delay-line commutators
  at `L` = 64 and 256 (`tests/dsp/ssr_fft/test_chain.py`, `examples/ssr_fft/backpressure.json`);
- every frame's latency and interval in `gaps.json`, at `L` = 16 to 4096, back to back, at each constant
  gap and at random gaps.

The depths `p` are csynth's, so they come from the same platform record as the task latencies: `hop =
group + p + 1` for each task (a pass-through's group is 0), from the traced hops. With no `platform_dir`
the word pysim uses the packaged platform, since it has no analytic fallback. A configuration that
platform has not measured is refused when `"words"` is asked for by name, and falls back to `"tasks"` under
the default. It models either commutator, either reorder and either boundary.

## What is open

- **The SOB reorder in `pysim="tasks"`** is timed with a fixed reader start-up of 5 cycles, which
  reproduces the RTL's `L/R + 5`; its records give the same 5 at `L = 64`, 256 and 1024.
- **Widths other than 16 bits** are unmeasured against the pysim.
- **A back-pressured output** in `pysim="tasks"` or `"flat"` (above): the FFT holding a frame is not
  modelled there. Use `pysim="words"`.
