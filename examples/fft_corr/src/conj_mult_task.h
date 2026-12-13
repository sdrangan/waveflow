#ifndef EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
#define EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
// conj_mult_task.h -- the correlator's multiply (HAND-WRITTEN), the HLS twin of
// examples/fft_corr/fft_corr.py::ConjMult and its model conj_mult().
//
// Per word: PF bins of each spectrum in (xhat from fft_x, yhat from fft_y, aligned to the cycle: the
// two FFTs are one configuration fed in lockstep), PF bins of xhat * conj(yhat) / 2^SH out, to the
// inverse FFT.  The model is fft_corr.py::conj_mult, the same calls in waveflow.utils.complexutils:
//
//   complex_utils::conj, cmult   full precision, nothing rounded (ap_fixed<56,28>)
//   complex_utils::cshift<-SH>   divided by 2^SH: a move of the binary point, no hardware
//   complex_utils::cx_requantize the ONE quantization, into the inverse's input format, truncated
//                                and saturated rather than wrapped
//
// Not ssr_fft_hls::ssr_cmul: that rounds every partial product into its first operand's type, which
// here is the spectrum's ap_fixed<27,13> (+-4096), and a product of two spectra wraps it.
//
// FREE-RUNNING, as the FFT's own tasks: one word an iteration, forever, acting when BOTH inputs have a
// word, and reading neither otherwise (test, then read: a blocking read at the head of a free-running
// loop strands a burst's tail).  A loop per frame would spend cycles between frames, and the inverse
// FFT behind it would see the gap.  No state.
#include "hls_stream.h"
#include <ap_int.h>
#include <ap_fixed.h>
#include "fft_corr_config.h"
#include "complex_utils.hpp"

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

#endif  // EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
