---
title: The correlator's results
parent: An FFT correlator from library FFTs
nav_order: 9
---

# Results

Every number the example quotes, with where it comes from. Measured numbers are on the xczu48dr at
250 MHz (4 ns), with Vitis HLS 2025.1 and xsim 2025.1. Numbers from the FFT's earlier delay-line
build, and the calibrations tried before this one, are on [History](history.md).

## Precision

| | value | source |
|---|---|---|
| `z` against the float correlation, a lagged copy, relative to the peak | under 0.1% | numpy; `test_the_chain_is_the_correlation` |
| the same, independent noise | under 1% | numpy; `test_the_chain_is_the_correlation` |
| the lagged copy's peak | index `L - 37`, its lag | `test_a_lagged_copy_peaks_at_its_lag` |
| the fixed-point golden against the RTL | bit-exact, every scenario | xsim; `test_rtl_recordings_match_pysim` |

## Resources and timing

| | value | source |
|---|---|---|
| the correlator | 162 BRAM_18K, 176 DSP, 84,540 FF, 71,118 LUT | csynth |
| `mult` | 32 DSP | csynth |
| clock | estimated 2.901 ns against 4 ns less 27% uncertainty: +0.02 ns slack | csynth |
| the tag link at depth 16 instead of 8 | the same cycles, +4 BRAM_18K | csynth, xsim |

## Cycles

| | value | source |
|---|---|---|
| a frame | `L/R = 256` cycles | xsim |
| first word in to first `z` out | 2,494 cycles (10 µs) | xsim, `trace_` run |
| the forward FFT's latency | 1,247 cycles | xsim, `trace_` run |
| a command of `n` frames, at the output | `n * 256 + 8` cycles | xsim |
| one-frame commands back to back | one every 264 cycles | xsim; `test_rtl_streamed_commands_keep_the_frame_rate` |
| last status: `test`, `long`, `early`, `bad_n`, `stream` | cycle 4,313, 6,019, 3,273, 2,759, 4,601 | xsim; `test_rtl_timing_is_exact` |

## pysim against RTL

| | value | source |
|---|---|---|
| outputs | equal word for word and TLAST for TLAST, five scenarios | `test_rtl_recordings_match_pysim` |
| last status, calibrated pysim against RTL | at most 0.14% off; −2 cycles on most statuses, −6 at worst (`long`) | `python -m examples.fft_corr.fidelity`; `test_pysim_timing_is_within_tolerance_of_the_rtl` |
| interval between one-frame commands | 264 cycles, the RTL's | `test_pysim_streams_commands_at_the_rtl_interval` |

## What is open

- The correlator returns all of `z`; a peak search, in hardware or on the host, is not part of it.
- `SH = 9` is fixed at build time. Inputs louder than 0.25 a component saturate; a scale chosen per
  command would need a field in `CorrCmd`.
- The resources and the clock are csynth's estimates: the build runs no implementation.
