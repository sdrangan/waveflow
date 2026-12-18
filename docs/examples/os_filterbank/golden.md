---
title: The filter bank's golden
parent: One FFT shared by every channel
nav_order: 3
---

# Golden

## The formats

| where | format | from |
|---|---|---|
| samples in, the FFT's input | `ap_fixed<16,2>` | the FFT's default input |
| bins out of the forward FFT | `ap_fixed<23,9>` | the FFT's `out_fmt`, 184-bit words of four |
| `H_c / 16`, stored in `post`'s slots | `ap_fixed<16,2>` | the FFT's input format |
| `X * H_c / 16`, fed back | `ap_fixed<16,2>` | the FFT's input again |
| the inverse's output | read as `ap_fixed<23,3>` (`inv_out_fmt`) | the same bits: the `1/L` is a move of the binary point |

`H_c` is stored divided by `H_SCALE = 16`, so the product of a bin and the filter fits the FFT's input
format again. The output is the filtered signal divided by 16.

## The fixed-point golden

**Bit-exact by construction**: the FFT's own model forward, the library's `complexMultiply` model for
`X * H_c` (partial products in the bins' format, into the FFT's input format, as `post`'s
`ssr_cmul<out_t, in_t, in_t>` does), the model inverse, the first `PW = 4` words dropped:

```python
def block_golden(xr, xi, hr, hi):
    fr, fi = fft_model.pipeline(GEO.direction(False), xr, xi)
    yr, yi = multiply(fr, fi, hr, hi)
    zr, zi = fft_model.pipeline(GEO.direction(True), yr, yi)
    return zr[PW:], zi[PW:]
```

`job_golden(ch, x)` runs a job block by block, the overlap zero before its first block.

## How close to the filter

`float_check(ch, x)` compares `16 * y` with `np.convolve(x, h_c)` in floating point. Every job of both
scenarios is within **0.35%** of the output's peak; the test allows 0.5%
(`test_the_chain_is_the_filter`).
