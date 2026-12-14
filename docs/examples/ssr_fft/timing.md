---
title: SSR FFT timing results
parent: Waveflow's FFT, at full rate
nav_order: 2
summary: "What the RTL measured on the RFSoC 4x2 from L = 16 to 4096: a frame every L/R cycles at every length (7.5 to 10 times the vendor core), a first-frame latency of about 17L/12 cycles, and one latency for every frame, back to back or isolated -- no dependence on arrival. The pysim against the RTL, and what the SOB reorder costs."
---

# Timing

All numbers are RTL, XSI (Vitis HLS / xsim 2025.1), the RFSoC 4x2 target (`xczu48dr`) at 250 MHz, read at
the ports from the BFMs, every frame bit-exact -- from `examples/ssr_fft/measured.json`, written by
`ssr_fft_measure`, with the buffered commutators (`SsrFft`'s default since 2026-12-14).

## A frame every `L/R` cycles

![Cycles per frame against L, log-log: VitisFft 7.5 to 10 times above SsrFft, which sits on L/R](images/interval.svg)

| L | interval | first frame | isolated frame: first in → last out | isolated frame: last in → last out | `VitisFft` interval |
|---|---|---|---|---|---|
| 16 | 4 | 37 | 37 | 34 | 41 |
| 64 | 16 | 113 | 113 | 98 | 120 |
| 256 | 64 | 397 | 397 | 334 | 480 |
| 1024 | 256 | 1497 | 1497 | 1242 | 2556 |
| 4096 | 1024 | 5861 | 5861 | 4838 | 10240 |

(cycles; ping-pong reorder.  "first frame" is the first of 8 frames back to back; "isolated" is 12
frames each preceded by a random idle gap long enough to empty the pipeline.)

- **The interval is `L/R` exactly**, at every length -- the rate the architecture is built for, and
  7.5 to 10 times the vendor core's on the same platform. Nothing about it is fitted: every task moves
  one word a cycle and never stops between frames.
- **The latency is about `17L/12` cycles plus 2-4 per task**: the commutators' groups (`R·D` each), one
  frame in the reorder buffer, and the frame's own transfer ([why](../../guide/dsp/ssr_fft/timing.md#the-latency-is-a-sum)).
- **An isolated frame takes exactly as long as the first frame of a burst** -- one value per length,
  across every gap. A commutator buffers a whole group and reads it out once it is complete, so when
  a frame arrives does not matter, and nothing is flushed after it. (The delay-line commutators these
  replaced also gave an isolated frame one latency, but not a frame after a short gap: 1,276 to 1,531
  cycles at `L = 1024`, and half the rate -- `examples/ssr_fft/gaps.json`.) The vendor core spreads the same "last in → last
  out" measure over a range at every length (105 to 123 at `L = 64`) and needs its mean and spread
  calibrated per length; this one needs neither.

At `L = 16` an isolated frame's processing (34 cycles from its last input word) is close to the
vendor core's (39): the difference there is almost entirely the interval.

## The pysim against the RTL

The composite pysim -- one process per task, timed cut-through from each frame's first word
([how](../../guide/dsp/ssr_fft/timing.md#the-pysim-one-process-per-task-cut-through)) -- lands within
3 cycles of the RTL's first frame at `L = 16 .. 1024` (37, 113, 396, 1494 against 37, 113, 397, 1497),
with the interval exact, and the same offset on every frame after any gap; `tests/dsp/ssr_fft/
test_hw.py` pins it. A four-frame pysim costs 0.1 s at `L = 64` and 1.6 s at `L = 1024`; the RTL
measurement of one length cost 1.5-2.3 minutes of csynth and 15-30 s of XSI.

## What the SOB reorder costs

With `reorder="sob"` -- a `stream_of_blocks` between a writer and a reader task -- `L = 64` measures
an interval of **21**, against 16 with the ping-pong buffer; the first frame takes 115 cycles against
113. The reader is re-entered, and its lock re-acquired, once a frame: five cycles a frame, 31% at
`L = 64`, 2% at `L = 1024`. (Four with `lanes=True`, where the reader writes an internal FIFO rather
than the output port.) Both are bit-exact, and both ran 500 frames back to back without a
stall.
