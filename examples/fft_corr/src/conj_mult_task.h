#ifndef EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
#define EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
// conj_mult_task.h -- the correlator's multiply (HAND-WRITTEN), the HLS twin of
// examples/fft_corr/fft_corr.py::ConjMult and its model conj_mult().
//
// Per word: R bins of each spectrum in (xhat from fft_x, yhat from fft_y, aligned to the cycle: the two
// FFTs are one configuration fed in lockstep), R bins of xhat * conj(yhat) out, to the inverse FFT.
//
//   re = xr*yr + xi*yi,  im = xi*yr - xr*yi
//
// Each product is exact in ap_fixed<54,26> and each sum in ap_fixed<55,27>: nothing is rounded until
// the end.  Then ONE quantization: divided by 2^SH (an arithmetic shift, which truncates toward -inf as
// AP_TRN does) into the inverse's input format, saturating rather than wrapping.  Not
// ssr_fft_hls::ssr_cmul: that rounds every partial product into its first operand's type, which here
// is the spectrum's ap_fixed<27,13> (+-4096), and a product of two spectra wraps it.
//
// FREE-RUNNING, as the FFT's own tasks: one word an iteration, forever, acting when both inputs have a
// word.  A loop per frame would spend cycles between frames, and the inverse FFT behind it would see the
// gap (corr_rx_task.h).  No state.
#include "hls_stream.h"
#include <ap_int.h>
#include <ap_fixed.h>
#include "fft_corr_config.h"

static void conj_mult_task(hls::stream<ap_uint<CORR_W_SPEC> >& s_x, hls::stream<ap_uint<CORR_W_SPEC> >& s_y,
                           hls::stream<ap_uint<CORR_W_X> >& m_z) {
    typedef corr_cx_spec::value_type spec_c;      // a forward FFT's bin, ap_fixed<27,13>
    typedef corr_cx_in::value_type in_c;          // the inverse's input sample, ap_fixed<16,2>
    typedef typename spec_c::value_type spec_t;
    typedef typename in_c::value_type in_t;
    typedef ap_fixed<2 * spec_t::width, 2 * spec_t::iwidth> prod_t;            // one product, exact
    typedef ap_fixed<2 * spec_t::width + 1, 2 * spec_t::iwidth + 1> sum_t;     // two summed, exact
    typedef ap_fixed<in_t::width, in_t::iwidth, AP_TRN, AP_SAT> out_t;        // the input bits, saturating

    while (1) {
#pragma HLS PIPELINE II=1
        if (!s_x.empty() && !s_y.empty()) {
            spec_c a[4], b[4];
            in_c z[4];
#pragma HLS ARRAY_PARTITION variable=a complete
#pragma HLS ARRAY_PARTITION variable=b complete
#pragma HLS ARRAY_PARTITION variable=z complete
            corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_x, a);   // the generated lane routines
            corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_y, b);
            for (int q = 0; q < 4; ++q) {
                const prod_t rr = prod_t(a[q].real()) * prod_t(b[q].real());
                const prod_t ii = prod_t(a[q].imag()) * prod_t(b[q].imag());
                const prod_t ir = prod_t(a[q].imag()) * prod_t(b[q].real());
                const prod_t ri = prod_t(a[q].real()) * prod_t(b[q].imag());
                const sum_t re = sum_t(rr) + sum_t(ii);
                const sum_t im = sum_t(ir) - sum_t(ri);
                const out_t ore = re >> CORR_SH;
                const out_t oim = im >> CORR_SH;
                z[q] = in_c(in_t(ore), in_t(oim));
            }
            corr_cx_in::write_stream_lane<CORR_W_X>(z, m_z);
        }
    }
}

#endif  // EXAMPLES_FFT_CORR_CONJ_MULT_TASK_H
