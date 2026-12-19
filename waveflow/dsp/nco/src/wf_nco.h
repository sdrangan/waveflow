#ifndef WAVEFLOW_DSP_NCO_WF_NCO_H
#define WAVEFLOW_DSP_NCO_WF_NCO_H
// wf_nco.h -- the NCO / CORDIC core in HLS C++, framework: the twin of waveflow/dsp/nco/model.py, call
// for call (plans/nco_cordic.md).  Every function here is templated on a configuration struct C that
// waveflow.dsp.nco.hls generates from the Python block (its types, its iteration count, its ROMs), so
// no format or constant is typed by hand.
//
//   phase           ap_uint<WP>, turns * 2^WP, wraps                       (model.phase_acc)
//   angle           C::angle_t = ap_ufixed<WA, 0>, the top WA bits          (model.phase_to_angle)
//   residual        C::resid_t = ap_fixed<WA-2, -2>: the angle mod 1/4 turn (model._residual)
//   quarter turns   a swap and a negation, one bit of growth               (model._quarter_turns)
//   CORDIC          n_iter rotation stages on C::xy_t / C::z_t             (model._cordic_core)
//   sincos          CORDIC of (1/K, 0), or the quarter-wave table, into C::tone_req_t (model.sincos)
//   rotate          the mixer: CORDIC on the sample, or sincos * x         (model.rotate)
//
// Scaling by 2^-i is fixed_utils::shift<-i> (a point move) assigned back into the stage's type, which
// truncates: the golden's quantize(shift(x, -i), xy_t).  Each sum is full precision, then assigned back.
#include <ap_fixed.h>
#include <ap_int.h>
#include <complex>
#include "fixed_utils.hpp"
#include "complex_utils.hpp"

