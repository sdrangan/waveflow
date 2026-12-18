---
title: The correlator's golden
parent: An FFT correlator from library FFTs
nav_order: 3
---

# Golden

## Floating point

The reference is numpy's correlation by FFT, `np.fft.ifft(np.fft.fft(x) * np.conj(np.fft.fft(y)))`.
The fixed-point golden is held to it below ([How close to the correlation](#how-close-to-the-correlation)).

## The fixed-point golden

The golden is the hardware's arithmetic, bit for bit, so its arithmetic is decided first. It is built
from the FFT's own bit-exact model and the multiply of [The scale](#the-scale)
(`examples/fft_corr/fft_corr.py`):

```python
def frame_golden(xr, xi, yr, yi):
    ar, ai = fft_model.pipeline(GEO, xr, xi)        # fft_x
    br, bi = fft_model.pipeline(GEO, yr, yi)        # fft_y
    pr, pi = conj_mult(ar, ai, br, bi)              # mult: exact products, one saturating quantization
    return fft_model.pipeline(GEO_INV, pr, pi)      # ifft
```

What the receiver passes on is one generator, `received(cmds)`, yielding `(cmd, frame, x, y, err)`: a
frame cut short is padded with zeros and carries `TLAST_EARLY`, a command with `n = 0` yields one entry
with no data and `BAD_N`, and it stops at the first error. Every golden reads it, so the error rules are
written once:

- `expected(cmds)`: what `m_out` and `m_status` record, the composite's golden and `tx`'s;
- `CorrRx.golden`: the `x` and `y` words and the tags;
- `CorrTx.workload`: the tags and `z` frames `tx` is fed when tested alone.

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

`mult` computes `xhat * conj(yhat)` with the complex toolkit, the same calls in Python
(`waveflow.utils.complexutils`) and in HLS (`complex_utils.hpp`):

1. `conj` and `cmult`, at full precision: nothing is rounded, and the product of two
   `ap_fixed<27,13>` spectra is exact in `ap_fixed<56,28>`;
2. `cshift` by `-SH` (`SH = 9`), a division by `2^9` that moves the binary point: no bit changes, no
   hardware;
3. **one** quantization into the inverse's input format, `ap_fixed<16,2>`, truncated and
   **saturated** rather than wrapped: `fixputils.quantize` per component in Python, `cx_requantize` in
   HLS.

```python
def conj_mult(xr, xi, yr, yi):
    f = GEO.out_fmt
    yc, fc = cx.conj(cx.make_complex(yr, yi, f), f)
    p, fpr = cx.cmult(cx.make_complex(xr, xi, f), f, yc, fc)      # F_PROD = ap_fixed<56,28>, exact
    s, fs = cx.cshift(p, fpr, -SH)                                # / 2^SH: the point moved
    return fp.quantize(cx.re_of(s), fs, F_MULT_OUT), fp.quantize(cx.im_of(s), fs, F_MULT_OUT)
```

`F_MULT_OUT` is the inverse's input format with `AP_TRN, AP_SAT`. [RTL](rtl.md#the-multiply) has the HLS
body.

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
