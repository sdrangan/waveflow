// A minimal stand-in for Vitis' ap_axi_sdata.h: enough for streamutils_hls.h to compile under g++ in a
// check of the NCO core's arithmetic (tests/dsp/nco/test_hls_core.py).  Not Vitis csim.
#pragma once
#include <ap_int.h>
template <int W, int U, int I, int D>
struct ap_axis {
    ap_int<W> data;
    ap_uint<(W + 7) / 8> keep;
    ap_uint<(W + 7) / 8> strb;
    ap_uint<U == 0 ? 1 : U> user;
    ap_uint<1> last;
    ap_uint<I == 0 ? 1 : I> id;
    ap_uint<D == 0 ? 1 : D> dest;
};
template <int W, int U, int I, int D>
struct ap_axiu {
    ap_uint<W> data;
    ap_uint<(W + 7) / 8> keep;
    ap_uint<(W + 7) / 8> strb;
    ap_uint<U == 0 ? 1 : U> user;
    ap_uint<1> last;
    ap_uint<I == 0 ? 1 : I> id;
    ap_uint<D == 0 ? 1 : D> dest;
};
