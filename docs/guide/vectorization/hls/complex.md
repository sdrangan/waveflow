---
title: "Vitis: complex arrays"
parent: HLS
grand_parent: Vectorization
nav_order: 3
audience: hls
applies_to: [ComplexField]
api: [read_array_lane, read_array_slice, cmult, cmult3, cmult_sign, conj, cshift, cx_requantize]
summary: "Vectorized complex arrays in Vitis — the std::complex / wf_cint element storage and the lane loop over complex values, building on the raw-array pattern; complex_utils.hpp's full-precision cmult (cmult3 in three multiplies, cmult_sign by a sign +-1 +- j with no multiplier) / cadd / csub / conj, cshift (a scale by 2^N as a move of the binary point) and cx_requantize (the one lossy step, e.g. saturating into the next block's input format)."
---

# Vectorized arrays in Vitis — complex

Complex samples are the workhorse of wireless signal processing — IQ data, channel estimates, beamforming
weights. Waveflow's `ComplexField` is a first-class element type, which means **a complex array serializes
and vectorizes through exactly the same machinery as a scalar array** — the `<type>_array_utils` helpers
from [raw](./raw.md) / [struct](./struct.md) — with complex arithmetic supplied by a generated
`complex_utils.hpp`. This page is the complex-specific walkthrough; for the Python-side numpy model see
[Complex vectorization](../python/complex.md).

## The complex element type

A `ComplexField` over a scalar inner field maps to a C++ element type:

| inner | C++ `cpp_type` |
|---|---|
| `FloatField` | `std::complex<float>` / `std::complex<double>` |
| `FixedField` | `std::complex<ap_fixed<…>>` |
| `IntField`   | `wf_cint<W>` — a 2-`ap_int` struct (`std::complex<ap_int>` is non-standard) |

Each element is an interleaved `(re, im)` pair of `data_bw`-bit components, so its width is `2·data_bw` and
its packing factor over a `WORD_BW` channel is `pf = WORD_BW / (2·data_bw)`.

## Code generation

Generate the complex element's packing the same way as any element — name the `ComplexField` type:

```python
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.fixpoint import FixedField

CFixed = ComplexField.specialize(FixedField.specialize(16, 4, signed=True))

dag.add(ArrayUtilsStep(CFixed, [64, 128]))    # generates <type>_array_utils.h for the complex element
```

This emits the usual `<type>_array_utils::` namespace (`pf<>` / `lane_capacity<>`, `read_array_slice` /
`read_array_lane`, and the write/stream variants) — complex elements pack/unpack like any other, re in the low
`data_bw` bits and im in the high `data_bw` bits of each slot. The arithmetic comes from two headers shipped
with Waveflow:

- **`complex_utils.hpp`** — `cmult` / `cadd` / `csub` / `conj` over the complex `cpp_type`, the explicit
  re/im formula at full precision (not `std::complex operator*`, which would FMA-contract / requantize);
  `cshift<N>`, a scale by `2^N` that moves the binary point and keeps the bits (free in hardware); and
  `cx_requantize<CXO, REQ>`, the one lossy step, into a working format with its rounding and overflow
  modes. Each has a Python twin in `waveflow.utils.complexutils`.
- **`wf_cint.h`** — the integer-inner complex struct.

