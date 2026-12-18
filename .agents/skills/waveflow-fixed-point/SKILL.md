---
name: waveflow-fixed-point
description: Write the fixed-point arithmetic of a Waveflow kernel -- its bit-exact Python golden with Waveflow's arithmetic toolkit (fixputils, complexutils, the DataArray operators, quantize, cquantize, shift, cshift) and the HLS twin of each call (ap_fixed, complex_utils.hpp cmult / cshift / cx_requantize) -- and choose its formats -- precision, growth, where a scale by a power of two lands, rounding, what saturates rather than wraps -- checked against floating point. Use whenever a Waveflow design multiplies, adds, scales or quantizes fixed-point or complex fixed-point values, a golden must be bit-exact with HLS, or the user asks about an ap_fixed format, precision, overflow or a last-bit mismatch.
---

# Waveflow fixed-point arithmetic

A kernel's golden is the hardware's arithmetic, bit for bit, and its HLS body is the same calls in
C++. Waveflow has a toolkit for both halves, and each Python call has a C++ twin that grows the same
bits. Use it: hand-written arithmetic (re/im formulas, result formats worked out by hand, `>>` to
scale) is where goldens and bodies drift apart, and where a product silently wraps. The kernel's
streams and `run_iter` are the `waveflow-kernel` skill; its loops and pragmas `waveflow-kernel-hls`.

## The toolkit

- **Stored integers** (`waveflow.utils.fixputils`, `waveflow.utils.complexutils`): a value in
  `ap_fixed<W, I>` is its W-bit stored integer `s` (`s * 2^-(W-I)`), in int64 NumPy arrays.
  `fp.Format(W, I, signed=True, q_mode=fp.QMode.AP_TRN, o_mode=fp.OMode.AP_WRAP)`; every op takes and
  returns `(stored, Format)`: `fp.mult`, `fp.add`, `fp.sub`, `fp.shift(s, f, n)`, `fp.fixed_sum`,
  `fp.quantize(s, src, target)`. Complex values are a structured array (`cx.make_complex(re, im, f)`,
  `cx.re_of`, `cx.im_of`): `cx.cmult`, `cx.cmult3`, `cx.cmult_sign`, `cx.conj`, `cx.cadd`, `cx.csub`,
  `cx.cshift(v, f, n)`, and each op's `*_format` (`cx.cmult_format(a, b)`) to name a format without
  computing.
