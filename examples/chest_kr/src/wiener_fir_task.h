#ifndef EXAMPLES_CHEST_KR_WIENER_FIR_TASK_H
#define EXAMPLES_CHEST_KR_WIENER_FIR_TASK_H
// wiener_fir_task.h -- the estimator's FIR (HAND-WRITTEN), the HLS twin of
// examples/chest_kr/chest.py::WienerFir.  ONE FIRING = ONE SLOT:
//
//   1. the slot's Tag (from rx) and its table's TableHdr(user);
//   2. the table, CHEST_N_TAB_W words of 5 taps (the 130 rows of 65), a word an iteration, into TAB_BANKS
//      memories (below);
//   3. the slot's pilots, CHEST_N_P words of LS (the 4 antennas), a word an iteration, into P_BANKS memories;
//   4. Resp(tx_id, user).  A table for another user: Status BAD_TABLE, and stop until a reset;
//   5. H_hat, ONE LOOP over the subcarriers' MACs, CHEST_N_SC x CPR iterations: subcarrier k's cycle c
//      takes TPC = P / 4 taps of its row and the TPC pilots under them, for each of the 4 antennas -- P
//      complex multiply-accumulates a cycle -- and on the row's last cycle the 4 sums are quantized and
//      written, a word a subcarrier, every CPR = ceil(65 / TPC) cycles (chest.WienerFir.ii);
//   6. Status OK.
//
// THE ARITHMETIC is golden.fir_fixed call for call:
//
//   complex_utils::cmult3         w Hp, full precision (<18,1> x <18,5> -> <37,7>, CHEST_PROD_*): cmult's
//                                 bits in three multiplies, an 18 x 19 product each, one DSP48E2 apiece
//                                 (3 P DSPs, none in rx).  The weight FIRST: cmult3's k1 = br (ar + ai)
//                                 sums its first operand, and the weight is the same for the 4 antennas,
//                                 so that sum is made once, outside the DSPs.  Hp first made it a
//                                 pre-add per antenna in a DSP of its own, which HLS chained with the
//                                 multiply in one cycle: 3.39 ns against the 2.92 ns budget at 4 ns
//                                 (Vitis HLS 2025.1); the weight first, 2.91 ns.
//   complex_utils::cadd, cwiden   the sum over the 65 taps, exact (CHEST_ACC_*: fixed_sum's growth)
//   complex_utils::cx_requantize  the ONE quantization, to the estimate's <16,3>: round half up, saturate
//
// The sum is exact, so its order -- TPC taps a cycle, the cycles in turn -- changes nothing.
//
// THE WINDOW AND THE ROW of subcarrier k in closed form (golden.window, golden.row_of; checked against them
// by chest_build.check_layout): its first pilot first = clip(k/2 - T/2, 0, N_P - T), its row k - 2 first.
//
// THE MEMORIES: a table word brings 5 consecutive taps and a MAC cycle needs TPC consecutive taps of a row,
// from anywhere in the table; a cycle needs TPC consecutive pilots from anywhere in the slot.  So each is
// stored ACROSS BANKS -- element e in bank e % NB at address e / NB -- and NB consecutive elements, starting
// anywhere, sit in NB different banks: each bank is read (or written) once an iteration, at its own
// address, and the elements are rotated into place.  The table's banks are 8 (>= 5 a word, >= TPC); the
// pilots', TPC.  A row's last cycle may run past its 65 taps (65 is odd): those taps' weights are zero, so
// what they read -- the next row's taps, the pilots past the window -- adds nothing.
#include "hls_stream.h"
#include <ap_int.h>
#include <ap_fixed.h>
#include "streamutils_hls.h"
#include "chest_config.h"
#include "complex_utils.hpp"
#include "tag.h"
#include "table_hdr.h"
#include "resp.h"
#include "status.h"

namespace chest_fir {
// The smallest power of two >= n, for n up to 16 (no recursion: Vitis HLS refuses a recursive call, even
// one evaluated at compile time).
constexpr int pow2_at_least(int n) { return n <= 1 ? 1 : n <= 2 ? 2 : n <= 4 ? 4 : n <= 8 ? 8 : 16; }
}  // namespace chest_fir

