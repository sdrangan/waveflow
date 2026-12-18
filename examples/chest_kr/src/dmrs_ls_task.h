#ifndef EXAMPLES_CHEST_KR_DMRS_LS_TASK_H
#define EXAMPLES_CHEST_KR_DMRS_LS_TASK_H
// NOTE (2026-12): not the leanest arithmetic, so do not copy it as is.  The pilot is only +-1 +- j, yet it goes
// through cmult as an ap_fixed<2,2>, which costs 12 DSPs that adders would do.
// The fixed-point skill's rule 6 says how; the numbers on docs/examples/chest_kr are for this version.
// dmrs_ls_task.h -- the estimator's front (HAND-WRITTEN), the HLS twin of
// examples/chest_kr/chest.py::DmrsLs.  ONE FIRING = ONE SLOT:
//
//   1. SlotCmd(tx_id, user) off s_in;
//   2. the slot's pilot signs off s_sign, CHEST_N_SIGN_W words of 14, kept as the words they came in
//      (a sign is unpacked when its pilot comes, by the generated lane routine);
//   3. Tag(tx_id, user) to fir;
//   4. the slot's 14 symbols, CHEST_N_SC words each (a subcarrier, the 4 antennas), ONE LOOP a word an
//      iteration -- cut through at the link's rate, as the FFTs deliver them.  On the DMRS symbol each
//      pilot's word (every other subcarrier, from 0) is unpacked and multiplied by the conjugate of its
//      sign, golden.ls_fixed call for call:
//
//        complex_utils::conj, cmult   Hp = Y conj(Xq), full precision (<16,3> x <3,3> -> <20,7>):
//                                     nothing rounded -- Xq is +-1 +-j, so this is adds and subtracts
//
//      and sent to fir, a pilot a word; the other subcarriers of that symbol go nowhere.  Every other
//      symbol's words go to m_d as they came, a burst a symbol (TLAST on its last subcarrier).
//
// ONE FLAT LOOP over the slot's words, not a loop of symbols: the symbols arrive a symbol time apart, so a
// per-symbol drain would cost nothing here, but one loop keeps the body the shape of the model (a word a
// cycle from the first) and the counters (symbol, subcarrier, the pilot's sign) in one place.
// No state across slots: nothing is static.
#include "hls_stream.h"
#include <ap_int.h>
#include <ap_fixed.h>
#include "streamutils_hls.h"
#include "chest_config.h"
#include "complex_utils.hpp"
#include "slot_cmd.h"
#include "tag.h"

template <typename TI, typename TT, typename TD>
static void dmrs_ls_task(hls::stream<TI>& s_in, hls::stream<ap_uint<CHEST_W_SIGN> >& s_sign,
                         hls::stream<TT>& m_tag, hls::stream<ap_uint<CHEST_W_HP> >& m_p,
                         hls::stream<TD>& m_d) {
    typedef chest_cx_re::value_type y_c;        // the FFTs' output, complex ap_fixed<16,3>
    typedef chest_cx_sign::value_type xq_c;     // a pilot's sign, complex ap_fixed<2,2>
    typedef chest_cx_hp::value_type hp_c;       // LS on a pilot, complex ap_fixed<20,7>
    // The packing factors: a word a subcarrier, its lanes the antennas; 14 signs a word.
    const int PF_RE = chest_cx_re::lane_capacity<CHEST_W_RE>();
    const int PF_HP = chest_cx_hp::lane_capacity<CHEST_W_HP>();
    const int PF_SIGN = chest_cx_sign::lane_capacity<CHEST_W_SIGN>();
    static_assert(PF_RE == CHEST_N_RX && PF_HP == CHEST_N_RX, "a word a subcarrier, an antenna a lane");
    static_assert(PF_SIGN * CHEST_N_SIGN_W == CHEST_N_P, "the signs fill their words");
    // The product's own format is the LS word's (golden.HP_FMT): storing it rounds nothing.
    typedef typename decltype(complex_utils::cmult(y_c(), complex_utils::conj(xq_c())))::value_type ls_t;
    typedef typename hp_c::value_type hp_t;
    static_assert(ls_t::width == hp_t::width && ls_t::iwidth == hp_t::iwidth, "Y conj(Xq) is HP_FMT");

    // 1. the command
    SlotCmd cmd;
    streamutils::read_msg<CHEST_W_RE>(cmd, s_in);

    // 2. the slot's signs, as words
    ap_uint<CHEST_W_SIGN> signs[CHEST_N_SIGN_W];
SIGNS:
    for (int i = 0; i < CHEST_N_SIGN_W; ++i) {
#pragma HLS PIPELINE II=1
        signs[i] = s_sign.read();
    }

    // 3. the tag, before the slot's pilots
    Tag t;
    t.tx_id = cmd.tx_id;
    t.user = cmd.user;
    streamutils::write_msg<CHEST_W_TAG>(t, m_tag);

    // 4. the symbols: a loop per symbol, a word an iteration.  Not one loop over the slot's 14 x N_SC words:
    // a symbol is a burst with a gap after it, and a pipeline whose head blocks on the next word holds the
    // burst's last words in flight until the next symbol pushes them out (measured at RTL: the DMRS
    // symbol's last pilot a symbol time late; loop_optimization.md, *A free-running element stage*).  The
    // loop ends with its symbol, so its pipeline drains.
    ap_uint<8> sw = 0;              // the next pilot's sign: its word
    ap_uint<4> sl = 0;              // and its lane
SYMBOLS:
    for (int sym = 0; sym < CHEST_N_SYM; ++sym) {
        const bool dmrs = (sym == CHEST_DMRS_SYM);
WORDS:
        for (ap_uint<12> k = 0; k < CHEST_N_SC; ++k) {
#pragma HLS PIPELINE II=1
#pragma HLS LOOP_FLATTEN off
            bool tl;
            const ap_uint<CHEST_W_RE> w = streamutils::read_boundary_word<TI, CHEST_W_RE>(s_in, tl);
            if (dmrs) {
                if (k[0] == 0) {                                 // a pilot
                    y_c y[PF_RE];
                    xq_c xs[PF_SIGN];
                    hp_c hp[PF_HP];
#pragma HLS ARRAY_PARTITION variable=y complete dim=1
#pragma HLS ARRAY_PARTITION variable=xs complete dim=1
#pragma HLS ARRAY_PARTITION variable=hp complete dim=1
                    chest_cx_re::read_array_lane<CHEST_W_RE>(&w, y);
                    const ap_uint<CHEST_W_SIGN> sword = signs[sw];
                    chest_cx_sign::read_array_lane<CHEST_W_SIGN>(&sword, xs);
                    const auto xc = complex_utils::conj(xs[sl]);
                    for (int r = 0; r < PF_RE; ++r) {
#pragma HLS UNROLL
                        hp[r] = complex_utils::cmult(y[r], xc);
                    }
                    chest_cx_hp::write_stream_lane<CHEST_W_HP>(hp, m_p);
                    if (sl == PF_SIGN - 1) {
                        sl = 0;
                        sw = sw + 1;
                    } else {
                        sl = sl + 1;
                    }
                }
            } else {
                streamutils::write_boundary_word<TD, CHEST_W_RE>(m_d, w, k == CHEST_N_SC - 1);
            }
        }
    }
}

#endif  // EXAMPLES_CHEST_KR_DMRS_LS_TASK_H
