---
title: The correlator's precision
parent: An FFT correlator from library FFTs
nav_order: 2
---

# Precision

The arithmetic is decided before the golden is written, because the golden is the hardware's
arithmetic, bit for bit: the FFT's own model forward on `x` and on `y`, the multiply below, the model
inverse ([The Python model](model.md)).

## The formats

| where | format | from |
|---|---|---|
| `x`, `y` in | `ap_fixed<16,2>` (range ±2) | the FFT's default input |
| `xhat`, `yhat` | `ap_fixed<27,13>` | the forward FFT's `out_fmt`: it grows by `log2 L` bits |
| `zhat` | `ap_fixed<16,2>` | the inverse's input, the same format as the forward input |
| `z` out | `ap_fixed<27,3>` | the inverse's `out_fmt`: its `1/L` is a move of the binary point |

The problem is the middle: a product of two `ap_fixed<27,13>` spectra can be far outside the inverse's
input, ±2.

## The scale

`mult` computes `xhat * conj(yhat)` in three steps:

1. each of the four partial products exactly, in `ap_fixed<54,26>`;
2. the two sums exactly, in `ap_fixed<55,27>` (`re = xr*yr + xi*yi`, `im = xi*yr - xr*yi`);
3. **one** quantization: divide by `2^SH` with `SH = 9`, truncate, and **saturate** rather than wrap,
   into `ap_fixed<16,2>`.

The division by `2^SH` is a move of the binary point and costs no hardware. In the model it is the
quantization into `ap_fixed<16, 2 + SH>` with the input's bits (`F_MULT_OUT` in `fft_corr.py`); in the
HLS body it is an arithmetic shift into a saturating type ([The multiply](mult.md)).

**Why not the library's complex multiply.** `ssr_cmul`, the FFT's own twiddle multiply, rounds each
partial product into its first operand's type. Here that is `ap_fixed<27,13>`, ±4096, and a product of
two spectra wraps it. Full precision until the one quantization is the only point at which a value can
be lost.

**Choosing `SH`.** `SH = 9` is chosen for inputs up to 0.25 a component. The largest product is then a
few hundred, so it lands under 1, with its step at `2^-5`. `z` is therefore the correlation divided by
`2^9` (`z_value` in `fft_corr.py` undoes it). A louder input saturates: the `test` scenario's loud command
(inputs to 1.9) does on purpose, and the answer is still bit-exact with the golden, which saturates
too.

## How close to the correlation

`float_check` compares one frame's bit-exact `z` with
`np.fft.ifft(np.fft.fft(x) * np.conj(np.fft.fft(y)))` in floating point, the error relative to the peak:

| frames | error, relative to the peak |
|---|---|
| a lagged copy (`y = x` delayed by 37) | under 0.1% |
| independent noise | under 1% |

The lagged copy's peak lands on index `L - 37`, as the correlation says. Both are tested
(`test_the_chain_is_the_correlation`, `test_a_lagged_copy_peaks_at_its_lag`).
