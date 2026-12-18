---
title: The filter bank's history
parent: One FFT shared by every channel
nav_order: 10
---

# History

The other pages describe the bank as it is. This page keeps what came before, for a reader who meets an
older number.

## The FFT's delay-line commutators

Until 2026-12-14 the library FFT reordered with delay-line commutators. After any idle cycle a frame left
`max(2L/R, L/R + g)` after the last, so in `long` its frames left exactly 32 cycles apart throughout: the
FFT bound the loop before `post` did. Vitis HLS / xsim 2025.1, xczu48dr at 250 MHz:

| | delay-line FFT | the FFT now |
|---|---|---|
| last status, `test` | 821 / 1067 / 888 | 827 / 1081 / 893 |
| last status, `long` | 2349 / 2371 / 2424 | 2315 / 2337 / 2381 |
| FFT busy, `test` / `long` | 39% / 48% | 38% / 48% |

Removing the delay lines moved the bank's statuses by -1.4% to -1.8% on `long` -- no more, because
`post` was next to bind.

## Closing pysim's timing gap

The RTL gates compared words, so they passed while pysim ran **16% (`test`) and 26% (`long`) short** of
the RTL. Attributed hop by hop along the RTL's critical path, most of the gap was the FFT's interval after
a gap, a rule its block-level sweep had never measured; the rest the example's own stages and the stream
blocks. The fixes went step by step, and ended in each stage calibrated alone in its calibration shell
([Calibration](calibration.md)). The whole account is
[Timing fidelity: os_filterbank](../../evaluation/timing_fidelity/os_filterbank.md).
