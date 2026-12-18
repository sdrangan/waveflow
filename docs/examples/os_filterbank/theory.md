---
title: The filter bank's theory
parent: One FFT shared by every channel
nav_order: 1
---

# Theory

## The algorithm

Each channel `c` filters its signal `x` with its own FIR `h_c` of `M` taps: `y = x * h_c`. Overlap-save
does it with an FFT of length `L`. The signal is cut into blocks of `L` samples that overlap by
`P = M - 1`: a block is the `P` samples kept from the block before, then `B = L - P` new ones. For each
block,

$$
y_{\text{block}} = \mathrm{IFFT}\big(\mathrm{FFT}(\text{block}) \cdot H_c\big), \qquad H_c = \mathrm{FFT}(h_c),
$$

and the first `P` outputs are dropped: they are wrapped round by the circular convolution. What is left is
the next `B` samples of `x * h_c`. Each job is its own signal, so a job's first block starts from zeros.

Every block takes the FFT **twice**: forward on the block, then inverse on its spectrum times `H_c`. With
one FFT for all channels, a block's second pass is a frame fed back into the same FFT.

## The parameters

| parameter | value | why |
|---|---|---|
| channels `C` | 3 | enough to interleave, and to finish out of order |
| FFT length `L`, samples a cycle `R` | 64, 4 | a frame is `L/R = 16` cycles |
| taps `M` | 17 | so `P = 16` and `B = 48`: a block is 4 words kept and 12 new |
| credits a channel `CR` | 2 | blocks of one channel in the loop at once |
| the filter's scale `H_SCALE` | 16 | `H_c / 16` keeps `X * H_c` in the FFT's input format |
| sample format | `ap_fixed<16,2>`, the FFT's input | |
| part, clock | xczu48dr (RFSoC 4x2), 250 MHz | the platform `SsrFft` is calibrated on |

The metric is the error against the floating-point filter, `np.convolve(x, h_c)`, relative to the
output's peak; the target is under 0.5%.

## Assumptions

- Each channel's filter is loaded once, before its first job, and stays: the filters are resident in
  `post`'s slots.
- A job is its own signal: no overlap carries from one job to the next.
- Inputs stay under 0.25 in magnitude, so `|X| < 16` and the product with `H_c / 16` fits the FFT's input
  format. Nothing saturates in the scenarios.
- Errors are not part of this example: every job is well formed, and every `Status` is `OK`.
