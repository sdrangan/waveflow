---
title: The correlator's theory
parent: An FFT correlator from library FFTs
nav_order: 1
---

# Theory

## The algorithm

The circular cross-correlation of two frames `x`, `y` of `L` complex samples is

$$
z[k] = \sum_{n=0}^{L-1} x[(n+k) \bmod L]\,\overline{y[n]} ,
$$

`L^2` multiplies done directly. By the correlation theorem it is a product of spectra,

$$
z = \mathrm{IFFT}\big(\mathrm{FFT}(x) \cdot \overline{\mathrm{FFT}(y)}\big),
$$

which is three FFTs and `L` multiplies: two forward transforms, a multiply by the conjugate bin by bin,
and an inverse.

**A lagged copy peaks at its lag.** If `y[n] = x[n - d]`, then
`z[k] = \sum_n x[n+k] \overline{x[n-d]}`, which is largest where the two line up, at `k = -d`: index
`L - d`. That is how a receiver finds a known preamble's delay: `y` is the preamble, `x` what it heard,
and the peak of `|z|` is the delay. Against independent noise, `z` has no peak.

## The parameters

| parameter | value | why |
|---|---|---|
| frame length `L` | 1024 | a preamble-length frame, and one FFT configuration the library has calibrated |
| samples a cycle `R` | 4 | the FFT's rate at 250 MHz: a frame every `L/R = 256` cycles |
| input format | `ap_fixed<16,2>` | the FFT's default input |
| input word | 256 bits: 4 samples of `x` and the 4 of `y` at the same index | both forward FFTs take a word every cycle |
| output format | `ap_fixed<27,3>` | the inverse's output |
| the scale `SH` | 9: `z` is the correlation divided by `2^9` | fits inputs up to 0.25 a component ([Golden](golden.md#the-scale)) |
| frames a command `n` | 1 to 65535 | a command carries any number of frame pairs |
| part, clock | xczu48dr, 250 MHz (4 ns) | the platform the FFT is calibrated on |

The metric is the error of `z` against the floating-point correlation, relative to the peak; the target
is a peak that stands out, under 1% for noise. The rate target is the FFT's: a correlation every 256
cycles while frames arrive back to back.

## Assumptions

- Both frames of a pair arrive together, interleaved word by word on one input. A link that carries `x`
  and then `y` needs one forward FFT, not two ([the exercise](architecture.md#exercise-a-128-bit-link)).
- The host finds the peak. The correlator returns all of `z`; it does not search it.
- Inputs above 0.25 a component saturate the multiply. That is a choice of `SH`, and the answer stays
  bit-exact with the golden, which saturates too.
