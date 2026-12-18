---
title: The filter bank's results
parent: One FFT shared by every channel
nav_order: 9
---

# Results

Every number the example quotes, with where it comes from. Measured numbers: the RFSoC 4x2's xczu48dr at
250 MHz (4 ns), Vitis HLS, Vivado and xsim 2025.1. Numbers from the FFT's earlier delay-line build, and
how pysim's timing gap was closed, are on [History](history.md).

## Precision

| | value | source |
|---|---|---|
| every job against `np.convolve`, relative to the output's peak | under 0.35% (gated at 0.5%) | numpy; `test_the_chain_is_the_filter` |
| the bank against the golden | bit-exact, both scenarios | `test_the_bank_matches_the_golden` |

## Resources and timing

| | value | source |
|---|---|---|
| the bank, csynth | 40 DSP (24 the FFT, 16 `post`), 80 BRAM_18K, 16,193 FF, 19,243 LUT; worst slack 0.00 ns | csynth estimate |
| the bank, routed | 12,424 LUT (2,297 LUTRAM), 15,553 FF, 40 DSP, no BRAM | Vivado, out of context |
| timing, routed | critical path 3.096 ns, inside the FFT; WNS +0.904 ns | Vivado, out of context |
| the FFT's share of the bank | 50% of LUT, 49% of FF, 60% of DSP | Vivado, routed |
| the sharing logic (arbiter, demuxes, `pre`, the loop's links) | 3,074 LUT, 4,679 FF, no DSP | Vivado, routed |
| the arbiter | 325 LUT, 550 FF | Vivado, routed |
| one shared FFT and its overhead | 9,343 LUT, 12,236 FF, 24 DSP | Vivado, routed |
| six fixed FFTs, the same work without sharing | about 37,200 LUT, 47,700 FF, 144 DSP | Vivado, the standalone fixed FFT times six |

## Cycles

| | value | source |
|---|---|---|
| a frame through the FFT | 16 cycles (`L/R`) | |
| last status, channels 0 / 1 / 2, `test` | 827 / 1081 / 893 | xsim; `test_rtl_timing_is_exact` |
| the same, `long` | 2315 / 2337 / 2381 | xsim; `test_rtl_timing_is_exact` |
| FFT busy, `test` / `long` | 38% / 48% | frames times 16 over the run |
| `post` a forward frame / an inverse frame | 39-40 / 19-22 cycles | the traced RTL of `long` |
| the FFT's output frames, `long` | 20 cycles apart at closest, median 23 | the traced RTL of `long` |

## pysim against RTL

| | value | source |
|---|---|---|
| recordings | equal word for word and TLAST for TLAST: a front, `pre`, `post`, the bank on both scenarios | `test_rtl_recordings_match_pysim` |
| last status, calibrated | -0.60% / -0.93% / -0.45% (`test`), -0.04% / 0.00% / +0.04% (`long`) | `test_pysim_timing_is_within_tolerance_of_the_rtl` |
| the stream blocks untimed | within 2.9% / 1.4% | `python -m examples.os_filterbank.fidelity` |

## What is open

- **`post` binds the loop.** Splitting it in two -- a multiply stage, and a stage that writes the feedback
  frame from a buffer -- would let the FFT run closer to its rate; the example keeps the simpler stage.
- **Larger `L`.** The sharing logic's share at a larger FFT is not measured: the FFT grows faster than the
  arbiter, but the feedback link grows with the frame (`plans/shared_kernel_rfsoc_timing.md`).
- **No errors.** The bank has no error cases: every status is `OK`.
- **The timeline is pysim's only.** An RTL timeline beside it needs a traced run with Vitis.
