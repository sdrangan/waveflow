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

They stream as long as **no stage leaves a cycle idle between frames**, and each idle cycle costs one
cycle: an `SsrFft` that sees a gap of `g` cycles between two input frames starts the second `L/R + g`
after the first ([its timing](../../guide/dsp/ssr_fft/timing.md)). (Until 2026-12-14 the FFT's delay-line
commutators made it `max(2L/R, L/R + g)`: one idle cycle cost a whole frame time, and this page was about
avoiding it.) A stage written as one frame a firing, a loop per frame with its fill and drain, would lose a
few cycles at every frame. So:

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

- **`s_in`, `x`, `y`** move on the same cycles: `rx` splits each word as it arrives and adds no gap
  within a command. At each command boundary it reads the `CorrCmd` header: `s_in` pauses around it, and
  `x` and `y` idle **5 cycles**.
- **`xhat`, `yhat`** start at cycle 1,247, the forward FFT's latency (about 5 frames). They move on
  exactly the same cycles: the two FFTs run in lockstep, which is why `mult` can join them with a depth
  of 4 and no buffer. Their gaps at the command boundaries are 5 cycles, the input's: the FFTs pass a gap
  on and add nothing.
- **`zhat`** follows `xhat` by 6 cycles, `mult`'s pipeline. **`zo`** starts at 2,494, another FFT
  latency later.
- From `xhat` down, every frame of a command is on consecutive cycles. At each command boundary `zo` idles
  **8 cycles**: `tx` writes the command's status and the next command's `Resp` before it reads on.
- **`tag`** shows `tx` taking a frame's tag: the first at cycle 261, as soon as `rx` writes it after the
  frame, then each as that frame's `z` comes due. It is 7 words for 7 frames.
- **`m_out`** carries the first `Resp` at cycle 263, as soon as `tx` has the first tag, long before any
  `z`. Then it follows `zo` word for word, and **`m_status`** has one word after each command's last.

## The numbers

| | |
|---|---|
| resources | 162 BRAM_18K, 176 DSP, 84,540 FF, 71,118 LUT (the three FFTs are nearly all of it; `mult` is 32 DSP) |
| timing | estimated 2.901 ns against 4 ns less the 27% clock uncertainty: +0.02 ns slack |
| the top | 6 entries: `rx`, `mult`, `tx` and one call per FFT (each FFT 16 tasks inside its call); flattened, the same design is 51 tasks with identical resources, timing and cycle counts (measured with the delay-line commutators) |
| first word in to first `z` out | 2,494 cycles: about 10 frames, through two FFTs |
| a command of `n` frames | `n * 256 + 8` cycles at the output, the 8 `tx`'s between commands |
| last status (`test`, `long`, `early`, `bad_n`, `stream`) | cycle 4,313, 6,019, 3,273, 2,759, 4,601 |

Every scenario's recordings at RTL equal pysim's, word for word and TLAST for TLAST.

**Within a command the frames stream:** `long`'s twelve frames come out on consecutive cycles. **Between
commands, 8 cycles.** The `stream` scenario, eight one-pair commands back to back, answers one every
**264 cycles** (`L/R + 8`), against 512 with the delay-line FFTs, which turned the header's gap into a
frame: its last status at 4,601 against 5,895 (`python -m examples.fft_corr.fft_corr_delay`, which builds
both, records it in `examples/fft_corr/delay.json`). The price is latency: the buffered FFTs take 221
cycles more each, so the first answer comes 442 cycles later (2,753 against 2,311), and the scenarios of one
or two commands end later.

## The tag link's depth

The chain holds about 10 frames (2,494 cycles), so at full rate about 9 tags are in flight between `rx`
and `tx`. The link is 8 deep, and `long` shows that is enough: its frames stream without a gap. (With the
delay-line FFTs the chain held about 8 frames.) A depth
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
