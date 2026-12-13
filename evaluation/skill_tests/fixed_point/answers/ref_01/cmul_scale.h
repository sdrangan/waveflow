#ifndef CMUL_SCALE_H
#define CMUL_SCALE_H
// The equalizer tap's arithmetic (reference answer): y = x * h / 2^SH, the twin of
// cmul_model.py::cmul_scale, call for call:
//
//   complex_utils::cmult          x * h at full precision, ap_fixed<37,9>: nothing rounded
//   complex_utils::cshift<-SH>    / 2^SH, the binary point moved: ap_fixed<37,7>, no hardware
//   complex_utils::cx_requantize  the ONE quantization: rounded to nearest, saturated, into
//                                 ap_fixed<16,2> (CxOut's bits)
//
// Not std::complex operator*: it rounds the product into the operand type, ap_fixed<18,4>.
#include <ap_fixed.h>
#include "complex__fixed18_4_array_utils.h"
#include "complex__fixed16_2_array_utils.h"
#include "complex_utils.hpp"

#define CMUL_SH 2

typedef complex__fixed18_4_array_utils::value_type cx_in_t;     // std::complex<ap_fixed<18,4>>
typedef complex__fixed16_2_array_utils::value_type cx_out_t;    // std::complex<ap_fixed<16,2>>
// The quantization's own type: CxOut's width and point with the modes the spec asks for.
typedef ap_fixed<16, 2, AP_RND, AP_SAT> cmul_req_t;

static inline cx_out_t cmul_scale(const cx_in_t& x, const cx_in_t& h) {
#pragma HLS INLINE
    return complex_utils::cx_requantize<cx_out_t, cmul_req_t>(
        complex_utils::cshift<-CMUL_SH>(complex_utils::cmult(x, h)));
}

#endif  // CMUL_SCALE_H