namespace wf_nco {

// ---------------------------------------------------------------------------- angle and quadrant
// The nearest quadrant (0..3) and the residual in [-1/8, 1/8) turn.  angle + 1/8 turn, wrapped to one
// turn; its top two bits are the quadrant; the residual is the angle wrapped modulo a quarter turn.
template <class C>
static inline void residual(const typename C::angle_t& a, ap_uint<2>& q, typename C::resid_t& r) {
#pragma HLS INLINE
    const typename C::angle_t eighth = 0.125;
    const typename C::angle_t sh = a + eighth;                   // mod one turn
    const ap_ufixed<2, 0> qf = sh;                               // truncate: the top two bits
    q = qf.range();
    r = a;                                                       // wrap mod 1/4 turn
}

// Rotate (x, y) by q quarter turns, exact: the negations' type (W+1, I+1) holds every value.
template <class T>
static inline void quarter_turns(const T& x, const T& y, const ap_uint<2>& q,
                                 decltype(-T())& ox, decltype(-T())& oy) {
#pragma HLS INLINE
    typedef decltype(-T()) N;
    const N px = x, py = y, nx = -x, ny = -y;
    ox = (q == 0) ? px : (q == 1) ? ny : (q == 2) ? nx : py;
    oy = (q == 0) ? py : (q == 1) ? px : (q == 2) ? ny : nx;
}

// ---------------------------------------------------------------------------- CORDIC
// Stage I of the rotation: d = sign(z); x -= d y 2^-I; y += d x 2^-I; z -= d atan(2^-I).  Unrolled by
// template recursion, so each stage's shift is a compile-time point move.
template <class C, class XY, int I, int N>
struct cordic_stages {
    static inline void run(XY& x, XY& y, typename C::z_t& z) {
#pragma HLS INLINE
        const bool pos = z >= 0;
        const XY xs = fixed_utils::shift<-I>(x);                // truncates into XY
        const XY ys = fixed_utils::shift<-I>(y);
        const typename C::z_t t = C::atan_tab(I);
        const XY xn = pos ? XY(x - ys) : XY(x + ys);
        const XY yn = pos ? XY(y + xs) : XY(y - xs);
        const typename C::z_t zn = pos ? typename C::z_t(z - t) : typename C::z_t(z + t);
        x = xn;
        y = yn;
        z = zn;
        cordic_stages<C, XY, I + 1, N>::run(x, y, z);
    }
};
template <class C, class XY, int N>
struct cordic_stages<C, XY, N, N> {
    static inline void run(XY&, XY&, typename C::z_t&) {}
};

// ---------------------------------------------------------------------------- sincos
template <class C>
static inline void sincos_cordic(const typename C::angle_t& a, typename C::tone_req_t& c, typename C::tone_req_t& s) {
#pragma HLS INLINE
    ap_uint<2> q;
    typename C::resid_t r;
    residual<C>(a, q, r);
    typedef typename C::sc_xy_t XY;
    XY x = C::x0(), y = 0;
    typename C::z_t z = r;                                       // exact: more fraction bits
    cordic_stages<C, XY, 0, C::N_ITER>::run(x, y, z);
    decltype(-XY()) oc, os;
    quarter_turns(x, y, q, oc, os);
    c = oc;                                                      // the one quantization
    s = os;
}

template <class C>
static inline void sincos_lut(const typename C::angle_t& a, typename C::tone_req_t& c, typename C::tone_req_t& s) {
#pragma HLS INLINE
    const int A = C::LUT_ADDR;
    const ap_ufixed<2, 0> qf = a;                                // the quadrant: truncate
    const ap_uint<2> q = qf.range();
    const ap_ufixed<C::WA - 2, -2> r = a;                        // [0, 1/4) turn
    const ap_ufixed<A, -2> cell = r;                             // the cell: truncate
    const ap_uint<A> k = cell.range();
    const ap_fixed<C::WA - 1, -1> rs = r;                        // exact, signed
    const ap_fixed<A + 1, -1> cs = cell;
    ap_fixed<2, -(A + 1)> half;                                  // 2^-(A+3): half a cell
    half.range() = 1;
    const typename C::d_t d = (rs - cs) - half;                  // exact
    const typename C::rad_t drad = d * C::two_pi();              // rounded
    const typename C::tab_t s0 = C::sin_tab(k), c0 = C::sin_tab(ap_uint<A>(~k));   // the mirrored cell
    const auto sv = s0 + drad * c0;
    const auto cv = c0 - drad * s0;
    decltype(-decltype(sv)()) oc, os;
    quarter_turns(decltype(sv)(cv), sv, q, oc, os);
    c = oc;
    s = os;
}

template <class C>
static inline void sincos(const typename C::angle_t& a, typename C::tone_req_t& c, typename C::tone_req_t& s) {
#pragma HLS INLINE
    if (C::IMPL_LUT) {
        sincos_lut<C>(a, c, s);
    } else {
        sincos_cordic<C>(a, c, s);
    }
}

// ---------------------------------------------------------------------------- the phase
// The angle a phase reads: its top WA bits, truncated.
template <class C>
static inline typename C::angle_t phase_to_angle(const ap_uint<C::WP>& ph) {
#pragma HLS INLINE
    ap_ufixed<C::WP, 0> p;
    p.range() = ph;
    return typename C::angle_t(p);
}

// ---------------------------------------------------------------------------- the mixer
// data * exp(j 2 pi angle), scaled by 2^SHIFT, quantized once into the output.
template <class C>
static inline typename C::out_cx_t rotate(const typename C::data_cx_t& x, const typename C::angle_t& a) {
#pragma HLS INLINE
    typedef typename C::req_t REQ;
    if (C::DATAPATH_MULT) {
        typename C::tone_req_t c, s;
        sincos<C>(a, c, s);
        const typename C::tone_t tc = c, ts = s;
        const typename C::tone_cx_t t(tc, ts);
        return complex_utils::cx_requantize<typename C::out_cx_t, REQ>(
            complex_utils::cshift<C::SHIFT>(complex_utils::cmult3(x, t)));
    } else {
        ap_uint<2> q;
        typename C::resid_t r;
        residual<C>(a, q, r);
        typedef typename C::data_t D;
        decltype(-D()) qx, qy;
        quarter_turns(x.real(), x.imag(), q, qx, qy);
        typedef typename C::rot_t XY;
        XY rx = qx, ry = qy;                                     // exact widen
        typename C::z_t z = r;
        cordic_stages<C, XY, 0, C::N_ITER>::run(rx, ry, z);
        if (C::GAIN_COMP) {
            typedef decltype(rx * C::kinv()) G;
            const G gx = rx * C::kinv();
            const G gy = ry * C::kinv();
            const std::complex<G> g(gx, gy);
            return complex_utils::cx_requantize<typename C::out_cx_t, REQ>(complex_utils::cshift<C::SHIFT>(g));
        }
        const std::complex<XY> g(rx, ry);
        return complex_utils::cx_requantize<typename C::out_cx_t, REQ>(complex_utils::cshift<C::SHIFT>(g));
    }
}

}  // namespace wf_nco

#endif  // WAVEFLOW_DSP_NCO_WF_NCO_H
