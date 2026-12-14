---
title: SSR FFT resource results
parent: Waveflow's FFT, at full rate
nav_order: 3
summary: "What the full-rate FFT costs on the RFSoC 4x2, L = 16 to 4096, against the vendor core: the same DSPs exactly (12 per stage boundary), comparable LUTs up to L = 1024, and from L = 1024 up more BRAM and flip-flops -- the commutators' buffers and the two-frame reorder buffer, the memory that lets frames overlap. Read from csynth's XML by ssr_fft_measure."
---

# Resources

The HLS estimates (Vitis HLS 2025.1) for the whole `SsrFft` top, RFSoC 4x2 at 250 MHz, input `ap_fixed<16, 2>`,
twiddles `<18, 2>`, ping-pong reorder, buffered commutators -- read from csynth's XML by `ssr_fft_measure` into `measured.json`. The
vendor core's are its own csynth records on the platform (the `VitisFft` example).

![DSP, BRAM, LUT and FF against L, SsrFft and VitisFft, one panel each; the two DSP lines coincide](images/resources.svg)

| L | DSP | BRAM (18K) | LUT | FF | `VitisFft` DSP / BRAM / LUT / FF |
|---|---|---|---|---|---|
| 16 | 12 | 5 | 5,414 | 3,016 | 12 / 0 / 7,998 / 4,679 |
| 64 | 24 | 6 | 9,837 | 5,601 | 24 / 0 / 13,044 / 8,469 |
| 256 | 36 | 34 | 14,225 | 10,633 | 36 / 28 / 19,262 / 12,952 |
| 1024 | 48 | 54 | 22,519 | 26,203 | 48 / 40 / 23,069 / 19,237 |
| 4096 | 60 | 154 | 43,444 | 76,740 | 60 / 55 / 28,388 / 25,356 |

## What they say

- **The DSPs are the same, exactly: `12·(S − 1)`.** One twiddle rotation per lane per stage boundary,
  three DSPs per complex multiply -- the arithmetic is the vendor's, so its cost is too. The two lines
  in the DSP panel coincide.
- **LUTs are comparable up to `L = 1024`** (lower), and about 50% higher at 4096.
- **The throughput is paid for in memory, from `L = 1024` up.** At 4096, about three times the vendor's
  BRAM and flip-flops. Two things hold more data than the vendor's frame-at-a-time chain does: the
  commutators' ping-pong buffers -- each holds two groups, `2R·D` samples, and the large-`D` ones are in
  the transposer, after the first stage and before the reorder -- and the reorder's two-frame buffer. That is the memory that
  lets frame `k + 1` be inside the FFT while frame `k` still is.
- **Timing is met at every length**, with the least margin at `L = 4096` (estimated clock 2.92 ns
  against the 2.92 ns the 4 ns period leaves after HLS's uncertainty).

Per sample processed, the comparison turns around: at `L = 1024` the vendor core spends its 48 DSPs
on one frame every 2,556 cycles, this one on a frame every 256.

## Where it could shrink

Not attempted yet, and each is a measurable trade:

- **The reorder buffer** can be one frame instead of two, with read and write address patterns that
  alternate frame by frame -- half the memory, the classic trick.
- **The SOB reorder** already uses whole-frame blocks; its cost is the five cycles a frame, not memory.
- **Commutator mapping**: at `L = 4096` the three `D = 256` buffers take flip-flops and LUTs as well as
  BRAM (about 16.7k FF each, against 9.4k for the delay lines they replaced); steering them to BRAM
  explicitly, rather than leaving it to HLS, is untried. (`plans/ssr_fft_gap_throughput.md`, Stage 2.)
