---
title: The matched filter's golden
parent: A matched filter as a vector program
nav_order: 3
---

# Golden

## The golden

The golden is NumPy on stored integers (`examples/vecunit_mf/mf_golden.py`): the exact complex product,
then one quantization to `Y`'s format.

```python
def mf_golden(xr, xi, fx_, rr, ri, fr, fy):
    xr, xi = np.asarray(xr)[:, None], np.asarray(xi)[:, None]
    p_rr, fp = fx.mult(xr, fx_, rr, fr)
    p_ii, _ = fx.mult(xi, fx_, ri, fr)
    p_ri, _ = fx.mult(xr, fx_, ri, fr)
    p_ir, _ = fx.mult(xi, fx_, rr, fr)
    re, f_re = fx.add(p_rr, fp, p_ii, fp)  # Re(conj(x) r) = xr rr + xi ri
    im, f_im = fx.sub(p_ri, fp, p_ir, fp)  # Im(conj(x) r) = xr ri - xi rr
    return fx.quantize(re, f_re, fy), fx.quantize(im, f_im, fy)
```

Every product and sum is exact; the only loss is the last line.

## The formats

| operand | format | quantization |
|---|---|---|
| `X` | `ap_fixed<16,2>` | rounding, saturating |
| `R` | `ap_fixed<16,3>` | rounding, saturating |
| `Y` | `ap_fixed<16,3>` | truncating, saturating |

`X` and `R` round and `Y` truncates, so the unit's one datapath carries both rounding modes.

## The check

There is no floating-point metric: the matched filter is one product and one rounding, so the golden is
the specification. What is checked is that the unit computes it bit for bit:

- the interpreter running the three programs equals `mf_golden`, for 3, 4, 7 and 8 antennas, frames of
  5, 32 and 37 samples, and both pass orders (`test_matched_filter_is_bit_exact`);
- full-scale inputs saturate `Y` and still match (`test_saturation_is_exercised`);
- pysim and the RTL equal the interpreter ([pysim](pysim.md), [RTL](rtl.md)).