Both come into the design's include directory from a build step, beside the `StreamUtilsStep` they include
(see [ArithUtilsStep](../../build/codegen.md#arithutilsstep)):

```python
from waveflow.build.streamutils import ArithUtilsStep

dag.add(ArithUtilsStep(output_dir="include", headers=("complex_utils", "wf_cint")))
```

## Reading, computing, writing

Because the element is first-class, the kernel is the same shape as the scalar [raw](./raw.md) case —
just a complex element type and `complex_utils::` arithmetic. A complex multiply over two arrays:

```cpp
#include "cfixed_array_utils.h"
#include "complex_utils.hpp"
namespace au = cfixed_array_utils;

au::value_type a[N], b[N], y[N];               // complex elements (std::complex<ap_fixed>)
au::read_array_slice<WORD_BW>(a_words, a);     // whole array resident (static-size overload)
au::read_array_slice<WORD_BW>(b_words, b);

for (int i = 0; i < N; ++i) {
#pragma HLS PIPELINE II=1
    y[i] = complex_utils::cmult(a[i], b[i]);   // full-precision complex multiply
}

au::write_array_slice<WORD_BW>(y, y_words, 0, N);
```

`conj` / `cadd` / `csub` follow the same shape (`complex_utils::conj(a[i])`, etc.). Two cheaper forms of the
product compute the same values:

- **`complex_utils::cmult3(a, b)`**: `cmult`'s bits and result type in three multiplies instead of four (the
  Gauss form, `k1 = br(ar + ai)`, `k2 = ar(bi - br)`, `k3 = ai(br + bi)`), each sum landing in a DSP's
  pre-adder: a quarter fewer DSPs. Python twin `complexutils.cmult3`.
- **`complex_utils::cmult_sign(a, s)`**: `a` times a sign, `s` only ever `+-1 +- j` (a pilot, a QPSK
  symbol). It reads only the sign bits of `s`, so it is negations and adds, no multiplier, and its result
  is `(W+2, I+2)` -- narrower than `cmult`'s `(2W+1, 2I+1)`. Python twin `complexutils.cmult_sign`, which
  checks that `s` is a sign. Through `cmult`, an `ap_fixed<2,2>` sign costs multipliers: HLS cannot know it
  never holds -2 or 0.

Call them **qualified**
(`complex_utils::conj`): an unqualified `conj` on a `std::complex` argument resolves to `std::conj` via ADL,
which is not the full-precision Waveflow operator.

**Scaling into the next block's format.** A full-precision product is far wider than the next block's
input. Scale it with `cshift`, which only moves the binary point, then quantize **once** with
`cx_requantize`, saturating rather than wrapping. The `<W, I>` of a product of two `ap_fixed<27,13>`
spectra, divided by `2^9` into an `ap_fixed<16,2>` input:

```cpp
typedef ap_fixed<16, 2, AP_TRN, AP_SAT> req_t;                    // the input format, saturating
const auto p = complex_utils::cmult(a, complex_utils::conj(b));   // ap_fixed<56,28>, exact
in_c z = complex_utils::cx_requantize<in_c, req_t>(complex_utils::cshift<-9>(p));
```

The Python is the same three calls: `complexutils.cmult`, `complexutils.cshift`, then
`fixputils.quantize` on each component ([the correlator's precision](../../../examples/fft_corr/golden.md#the-scale)).

For lane-level throughput, the [raw lane loop](./raw.md#the-lane-loop)
works unchanged — `read_array_lane<WORD_BW>` delivers `LW` complex lanes per word and you unroll
`complex_utils::cmult` across them, with the lane arrays `ARRAY_PARTITION ... complete dim=1`. Note that because a complex element is `2·data_bw` bits, a *real* array
of the same `data_bw` packs **twice** the lanes per word — the real-vs-complex throughput difference is just
the packing factor.

## Worked example

`examples/snippets/schemas/complex` is the bit-exact conformance: it lays operands out with `arrayutils.write_array`,
runs `cmult` / `cmult3` / `cmult_sign` / `cadd` / `csub` / `conj` kernels built from the `<type>_array_utils` serialization helpers +
`complex_utils.hpp`, and checks the C++ words against the Python `DataArray[ComplexField]` model —
bit-for-bit, on real Vitis.

## See also

- [Complex vectorization](../python/complex.md) — the Python-side numpy complex model.
- [`raw`](./raw.md) — the packing factor and lane loop (apply to complex unchanged).
- [Serialization](../../schema/hls/serialization.md) — the schema-level packing model.
