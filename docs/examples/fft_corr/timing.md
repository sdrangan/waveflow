---
title: The correlator's timing
parent: An FFT correlator from library FFTs
nav_order: 5
---

# Timing

Every number on this page is measured with Vitis 2025.1 on the xczu48dr at 250 MHz (4 ns), from the
RTL of the generated top run in XSI.

## Frames back to back

One FFT takes `R = 4` samples a cycle, so a frame of `L = 1024` is `L/R = 256` cycles. The 256-bit
input word carries four samples of `x` and the four of `y`, so both forward FFTs and the inverse work
every cycle: a correlation every 256 cycles, if the frames stream.

They stream only if **no stage leaves a cycle idle between frames**. An `SsrFft` that sees a gap of `g`
cycles between two input frames starts the second no earlier than `max(2L/R, L/R + g)` after the
first: one idle cycle costs a whole frame time. A stage written as one frame a firing, a loop per frame
with its fill and drain, would lose that cycle at every frame and halve the correlator's rate. So:

- `rx` and `tx` run **one flat loop over a command's `n * 256` words**, the frame number derived from
  the count, not a loop per frame inside a loop per command;
- `mult` has no frame loop at all: it is free-running ([The multiply](mult.md)).

## The activity of a run

The `trace_` run is the `test` scenario with the waveform dumped: four commands of 1, 2, 1 and 3 frame
pairs. Each lane is one channel, read from its handshake in the top's nets; a bar is a run of cycles on
which the channel moved a word every cycle, and a tick is a lone word. The figure and the facts below
come from `examples/fft_corr/fft_corr_figures.py`.

![Activity through the correlator, the test scenario at RTL](images/activity.svg)

Read it top to bottom, as the data flows (cycles counted from the first input word):

- **`s_in`, `x`, `y`** move on the same cycles: `rx` splits each word as it arrives and adds no gap.
  The breaks in these three lanes are not `rx`'s. After each command's header the forward FFTs see a
  one-cycle gap, and an FFT that has seen a gap takes its next frame no earlier than `2L/R = 512` cycles
  after the last one started. It stops reading, `x` and `y` fill, and `rx` and the source wait. The
  pieces add up to 256 idle cycles at each command boundary: one frame.
- **`xhat`, `yhat`** start at cycle 1,026, the forward FFT's latency (about 4 frames). They move on
  exactly the same cycles: the two FFTs run in lockstep, which is why `mult` can join them with a depth
  of 4 and no buffer.
- **`zhat`** follows `xhat` by 6 cycles, `mult`'s pipeline. **`zo`** starts at 2,052, another FFT
  latency later.
- From `xhat` down, every frame of a command is on consecutive cycles, and each command boundary is a
  gap of exactly 256 cycles: the frame the header cost.
- **`tag`** shows `tx` taking a frame's tag: the first at cycle 261, as soon as `rx` writes it after the
  frame, then each as that frame's `z` comes due. It is 7 words for 7 frames.
- **`m_out`** carries the first `Resp` at cycle 263, as soon as `tx` has the first tag, long before any
  `z`. Then it follows `zo` word for word, and **`m_status`** has one word after each command's last.

## The numbers

| | |
|---|---|
| resources | 150 BRAM_18K, 176 DSP, 80,070 FF, 67,761 LUT (the three FFTs are nearly all of it; `mult` is 32 DSP) |
| timing | estimated 2.901 ns against 4 ns less the 27% clock uncertainty: +0.02 ns slack |
| the top | 6 entries: `rx`, `mult`, `tx` and one call per FFT (each FFT 16 tasks inside its call); flattened, the same design is 51 tasks with identical resources, timing and cycle counts |
| first word in to first `z` out | ~2,050 cycles: about 8 frames, through two FFTs |
| a command of `n` frames | `(n + 1) * 256` cycles at the output |
| last status (`test`, `long`, `early`, `bad_n`) | cycle 4,615, 5,639, 3,079, 2,317 |

Every scenario's recordings at RTL equal pysim's, word for word and TLAST for TLAST.

**Within a command the frames stream:** `long`'s twelve frames come out as 3,072 words on 3,072
consecutive cycles. **Each command costs one frame more.** Its `CorrCmd` header takes one cycle of the
input link, so the FFTs see a one-cycle gap between two commands' data, and by the rule above that cycle
costs a frame time. Long commands amortize it; a stream of one-frame commands runs at half rate. Sending
the command on a stream of its own would remove it, at the price of a second input.

## The tag link's depth

The chain holds about 8 frames (2,050 cycles), so at full rate 6 to 7 tags are in flight between `rx`
and `tx`. The link is 8 deep, and `long` shows that is enough: its frames stream without a gap. A depth
of 16 gives exactly the same cycle counts and moves the FIFO into BRAM (+4 BRAM_18K). A full tag link
would only slow `rx`: the link is beside the datapath, not on a cycle, so it cannot deadlock.

## Closing 4 ns

`tx` needed two fixes to close timing, both instances of *do not decide, compute and commit in one
iteration* ([Design patterns for loop optimization](../../guide/vectorization/hls/loop_optimization.md)):

- **The end of the burst is decided early.** Whether a frame closes `m_out` is decided at its first
  word, from its tag, and used at its last (`const bool last = (w == NW - 1) && close;`). Before, the
  last word read the tag, compared it and drove TLAST in one iteration: -0.27 ns.
- **The error is one bit.** The frame's error is kept as `bool bad`, and the task stops with
  `dead = dead || bad`. Before, a 32-bit compare of the status fed the next read's condition: -0.27 ns
  again. After both, +0.02 ns.