- **`DataArray` operators** (the same arithmetic on the schema types): for `DataArray`s of a
  `FixedField` or a `ComplexField` of one, `a * b`, `a + b`, `a - b` grow to full precision;
  `waveflow.hw.fixpoint` has `shift`, `quantize(a, Target)`, `fixed_sum`, `from_real`, `to_real`;
  `waveflow.hw.complexfield` has `conj`, `cmult_sign(a, s)`, `cshift(a, n)`, `csum`,
  `cquantize(a, CxTarget)`, and `from_complex(values, CxType)` / `to_complex(a)` (complex `from_real` /
  `to_real`: `from_complex` quantizes in the inner type's modes). Wrap stored integers with `array(Elem, data)`
  (`waveflow.hw.arrayutils`). A scalar operand is not taken: put it in a one-element array.
- **The C++**, copied into the design's include directory by a build step,
  `ArithUtilsStep(output_dir="include")` (`waveflow.build.streamutils`; add a `StreamUtilsStep` to the
  same directory, which the headers include; `headers=("complex_utils", "wf_cint")` copies only those):
  `complex_utils.hpp` has `complex_utils::cmult`, `cmult3`, `cmult_sign`, `conj`, `cadd`, `csub`,
  `cshift<N>`, `cx_requantize<CXO, REQ>`, `cwiden<ACC>`, `cx_from_codes<CXT>` (on `wf_cint.h`); `fixed_utils.hpp`
  has `fixed_utils::shift<N>(x)` for a real `ap_fixed` / `ap_ufixed`. Real values are otherwise plain
  `ap_fixed`, whose operators already grow at full precision.

## The rules (all of them, every time)

1. **The golden is the hardware's arithmetic.** Compute on stored integers through the toolkit
   above, vectorized (no Python loop over elements), so every intermediate has the format the
   hardware's operator gives it. Never write a complex product's four products and its re/im sums by
   hand, never type a result format you worked out (`Format(37, 9)`: take it from the op, or from
   `cx.cmult_format`), and never compute in float and quantize the result: that is a reference, not
   a golden. Float belongs in the test (rule 4).
2. **Full precision through the datapath, then one quantization** at a point you state, in modes you
   state: rounding (`AP_TRN` floors, `AP_RND` rounds half up) and overflow (`AP_WRAP` or `AP_SAT`).
   Products and sums never lose a bit (a product of `<Wa, Ia>` and `<Wb, Ib>` is `<Wa+Wb, Ia+Ib>`; a
   complex product `<2W+1, 2I+1>`; a sum gains an integer bit); `quantize` / `cquantize` /
   `cx_requantize` is the only place a value is lost. Saturate unless the spec wants wrap: a wrapped
   overflow turns the loudest sample into a wrong sign.
   - **The modes are the target's.** A stream's element type usually carries the defaults,
     `AP_TRN, AP_WRAP`; quantizing into it truncates and wraps. Give the quantization a type of its
     own with the output's `W, I` and the modes you chose
     (`FixedField.specialize(W, I, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)`); its stored bits are
     the output's. Take `W, I` from the output's field, not retyped: `Out.bitwidth`, `Out.int_bits`
     (also `Out.q_mode`, `Out.o_mode`, `Out.get_format()`).
   - **A multiply whose result is an operand's type is a hidden quantization.** `std::complex<ap_fixed>`'s
     `operator*`, `a *= b`, or a library multiply such as the FFT's `ssr_cmul` rounds the product
     back into an operand's format, in that format's modes (usually `AP_WRAP`). If the product can
     exceed that range (a product of two spectra in `ap_fixed<27,13>` does), it wraps, silently.
     Multiply with `complex_utils::cmult`, or into an `ap_fixed` wide enough for the product.
3. **Scaling by 2^N is a move of the binary point**: `fp.shift` / `cx.cshift` / `fixpoint.shift` /
   `complexfield.cshift` in Python, `fixed_utils::shift<N>` / `complex_utils::cshift<N>` in C++
   (`N < 0` divides). The bits are kept, only the format changes: exact and free in hardware. Never
   `>>` a stored integer or an `ap_fixed` (`>>` keeps the type, so it drops the low bits: a second,
   truncating quantization), and never multiply by `0.25`. The scale goes **before** the one
   quantization.
4. **Choose the formats before writing the golden, then test them against floating point.**
   - The range of each input (from the spec, not from the type: an `ap_fixed<18,4>` holding values
     within +-2 has two integer bits to spare).
   - The worst-case growth: a complex product's component is `|ar br| + |ai bi|`, reached at a
     corner; a sum of N terms grows by `log2 N`.
   - The scale `2^-S` that puts that worst case inside the output's range: the smallest `S` that fits,
     checking the corner exactly (`ap_fixed<16,2>` holds `[-2, 2)`: a worst case of 4 needs `S = 2`,
     since 4/2 = 2 does not fit).
   - What saturates beyond those ranges, and the precision left (the output's step `2^-(W-I)`).
   Then a test compares the golden with the same math in NumPy floating point (`to_real` /
   `to_complex` / `fp.to_float` of the inputs; `from_real` / `from_complex` to make them) and asserts
   a stated bound: half an output step a component when only a final round-to-nearest loses
   anything, a step for truncation, and a bound relative to the peak when stages in between quantize
   (`examples/fft_corr`'s `float_check`). Test the corner that decides `S`, and saturation beyond
   the ranges.
5. **The HLS body copies the golden's calls, one for one** (the table below), with the types from
   the generated headers (`<elem>_array_utils::value_type`) and the scale a named constant generated
   from the Python. If a step has no twin, do not hand-roll it in one language only: propose the
   missing helper (`waveflow-start`'s rule on gaps).
6. **Choose the cheap form of each multiply in the golden**, because rule 5 carries it to the
   hardware unchanged and HLS cannot see what the values will be.
   - **A product by a sign is not a multiply.** A pilot, a QPSK symbol or a twiddle that is only
     ever `+-1 +- j` only negates and adds parts, which adders do. Through `cmult` as an
     `ap_fixed<2,2>` it costs multipliers, because a `<2,2>` also holds -2 and 0 and HLS keeps them:
     in `examples/chest_kr` this cost 12 DSPs. Use `cx.cmult_sign(va, a, vs, s)` /
     `complex_utils::cmult_sign(a, s)`: the C++ reads only the sign bits of `s`, and the result is
     `(W+2, I+2)` (`cx.cmult_sign_format(a)`: two bits, since `-min - min` is `2^I`), narrower than
     `cmult`'s, which also narrows every later product. The Python checks each part of `s` is `+1`
     or `-1`.
   - **A complex product on DSPs is `cmult3`**: the same bits as `cmult` with three multiplies
     instead of four (a quarter of the DSPs), the pre-add landing in the DSP's pre-adder. Use
     `cmult` when the operands are narrow enough for fabric, or the extra adder's width costs more
     than the multiply it saves; say which. **Pass first the operand shared across lanes** (a weight
     applied to every antenna): `cmult3(a, b)` sums `ar + ai`, which is then made once outside the
     DSPs. In `examples/chest_kr` the other order put a pre-add per antenna in a DSP of its own, and
     HLS chained it with the multiply in one cycle (3.39 ns against 2.92 ns at 4 ns, Vitis 2025.1).
     The golden passes them in the same order (rule 5); the bits do not change.

## Float first, and the metric that chooses

When the algorithm is still open (`waveflow-architecture`, *From the answer to the brief*), the golden
starts in floating point, before any format:

1. **The candidate in float**, beside a **simple baseline** (what a first implementation would do) and a
   **bound** (a genie that knows what no receiver knows).
2. **Judge them by the brief's metric**, the operational one -- for a channel estimator the SNDR loss of
   an MMSE equalizer against the true channel, not the channel's NMSE -- over the workload's sweep, as
   curves (`curves.py`, a CSV and a figure).
3. **The curves may change the algorithm.** If the candidate misses the target, say so with the numbers,
   propose the change and let the person choose; write the change into the brief.
4. **Then the fixed point**, bit-exact, as one function per hardware stage (what each kernel's `run_iter`
   will call), the formats chosen by the rules above, and its loss stated **in the same metric** (a
   hundredth of a dB is a typical target).

The worked case is `chest_kr` (`examples/chest_kr/index.md`: `golden.py`, `curves.py`): Gaussian kernel regression became a
profile-aware Wiener filter on the SNDR curves.

## Each Python call and its C++ twin

| Python (stored integers / `DataArray`) | C++ (Vitis HLS) |
|---|---|
| `fp.mult`, `fp.add`, `fp.sub` / `a * b`, `a + b`, `a - b` (real) | `a * b`, `a + b`, `a - b` on `ap_fixed`, into `auto` or a type wide enough |
| `fp.fixed_sum` / `fixpoint.fixed_sum` | an accumulator `ap_fixed<W + ceil(log2 N), I + ceil(log2 N)>`, `acc += x` |
| `fp.quantize(s, src, Target)` / `fixpoint.quantize(a, Target)` | `ap_fixed<W, I, Q, O> y = wide;` (an assignment quantizes, in the target's modes) |
| `fp.shift(s, f, n)` / `fixpoint.shift(a, n)` | `fixed_utils::shift<N>(x)` (`fixed_utils.hpp`): the bits kept, the type `ap_fixed<W, I + N>` in the same modes |
| `cx.cmult` / `a * b` (complex) | `complex_utils::cmult(a, b)` (never `std::complex` `operator*`) |
| `cx.cmult3` | `complex_utils::cmult3(a, b)`: the same bits, three multiplies |
| `cx.cmult_sign(va, a, vs, s)` / `complexfield.cmult_sign(a, s)` (`s` only `+-1 +- j`) | `complex_utils::cmult_sign(a, s)`: negations and adds, `(W+2, I+2)` |
| `cx.conj` / `complexfield.conj(a)` | `complex_utils::conj(a)` |
| `cx.cadd`, `cx.csub` / `a + b`, `a - b` (complex) | `complex_utils::cadd(a, b)`, `complex_utils::csub(a, b)` |
| `cx.cshift(v, f, n)` / `complexfield.cshift(a, n)` | `complex_utils::cshift<N>(z)` |
| `fp.quantize` per component / `complexfield.cquantize(a, CxReq)` | `complex_utils::cx_requantize<cx_out_t, req_t>(z)`, `req_t` = `ap_fixed<W, I, Q, O>` with the modes |
| widen into an accumulator (exact) | `complex_utils::cwiden<acc_t>(z)` |
| a complex built from stored codes (`cx.make_complex`) | `complex_utils::cx_from_codes<cx_t>(codes)` |

## The shape

A complex multiply scaled into the next block's format (`examples/fft_corr`'s `conj_mult` is the
worked example; `cmult` there takes `conj(y)`):

```python
from waveflow.hw.complexfield import ComplexField, cquantize, cshift
from waveflow.hw.fixpoint import FixedField
from waveflow.utils.fixputils import OMode, QMode

S = 2                                            # from rule 4: the worst case, 4, lands on 1
Req = FixedField.specialize(16, 2, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)
CxReq = ComplexField.specialize(Req)             # the output's W, I with the chosen modes

def cmul_scale(x, h):                            # DataArrays of the input's ComplexField
    return cquantize(cshift(x * h, -S), CxReq)   # full precision, point moved, ONE quantization
```

```cpp
#include "complex_utils.hpp"
typedef ap_fixed<16, 2, AP_RND, AP_SAT> req_t;   // the output's <W, I>, the chosen modes
static inline cx_out_t cmul_scale(const cx_in_t& x, const cx_in_t& h) {
#pragma HLS INLINE
    return complex_utils::cx_requantize<cx_out_t, req_t>(
        complex_utils::cshift<-CMUL_S>(complex_utils::cmult(x, h)));
}
```

## Which page to read before which step

With `waveflow_get_doc` (MCP) or `waveflow kb --text doc <path>`; look every API name up
(`waveflow kb --text usage <Symbol>`) -- **do not guess one**.

| step | page |
|---|---|
| fixed-point formats, `QMode` / `OMode`, the defaults | `schema/python/fixpoint.md` |
| the operators, full precision, one `quantize` | `vectorization/python/numerical.md`, `vectorization/python/fixed.md` |
| complex values and their growth, `cshift` | `schema/python/complex.md`, `vectorization/python/complex.md` |
| `complex_utils.hpp` in a lane loop, `cx_requantize` | `vectorization/hls/complex.md` |
| a worked choice of scale, the float check | `examples/fft_corr/precision.md`, `examples/fft_corr/mult.md` |

## Before you finish, check your own work

- [ ] Every operation in the golden is a toolkit call or operator; no re/im formula, no typed-in
      result format, no float in the datapath, no loop over elements.
- [ ] One quantization, after the scale, into a type whose modes you chose and stated (saturating
      unless the spec says otherwise); nothing quantizes into an operand's type on the way.
- [ ] Every scale by a power of two is `shift` / `cshift`; no `>>` on a value, in Python or C++.
- [ ] The formats are written down (each step's `<W, I>`), the scale is derived from the worst case,
      and a test checks the corner that decides it.
- [ ] A test compares the golden with floating point against a stated error bound.
- [ ] The HLS body is the golden's calls, one for one, from the table; its types come from the
      generated headers, its scale from a named constant.
- [ ] No multiply by a value that is only a sign (`cmult_sign`); each complex product on DSPs is
      `cmult3`, or the reason for `cmult` is stated.
