---
title: The correlator's history
parent: An FFT correlator from library FFTs
nav_order: 10
---

# History

The other pages describe the correlator as it is. This page keeps what came before, for a reader who
meets an older number or wonders why the design avoids something it no longer has to.

## The FFT's delay-line commutators

Until 2026-12-14 the library FFT reordered between stages with delay-line commutators. With them an FFT
that saw a gap of `g` cycles between two input frames started the second `max(2L/R, L/R + g)` after the
first: one idle cycle cost a whole frame time. Every stage of the correlator was written to leave no
cycle idle between frames for that reason; the rule still pays, a cycle a gap, but no longer a frame.

`python -m examples.fft_corr.fft_corr_delay` builds the correlator with both FFTs and records the
delay-line build in `examples/fft_corr/delay.json` (Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz):

| | delay-line FFTs | the FFTs now |
|---|---|---|
| one-frame commands back to back | one every 512 cycles (the header's gap became a frame) | one every 264 |
| `stream`'s last status | cycle 5,895 | cycle 4,601 |
| the first answer's status | cycle 2,311 | cycle 2,753: each buffered FFT takes 221 cycles more |
| frames the chain holds | about 8 | about 10 |
| resources | 150 BRAM_18K, 176 DSP, 80,070 FF, 67,761 LUT | 162 BRAM_18K, 176 DSP, 84,540 FF, 71,118 LUT |

With the delay-line FFTs, the top flattened to 51 tasks gave the same resources, timing and cycle counts
as the six-entry top, an FFT one call each.

## Calibrations tried before this one

Before each stage was calibrated alone ([Calibration](calibration.md)), three other ways of timing pysim
were tried, each against the same RTL:

| how the stages were timed | pysim − RTL |
|---|---|
| store-and-forward stages | +36% to +161% |
| the FFTs' analytic latencies | −6 cycles, −15 on `long` |
| stage constants read off the correlator's own traces | exact except −3 on `long`, but fitted to the whole, so it checked nothing |
| each stage alone in its harness, the FFTs from the platform (now) | at most 0.14% |

The first fit of each stage alone also went wrong before it went right: spans that started at inputs
already waiting in a register slice gave `tx`'s `resp` anywhere from 2 to 522 cycles. Starting every
span at an event the body waits on fixed it.
