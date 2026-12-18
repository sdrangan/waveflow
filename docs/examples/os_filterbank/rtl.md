---
title: The filter bank at RTL
parent: One FFT shared by every channel
nav_order: 7
---

# RTL

Vitis HLS, Vivado and xsim 2025.1, the RFSoC 4x2's xczu48dr at 250 MHz; cycles on the XSI testbench's
clock.

## The HLS bodies

The three stage bodies are hand-written: `examples/os_filterbank/src/os_front_task.h`, `os_pre_task.h`,
`os_post_task.h`. Everything else is generated: the schemas' C++, the FFT's sources, the stream blocks'
bodies, a header of the example's constants, and the tops.

## Synthesis

csynth (estimates) for the bank: 40 DSP (24 in the FFT, 16 in `post`'s multiply), 80 BRAM_18K (mostly the
loop's FIFOs, the feedback link's 102 words the largest), 16,193 FF, 19,243 LUT. Every loop at II = 1,
worst slack 0.00 ns at 250 MHz: met, with no margin.

**After place and route** (out of context, Vivado 2025.1, the same part at 4 ns) the margin is real: the
critical path is 3.096 ns, WNS +0.904 ns, and it is inside the FFT, not in the sharing logic. The bank
routes at 12,424 LUT (2,297 of them LUTRAM), 15,553 FF and 40 DSP, and **no BRAM**: csynth's 80 BRAM_18K
all land in distributed RAM.

## RTL against pysim

Every recording at RTL equals pysim's, word for word and TLAST for TLAST, and none is empty: a front alone,
`pre` alone, `post` alone, and the bank on both scenarios (`test_rtl_recordings_match_pysim`). The bank's
timing is pinned (`test_rtl_timing_is_exact`):

| scenario | blocks | frames through the FFT | statuses, channels 0 / 1 / 2 (last at cycle) | FFT busy |
|---|---|---|---|---|
| `test` | 13 | 26 | 2 / 1 / 3 (827 / 1081 / 893) | 38% |
| `long` | 36 | 72 | 3 / 1 / 4 (2315 / 2337 / 2381) | 48% |

**The channels answer out of order.** In `test`, channel 2's first job (one block) is answered at cycle
481, before channel 0's first (three blocks, cycle 737); channel 1, with one five-block job, finishes
last.

## What binds the loop

**The FFT is busy under half the time, and `post` is why.** A frame takes the FFT 16 cycles (`L/R`), and a
gap of `g` idle cycles before it costs `g` more ([its timing](../../guide/dsp/ssr_fft/timing.md)). In the
traced RTL of `long` the FFT's output frames come as close as 20 cycles apart (`pre`'s 4-cycle gap),
median 23. `post` binds: 39-40 cycles a forward frame (it reads and multiplies the frame, 16, then writes
the whole product back, 17, one after the other, as the store-and-forward rule asks) and 19-22 an inverse
one, about 30 on average. "FFT busy" is the frames times 16 over the run, from the counts
(`python -m examples.os_filterbank.fidelity` on the traced run).

## What sharing costs, and saves

The FFT is half the bank: 50% of its routed LUT, 49% of its FF, 60% of its DSP. The sharing logic -- the
arbiter, the demuxes, `pre` and the loop's links -- routes at 3,074 LUT and 4,679 FF with no DSP, about
half an L = 64 FFT (38% / 45% leaving out the bank's own output-port register slices). The arbiter itself
is small (325 LUT, 550 FF); the 184-bit answer demux and the feedback link are the largest pieces.

Without sharing, each block's two passes need two fixed FFTs a channel -- six -- about 37,200 LUT, 47,700
FF and 144 DSP at the standalone fixed size, against 9,343 LUT, 12,236 FF and 24 DSP for the one shared
FFT and its overhead.

## What only RTL found

- **A narrow port must drive its whole net.** The bank's ports are of three widths, and the system top's
  stream nets are the widest, 184 bits. A 32-bit status port drives the low bits of its net, and the rest
  are driven 0: the XSI testbench refuses an X in an accepted beat
  (`test_the_system_top_drives_a_narrow_output_in_full`).
- **pysim's timing was right only after RTL said where it was wrong.** The word-level gates passed while
  pysim ran short; the cause, hop by hop along the RTL's critical path, is in
  [Timing fidelity: os_filterbank](../../evaluation/timing_fidelity/os_filterbank.md), and its result is
  each stage calibrated alone ([Calibration](calibration.md)).
