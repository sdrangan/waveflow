#ifndef WAVEFLOW_FIXED_UTILS_HPP
#define WAVEFLOW_FIXED_UTILS_HPP

// Vitis HLS fixed-point toolkit for real ap_fixed / ap_ufixed values: the C++ twins of the
// waveflow.utils.fixputils operations that the native ap_fixed operators do not already give.
//
//   fixputils.mult / add / sub     ->  a * b, a + b, a - b   (native: full precision, exact)
//   fixputils.quantize(s, src, T)  ->  T y = x;              (native: an assignment, T's modes)
//   fixputils.shift(s, f, n)       ->  fixed_utils::shift<N>(x)          (this header)
//
// shift<N> scales by 2^N by moving the binary point: the stored bits are kept and only the type
// changes, ap_fixed<W, I> -> ap_fixed<W, I + N> (shift_format), so it is exact and costs no
// hardware.  A negative N divides.  Never `x >> n` instead: ap_fixed's >> keeps the type and drops
// the low bits, a second (truncating) quantization.  complex_utils::cshift<N> is the complex twin.
// Copied into a design's include/ by waveflow.build.streamutils.ArithUtilsStep.

#include <ap_fixed.h>

#include "streamutils_hls.h"   // bits_to_fixed / fixed_to_bits

namespace fixed_utils {

template <int N, int W, int I, ap_q_mode Q, ap_o_mode O, int S>
static inline ap_fixed<W, I + N, Q, O, S> shift(const ap_fixed<W, I, Q, O, S>& x) {
#pragma HLS INLINE
    typedef ap_fixed<W, I + N, Q, O, S> R;
    return streamutils::bits_to_fixed<R>(streamutils::fixed_to_bits(x));
}

template <int N, int W, int I, ap_q_mode Q, ap_o_mode O, int S>
static inline ap_ufixed<W, I + N, Q, O, S> shift(const ap_ufixed<W, I, Q, O, S>& x) {
#pragma HLS INLINE
    typedef ap_ufixed<W, I + N, Q, O, S> R;
    return streamutils::bits_to_fixed<R>(streamutils::fixed_to_bits(x));
}

}  // namespace fixed_utils

#endif  // WAVEFLOW_FIXED_UTILS_HPP
