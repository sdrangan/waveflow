---
title: The correlator's multiply in HLS
parent: An FFT correlator from library FFTs
nav_order: 4
---

# The multiply in HLS

`mult` (`examples/fft_corr/src/conj_mult_task.h`) is the one stage with two inputs. It is short, and it
shows two things the other Waveflow examples do not: a stage that runs free on two streams, and a
product scaled into the next block's format with the complex toolkit.

```cpp
static void conj_mult_task(hls::stream<ap_uint<CORR_W_SPEC> >& s_x, hls::stream<ap_uint<CORR_W_SPEC> >& s_y,
                           hls::stream<ap_uint<CORR_W_X> >& m_z) {
    typedef corr_cx_spec::value_type spec_c;      // a forward FFT's bin, ap_fixed<27,13>
    typedef corr_cx_in::value_type in_c;          // the inverse's input sample, ap_fixed<16,2>
    typedef typename in_c::value_type in_t;
    // The one quantization: the inverse's input format, truncated, saturating.
    typedef ap_fixed<in_t::width, in_t::iwidth, AP_TRN, AP_SAT> req_t;
    // The packing factor: bins a word in, samples a word out -- one each a lane.
    const int PF = corr_cx_spec::lane_capacity<CORR_W_SPEC>();
    static_assert(corr_cx_in::lane_capacity<CORR_W_X>() == PF, "a word of z per word of each spectrum");

    while (1) {
#pragma HLS PIPELINE II=1
        if (!s_x.empty() && !s_y.empty()) {
            spec_c a[PF], b[PF];
            in_c z[PF];
#pragma HLS ARRAY_PARTITION variable=a complete dim=1
#pragma HLS ARRAY_PARTITION variable=b complete dim=1
#pragma HLS ARRAY_PARTITION variable=z complete dim=1
            corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_x, a);   // the generated lane routines
            corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_y, b);
            for (int q = 0; q < PF; ++q) {
#pragma HLS UNROLL
                const auto p = complex_utils::cmult(a[q], complex_utils::conj(b[q]));
                z[q] = complex_utils::cx_requantize<in_c, req_t>(complex_utils::cshift<-CORR_SH>(p));
            }
            corr_cx_in::write_stream_lane<CORR_W_X>(z, m_z);
        }
    }
}
```

## A word from each of two streams, free-running

Most Waveflow bodies follow the guide's default shape, a **loop per message**
([Design patterns for loop optimization](../../guide/vectorization/hls/loop_optimization.md)): a blocking
read of the header, then a pipelined loop over the message's words. Here that would be a loop per frame:
256 words of each spectrum, then return. It would be correct, and it would lose a few cycles every frame.

A pipelined loop costs a few cycles to start and drain, so a loop per frame leaves a gap of a few cycles
between frames, and the inverse FFT behind `mult` passes a gap on: a few cycles lost every frame
([Timing](timing.md)). (Before 2026-12-14 the FFT's delay-line commutators turned any gap into the loss of a
whole frame time, half the correlator's rate.) Nothing requires that loss, so `mult` has **no frame loop
at all**. It is the shape of the
FFT's own tasks: one `while (1)` loop, pipelined at II=1, that does a word whenever **both** inputs have
one. The guide gives the pattern, [a free-running element
stage](../../guide/vectorization/hls/loop_optimization.md#a-free-running-element-stage-a-word-whenever-its-inputs-have-one).

Two rules make that loop safe:

- **Test, then read.** The loop reads only after `empty()` says a word is there, on both streams. A
  blocking read at the head of a free-running loop strands a burst's last words in the pipeline, because
  the read of the next word stalls the iteration that would have finished the last.
- **Both or neither.** It reads `s_x` and `s_y` in the same iteration or not at all. Reading one while
  waiting for the other would need a buffer for the one read early. That would be needed if the
  spectra could arrive skewed, but they cannot: `fft_x` and `fft_y` are one configuration fed in
  lockstep by `rx`, so their outputs arrive on the same cycle, and the depth of 4 on each link only
  absorbs a stall.

There is no frame count in `mult`: the FFTs frame by count, and so does every stage downstream. The
frame boundaries exist only in `rx`, which makes them, and `tx`, which reads them from the tags.

## The arithmetic through the complex toolkit

The lane's arithmetic is three calls from `complex_utils.hpp`, each the twin of the Python model's
call in `waveflow.utils.complexutils` ([Precision](precision.md)):

| step | HLS | Python | format |
|---|---|---|---|
| the product, exact | `cmult(a, conj(b))` | `cx.cmult(a, f, *cx.conj(b, f))` | `ap_fixed<56,28>` |
| divided by `2^SH` | `cshift<-CORR_SH>(p)` | `cx.cshift(p, fpr, -SH)` | `ap_fixed<56,19>`, the same bits |
| the one quantization | `cx_requantize<in_c, req_t>(...)` | `fp.quantize(..., F_MULT_OUT)` | `ap_fixed<16,2>`, `AP_TRN, AP_SAT` |

None of it is written by hand: no re/im formula, and no `>>` on a component. `cshift` moves the binary
point, so the division costs no hardware, and the only lossy step is the last one, where the overflow
mode says saturate. Because each step is a library call with a Python twin, the golden and the HLS
cannot drift apart.

## Lanes through the generated routines

Each 216-bit word is four complex bins of `ap_fixed<27,13>`; each 128-bit output word is four samples of
`ap_fixed<16,2>`. The body never slices a word. It calls the **generated** array routines of each
element type, through two short names the build's config header gives them:

```cpp
// fft_corr_config.h (generated by fft_corr_build.render_config)
#include "complex__fixed16_2_array_utils.h"
#include "complex__fixed27_13_array_utils.h"
namespace corr_cx_in = complex__fixed16_2_array_utils;     // x, y, zhat: the FFT's input samples
namespace corr_cx_spec = complex__fixed27_13_array_utils;  // xhat, yhat: a forward FFT's bins
```

`lane_capacity<W>()` is the number of elements a `W`-bit word holds: `PF = 4` here, a compile-time
constant that sizes the lane arrays, which are partitioned (`complete dim=1`) so all four are live in
the same cycle, with the lane loop unrolled. `read_stream_lane<W>(s, a)` reads one word and fills the
`PF` elements of `a`; `write_stream_lane<W>` packs them back. They are the same routines the FFT's own tasks call at its edges, and the same layout
`pack` and `unpack` use in Python, so the three cannot disagree. `rx` splits its 256-bit input word into
an `x` and a `y` word the same way.