template <int P, typename TT, typename TB, typename TO, typename TS>
static void wiener_fir_task(hls::stream<TT>& s_tag, hls::stream<TB>& s_table,
                            hls::stream<ap_uint<CHEST_W_HP> >& s_p, hls::stream<TO>& m_out,
                            hls::stream<TS>& m_status) {
    typedef chest_cx_tap::value_type w_c;       // a weight, complex ap_fixed<18,1>
    typedef chest_cx_hp::value_type hp_c;       // LS on a pilot, complex ap_fixed<18,5>
    typedef chest_cx_h::value_type h_c;         // the estimate, complex ap_fixed<16,3>
    typedef typename h_c::value_type h_t;
    // The one quantization: the estimate's format, rounded half up and saturated (golden.H_FMT).
    typedef ap_fixed<h_t::width, h_t::iwidth, AP_RND, AP_SAT> req_t;
    // The sum, exact: fixed_sum's growth over the product's format.
    typedef std::complex<ap_fixed<CHEST_ACC_W, CHEST_ACC_I> > acc_c;
    typedef typename decltype(complex_utils::cmult3(w_c(), hp_c()))::value_type prod_t;
    static_assert(prod_t::width == CHEST_PROD_W && prod_t::iwidth == CHEST_PROD_I, "w Hp is the golden's product");

    const int PF_TAP = chest_cx_tap::lane_capacity<CHEST_W_TAP>();     // 5 taps a table word
    const int PF_HP = chest_cx_hp::lane_capacity<CHEST_W_HP>();        // 4 antennas a pilot word
    const int PF_H = chest_cx_h::lane_capacity<CHEST_W_H>();           // 4 antennas an estimate word
    static_assert(PF_HP == CHEST_N_RX && PF_H == CHEST_N_RX, "an antenna a lane");
    static_assert(PF_TAP * CHEST_N_TAB_W == CHEST_N_ROWS * CHEST_T, "the table fills its words");
    // P complex MACs a cycle: TPC taps, each for the 4 antennas; a subcarrier every CPR cycles.
    static_assert(P % CHEST_N_RX == 0, "P is a multiple of the antennas");
    const int TPC = P / CHEST_N_RX;
    static_assert((TPC & (TPC - 1)) == 0, "P / 4 is a power of two");
    const int CPR = (CHEST_T + TPC - 1) / TPC;
    // The banks, and each bank's depth: the last element any read reaches, over the bank count.
    static_assert(PF_TAP <= 16 && TPC <= 16, "the banks: up to 16");
    const int NB_T = chest_fir::pow2_at_least(PF_TAP > TPC ? PF_TAP : TPC);
    const int NB_P = TPC;
    const int TAB_DEPTH = ((CHEST_N_ROWS - 1) * CHEST_T + TPC * (CPR - 1) + NB_T - 1) / NB_T + 1;
    const int P_DEPTH = ((CHEST_N_P - CHEST_T) + TPC * (CPR - 1) + NB_P - 1) / NB_P + 1;

    // Set by a table for another user, cleared only by a reset.
    static bool halted = false;
#pragma HLS reset variable=halted
    if (halted) return;

    w_c tab[NB_T][TAB_DEPTH];
#pragma HLS ARRAY_PARTITION variable=tab complete dim=1
    ap_uint<CHEST_W_HP> pil[NB_P][P_DEPTH];
#pragma HLS ARRAY_PARTITION variable=pil complete dim=1

    // 1. the slot's tag and its table's header
    Tag tag;
    streamutils::read_msg<CHEST_W_TAG>(tag, s_tag);
    TableHdr th;
    streamutils::read_msg<CHEST_W_TAP>(th, s_table);

    // 2. the table: a word of PF_TAP taps an iteration, each tap to its bank
    ap_uint<14> tb0 = 0;                        // the word's first tap
TABLE:
    for (int i = 0; i < CHEST_N_TAB_W; ++i) {
#pragma HLS PIPELINE II=1
        w_c w[PF_TAP];
#pragma HLS ARRAY_PARTITION variable=w complete dim=1
        streamutils::tlast_status tl;
        chest_cx_tap::read_boundary_lane<CHEST_W_TAP>(s_table, w, PF_TAP, tl);
        for (int b = 0; b < NB_T; ++b) {
#pragma HLS UNROLL
            const int off = (b - (int)tb0) & (NB_T - 1);        // bank b's element in this word
            if (off < PF_TAP) tab[b][((int)tb0 + off) / NB_T] = w[off];
        }
        tb0 = tb0 + PF_TAP;
    }

    // 3. the pilots: a word an iteration, pilot n to bank n % NB_P
PILOTS:
    for (int n = 0; n < CHEST_N_P; ++n) {
#pragma HLS PIPELINE II=1
        const ap_uint<CHEST_W_HP> v = s_p.read();
        for (int b = 0; b < NB_P; ++b) {
#pragma HLS UNROLL
            if ((n & (NB_P - 1)) == b) pil[b][n / NB_P] = v;
        }
    }

    // 4. the answer's header; the table checked
    Resp r;
    r.tx_id = tag.tx_id;
    r.user = tag.user;
    streamutils::write_msg<CHEST_W_H>(r, m_out);
    Status st;
    st.tx_id = tag.tx_id;
    if (th.user != tag.user) {
        st.status = StatusCode::BAD_TABLE;
        streamutils::write_msg<CHEST_W_ST>(st, m_status);
        halted = true;
        return;
    }

    // 5. H_hat: CPR cycles a subcarrier, P complex MACs each
    acc_c acc[CHEST_N_RX];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    ap_uint<12> k = 0;                          // the subcarrier
    ap_uint<7> c = 0;                           // its cycle
FIR:
    for (ap_uint<20> i = 0; i < CHEST_N_SC * CPR; ++i) {
#pragma HLS PIPELINE II=1
        const int half = (int)(k >> 1) - CHEST_T / 2;
        const int first = half < 0 ? 0 : (half > CHEST_N_P - CHEST_T ? CHEST_N_P - CHEST_T : half);
        const int row = (int)k - 2 * first;
        const int tb = row * CHEST_T + TPC * (int)c;            // the cycle's first tap
        const int pb = first + TPC * (int)c;                    // and the pilot under it
        // each bank read once, at the address of its element among the cycle's TPC
        w_c tv[NB_T];
        ap_uint<CHEST_W_HP> pv[NB_P];
#pragma HLS ARRAY_PARTITION variable=tv complete dim=1
#pragma HLS ARRAY_PARTITION variable=pv complete dim=1
        for (int b = 0; b < NB_T; ++b) {
#pragma HLS UNROLL
            tv[b] = tab[b][(tb + ((b - tb) & (NB_T - 1))) / NB_T];
        }
        for (int b = 0; b < NB_P; ++b) {
#pragma HLS UNROLL
            pv[b] = pil[b][(pb + ((b - pb) & (NB_P - 1))) / NB_P];
        }
        acc_c part[CHEST_N_RX];
#pragma HLS ARRAY_PARTITION variable=part complete dim=1
        for (int a = 0; a < CHEST_N_RX; ++a) {
#pragma HLS UNROLL
            part[a] = (c == 0) ? acc_c(0, 0) : acc[a];
        }
        for (int j = 0; j < TPC; ++j) {
#pragma HLS UNROLL
            // the tap and its pilot, rotated into place; past the row's T taps both are zero -- not only
            // the tap: the last windows' spare pilot is a word never written (X at RTL, and X * 0 is X)
            const bool live = TPC * (int)c + j < CHEST_T;
            const w_c w = live ? tv[(tb + j) & (NB_T - 1)] : w_c(0, 0);
            const ap_uint<CHEST_W_HP> pw = live ? pv[(pb + j) & (NB_P - 1)] : ap_uint<CHEST_W_HP>(0);
            hp_c hp[PF_HP];
#pragma HLS ARRAY_PARTITION variable=hp complete dim=1
            chest_cx_hp::read_array_lane<CHEST_W_HP>(&pw, hp);
            for (int a = 0; a < CHEST_N_RX; ++a) {
#pragma HLS UNROLL
                part[a] = complex_utils::cwiden<acc_c>(
                    complex_utils::cadd(part[a], complex_utils::cmult3(w, hp[a])));
            }
        }
        for (int a = 0; a < CHEST_N_RX; ++a) {
#pragma HLS UNROLL
            acc[a] = part[a];
        }
        if (c == CPR - 1) {
            h_c h[PF_H];
#pragma HLS ARRAY_PARTITION variable=h complete dim=1
            for (int a = 0; a < CHEST_N_RX; ++a) {
#pragma HLS UNROLL
                h[a] = complex_utils::cx_requantize<h_c, req_t>(part[a]);
            }
            chest_cx_h::write_boundary_lane<CHEST_W_H>(h, m_out, k == CHEST_N_SC - 1);
            c = 0;
            k = k + 1;
        } else {
            c = c + 1;
        }
    }

    // 6. the status
    st.status = StatusCode::OK;
    streamutils::write_msg<CHEST_W_ST>(st, m_status);
}

#endif  // EXAMPLES_CHEST_KR_WIENER_FIR_TASK_H
