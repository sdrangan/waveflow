---
title: Results
parent: A channel estimator for 5G NR uplink
nav_order: 9
summary: "Every number the channel estimator quotes, with its part, clock, tool version and source: the SNDR losses on the ray-traced channels, the fixed point's 0.001 dB, the sweep over P, csynth on Vitis HLS 2025.1 (44 DSPs and 52 BRAM_18K for the estimator at P = 8), the RTL latency (108,122 cycles) and pysim's 3 cycles against it, the equalizer's 5.9 Mbit buffer; and the questions left open."
---

# Results

## The numbers

| quantity | value | part, clock | source | tool |
|---|---|---|---|---|
| SNDR loss, profile-aware Wiener, 0-20 dB SNR | 0.13-0.18 dB street canyon, 0.21-0.30 dB Munich | | `curves.py` | numpy |
| SNDR loss, at 30 dB SNR | 0.46 dB street canyon, 0.61 dB Munich | | `curves.py` | numpy |
| SNDR loss, Gaussian kernel regression (oracle width) | 0.4-0.7 dB street canyon, 1.2-2.3 dB Munich | | `curves.py` | numpy |
| SNDR loss, linear interpolation; the genie LMMSE | 2.4-3.8 dB; 0.03-0.09 dB | | `curves.py` | numpy |
| the fixed point's own loss | 0.001 dB at 30 dB SNR | | `test_chest_kr_golden.py` | numpy |
| the FIR, cycles a subcarrier | 33 at P = 8 | xczu48dr, 250 MHz | the body's loop | |
| latency, P = 8, the last pilot to the estimate's last word | 108,124 seeded; 108,120 calibrated | xczu48dr, 250 MHz | pysim | records from xsim, Vitis 2025.1 |
| latency, P = 8, at RTL | 108,122 cycles (0.43 ms); 108,126 from the DMRS symbol's last word | xczu48dr, 250 MHz | xsim | Vitis 2025.1 |
| latency, P = 16 | 55,708 cycles (0.22 ms) | xczu48dr, 250 MHz | pysim, seeds | |
| pysim against RTL, end to end | 3 cycles early a slot | xczu48dr, 250 MHz | xsim | Vitis 2025.1 |
| throughput at RTL | a `Status` every 124,996 cycles, four slots back to back | xczu48dr, 250 MHz | xsim | Vitis 2025.1 |
| the estimator, P = 8 | 44 DSP, 52 BRAM_18K, 4,344 FF, 7,286 LUT; interval 111,461 | xczu48dr, 4 ns (2.91 ns estimated) | csynth | Vitis HLS 2025.1 |
| `rx` | 12 DSP, 2 BRAM_18K, 763 FF, 710 LUT | xczu48dr, 4 ns | csynth | Vitis HLS 2025.1 |
| `fir`, P = 4 / 8 / 16 | 16 / 32 / 64 DSP; 50 / 50 / 52 BRAM_18K | xczu48dr, 4 ns | csynth | Vitis HLS 2025.1 |
| the estimator with `cmult3` and sign adds | about 24 DSP | xczu48dr | estimated, not rerun | |
| the equalizer's buffer at P = 8 | 5.9 Mbit (about 20 UltraRAM) | xczu48dr | arithmetic, the datasheet | |

Implementation (place and route) was not run: the resources are csynth's estimates.

## What is open

From the brief's questions for the user:

1. Is a single front-loaded DMRS symbol right, or are additional positions (interpolation in time)
   needed for high Doppler?
2. 4 antennas and one layer, or more (MIMO, DMRS type 2)?
3. T = 65, or shorter? 33 taps halve the MACs and cost Munich about 0.1 dB.

And from the build: the leaner arithmetic (`cmult3`, the sign by adds) is expected to save about 20 DSPs
and has not been rerun; the equalizer, which pays for the latency in memory, is not built.
