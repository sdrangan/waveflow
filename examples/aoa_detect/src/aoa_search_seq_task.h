#ifndef AOA_SEARCH_SEQ_TASK_H
#define AOA_SEARCH_SEQ_TASK_H
// aoa_search_seq_task.h -- the systolic unit's sequencer (examples/aoa_detect/search_unit.py, SearchSeq;
// plans/aoa_devices_rtl.md, Part D): one ArrivalJob a firing, its search on the unit's SystolicEngine,
// one ArrivalResult -- AoaGolden.search and the largest p / scale:
//
//     conj(Q) = A^H A                 GRAM, A the block as the ring holds it (B x NRX); the engine rounds
//                                     at q_shift (c_gram), saturated here to QB bits
//     conj(W) = conj(Q) conj(U)       MUL, conj(U) from the table (AOA_UR / AOA_UI, aoa_steer.h)
//     p_l     = sum_i Ur W_r - Ui W_i requant(p, PS, PB), then the l of the largest p_l / norm2_l
//
// The block's words go to the engine as GRAM's operand as they arrive (a word a cycle); then the slot's
// header (a 1-word MRCmd after the block's last word): a header naming another block means the capture
// began writing the slot again during the read -- LATE, and no scan.  Every reply is a request's on
// another stream, so its first word is waited for with an empty() poll (waveflow-kernel-hls, rule 7).
// The engine's C words carry 24-bit registers in 32-bit lanes (SystolicEngine.c_lane_bits): a value's
// stored integer is its lane's top 24 bits, read through the generated c_mem element.
//
// The ring is one bank of NRX * 32 bits (a sample a word: aoa_search_seq_task, C = 8) or NBK banks of RBW
// bits (aoa_search_seq_nb_task, C = 12: 2 x 512, 4 x 256), channel j in bank j % NBK at
// BASE + (j % NBK) * STRIDE (RingLayout).  The engine's word WBW is the ring's (16 x 16 on 512 bits, 8 x 8
// on 256), narrower (8 x 8 on 512: a ring word's values into RBW / WBW engine words, a word a cycle out)
// or wider (16 x 16 on 256: WBW / RBW ring words, a word a cycle in, into an engine word).
#include <ap_int.h>
#include <hls_stream.h>
#include <type_traits>

#include "arrival_job.h"
#include "arrival_result.h"
#include "m_r_cmd.h"
#include "slot_header.h"
#include "streamutils_hls.h"
#include "wf_engine_cmd.h"
#include "wf_engine_resp.h"
#include "wf_engine_status.h"
#include "wf_linalg_traits.h"
#include "aoa_steer.h"
#include "aoa_norm2.h"
#include "complex__fixed16_16_array_utils.h"  // the ring's samples as the engine's A (16-bit integers)

namespace aoa_search {

//: The stored integer of a 24-bit register carried in a 32-bit lane (the lane's top 24 bits).
template <typename V>
ap_int<24> stored24(const V& v) {
#pragma HLS INLINE
    ap_int<32> raw;
    raw.range() = v.range();
    return ap_int<24>(raw >> 8);
}

//: requant(v, S, BITS) of the golden on integers: (v + 2^(S-1)) >> S, then saturate to BITS signed.
template <int BITS, int S, int W>
ap_int<BITS> requant(ap_int<W> v) {
#pragma HLS INLINE
    ap_int<W + 1> r = v;
    if (S > 0) r = (r + (ap_int<W + 1>(1) << (S > 0 ? S - 1 : 0))) >> S;
    const ap_int<W + 1> hi = (ap_int<W + 1>(1) << (BITS - 1)) - 1;
    const ap_int<W + 1> lo = -(ap_int<W + 1>(1) << (BITS - 1));
    if (r > hi) return ap_int<BITS>(hi);
    if (r < lo) return ap_int<BITS>(lo);
    return ap_int<BITS>(r);
}

template <int BITS, int W>
ap_int<BITS> saturate(ap_int<W> v) {
#pragma HLS INLINE
    const ap_int<W> hi = (ap_int<W>(1) << (BITS - 1)) - 1, lo = -(ap_int<W>(1) << (BITS - 1));
    return ap_int<BITS>(v > hi ? hi : (v < lo ? lo : v));
}

}  // namespace aoa_search

// NRX antennas, B samples a block, L directions, C channels; the ring in NBK banks of RBW bits, bank b's
// base bus word BASE + b * STRIDE, the header memory's HDR; QB the Gram matrix's width, PS / PB p's shift
// and width; IOID the engine's message traits (a_mem, b_mem: 16-bit lanes; c_mem: 32-bit lanes); WBW the
// engine's word.  POOL: the buffer pool's (plans/aoa_buffer_pool.md) -- the job's slot is a buffer, its
// block at (slot / NBK) * NW in its bank, and no header is read (a held buffer is never overwritten, so
// the result is never LATE).  The firing, inlined into its task.
template <int NRX, int B, int L, int C, int NBK, int RBW, unsigned long long BASE, unsigned long long STRIDE,
          unsigned long long HDR, int QB, int PS, int PB, int IOID, int WBW, int POOL, typename TJob,
          typename TRes, typename TEng, typename TEngIn, typename TEst>
void aoa_search_seq_body(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                         hls::stream<ap_uint<RBW> >& m_rcmd, hls::stream<ap_uint<RBW> >& s_data,
                         hls::stream<TEng>& m_eng, hls::stream<TEngIn>& s_eng,
                         hls::stream<TEst>& s_est) {
#pragma HLS INLINE
    typedef wf_systolic_io_traits<IOID> IO;
    typedef typename IO::a_mem::value_type ae_t;   // 16-bit lanes: A and B of the scan
    typedef typename ae_t::value_type ap_t;        // a part of one (16 integer bits)
    typedef typename IO::c_mem::value_type ce_t;   // 32-bit lanes: Q and W from the engine
#pragma HLS ARRAY_PARTITION variable = AOA_UR cyclic factor = 16 dim = 1
#pragma HLS ARRAY_PARTITION variable = AOA_UI cyclic factor = 16 dim = 1
    const int AW = IO::a_mem::template lane_capacity<WBW>();   // 16 a word at 512 bits, 8 at 256
    const int CW = IO::c_mem::template lane_capacity<WBW>();   // 8 a word at 512 bits, 4 at 256
    const int RV = RBW / 32;                                   // a ring word's values
    const int NW = B * NRX / RV;                               // the block, in ring words
    const int NWE = B * NRX / AW;                              // the block, in engine words
    const int SLOT_W = (C / NBK) * NW;                         // a slot in a bank
    static_assert(C % NBK == 0 && (NBK & (NBK - 1)) == 0, "the channels spread evenly over the banks");
    static_assert(RBW % WBW == 0 || WBW % RBW == 0, "one word divides the other");
    const int QW = NRX * NRX / CW, AQ = NRX * NRX / AW;        // Q in words out, and back in
    const int BWD = NRX * L / AW;                              // conj(U), in words
    const int WWD = NRX * L / CW;                              // W, in words
    typedef ap_int<48> p_t;                                    // a sum of NRX of 24 x 16-bit products, twice

    ArrivalJob job;
    streamutils::read_msg<128>(job, s_job);
    const int ch = (int)job.channel;
    MRCmd rd;
    if (POOL) {     // the buffer's block: buffer slot / NBK of the channel's bank
        rd.addr = BASE + (unsigned long long)(ch % NBK) * STRIDE + (unsigned long long)((int)job.slot / NBK) * NW;
    } else {
        rd.addr = BASE + (unsigned long long)(ch % NBK) * STRIDE + (unsigned long long)(int)job.slot * SLOT_W +
                  (unsigned long long)(ch / NBK) * NW;
    }
    rd.len = NW;
    rd.write_stream<RBW>(m_rcmd);
    EngineCmd g;
    g.tx_id = job.tx_id;
    g.op = 3;  // GRAM (waveflow.linalg.matmul.MatmulOp)
    g.keep_a = 0;
    g.m = NRX;
    g.kp = B;
    g.n = NRX;
    g.npanels = 1;
    g.nb = 1;
    streamutils::write_msg<WBW>(g, m_eng);
WAIT_BLOCK: while (s_data.empty()) {
    }
    if (RBW == WBW) {
    FWD:
        for (int i = 0; i < NW; ++i) {  // GRAM's operand, a word a cycle as it arrives
#pragma HLS PIPELINE II = 1
            const ap_uint<WBW> d = s_data.read();
            streamutils::write_boundary_word<TEng, WBW>(m_eng, d, i == NW - 1);
        }
    } else if (RBW < WBW) {
        typedef typename complex__fixed16_16_array_utils::value_type xe_t;
        static_assert(std::is_same<xe_t, ae_t>::value, "the ring's samples are the engine's A elements");
        const int NJ = RBW < WBW ? WBW / RBW : 1;              // ring words an engine word
        ae_t y[AW];
#pragma HLS ARRAY_PARTITION variable = y complete dim = 1
    JOIN:
        for (int i = 0; i < NW; ++i) {  // NJ ring words, a word a cycle, into an engine word
#pragma HLS PIPELINE II = 1
            const int h = i % NJ;
            xe_t x[RV];
#pragma HLS ARRAY_PARTITION variable = x complete dim = 1
            complex__fixed16_16_array_utils::read_stream_lane<RBW>(s_data, x);
            for (int k = 0; k < RV; ++k) {
#pragma HLS UNROLL
                y[h * RV + k] = x[k];
            }
            if (h == NJ - 1) IO::a_mem::template write_framed_stream_lane<WBW>(y, m_eng, i == NW - 1, AW);
        }
    } else {
        typedef typename complex__fixed16_16_array_utils::value_type xe_t;
        static_assert(std::is_same<xe_t, ae_t>::value, "the ring's samples are the engine's A elements");
        xe_t x[RV];
#pragma HLS ARRAY_PARTITION variable = x complete dim = 1
    REWORD:
        for (int i = 0; i < NWE; ++i) {  // a ring word into RBW / WBW engine words, a word a cycle
#pragma HLS PIPELINE II = 1
            const int h = i % (RBW / WBW);
            if (h == 0) complex__fixed16_16_array_utils::read_stream_lane<RBW>(s_data, x);
            ae_t y[AW];
#pragma HLS ARRAY_PARTITION variable = y complete dim = 1
            for (int k = 0; k < AW; ++k) {
#pragma HLS UNROLL
                y[k] = x[h * AW + k];
            }
            IO::a_mem::template write_framed_stream_lane<WBW>(y, m_eng, i == NWE - 1, AW);
        }
    }
    bool ok = true;     // the pool's: no header to read
    if (!POOL) {
        MRCmd hr;
        hr.addr = HDR + job.slot;
        hr.len = 1;
        hr.write_stream<RBW>(m_rcmd);
    WAIT_HEADER: while (s_data.empty()) {
        }
        SlotHeader h;
        h.read_stream<RBW>(s_data);
        ok = h.block == job.block;
    }
    if (ok) {  // the scan's command now; its operands once Q is back
        EngineCmd s;
        s.tx_id = job.tx_id;
        s.op = 1;  // MUL
        s.keep_a = 0;
        s.m = NRX;
        s.kp = NRX;
        s.n = L;
        s.npanels = 1;
        s.nb = 1;
        streamutils::write_msg<WBW>(s, m_eng);
    }
WAIT_Q: while (s_eng.empty()) {
    }
    EngineResp qresp;
    streamutils::read_msg<WBW>(qresp, s_eng);
    streamutils::tlast_status tl;
    // Q: two words of 8 in, one word of 16 out (a row of conj(Q) a word at 16 bits)
    ae_t arow[AW];
#pragma HLS ARRAY_PARTITION variable = arow complete dim = 1
QIN: for (int i = 0; i < QW; ++i) {
#pragma HLS PIPELINE II = 1
        ce_t q[CW];
#pragma HLS ARRAY_PARTITION variable = q complete dim = 1
        IO::c_mem::template read_framed_stream_lane<WBW>(s_eng, q, CW, tl);
        const int half = i % (AW / CW);
        for (int k = 0; k < CW; ++k) {
#pragma HLS UNROLL
            const ap_int<QB> qr = aoa_search::saturate<QB>(aoa_search::stored24(q[k].real()));
            const ap_int<QB> qi = aoa_search::saturate<QB>(aoa_search::stored24(q[k].imag()));
            arow[half * CW + k] = ae_t(ap_t(qr), ap_t(qi));
        }
        if (ok && half == AW / CW - 1) {
            IO::a_mem::template write_framed_stream_lane<WBW>(arow, m_eng, i == QW - 1, AW);
        }
    }
WAIT_QST: while (s_est.empty()) {
    }
    EngineStatus qst;
    streamutils::read_msg<64>(qst, s_est);
    ArrivalResult r;
    r.kind = Kind::ARRIVAL;
    r.tx_id = job.tx_id;
    if (!ok) {
        r.status = ReadStatus::LATE;
        r.ell = 0;
        r.p = 0;
        streamutils::write_msg<128>(r, m_res);
        return;
    }
    // conj(U), NRX x L row-major, a row's 16 directions a word: (Ur, -Ui) of each direction
UBAR: for (int i = 0; i < BWD; ++i) {
#pragma HLS PIPELINE II = 1
        const int row = i / (L / AW), col = (i % (L / AW)) * AW;
        ae_t u[AW];
#pragma HLS ARRAY_PARTITION variable = u complete dim = 1
        for (int k = 0; k < AW; ++k) {
#pragma HLS UNROLL
            u[k] = ae_t(ap_t(AOA_UR[col + k][row]), ap_t(-AOA_UI[col + k][row]));
        }
        IO::b_mem::template write_framed_stream_lane<WBW>(u, m_eng, i == BWD - 1, AW);
    }
WAIT_W: while (s_eng.empty()) {
    }
    EngineResp wresp;
    streamutils::read_msg<WBW>(wresp, s_eng);
    // p: W row-major (NRX x L), CW directions a word; each direction's sum over the NRX rows
    p_t p[L];
#pragma HLS ARRAY_PARTITION variable = p cyclic factor = CW dim = 1
WIN: for (int i = 0; i < WWD; ++i) {
#pragma HLS PIPELINE II = 1
#pragma HLS DEPENDENCE variable = p inter false
        const int row = i / (L / CW), col = (i % (L / CW)) * CW;
        ce_t w[CW];
#pragma HLS ARRAY_PARTITION variable = w complete dim = 1
        IO::c_mem::template read_framed_stream_lane<WBW>(s_eng, w, CW, tl);
        for (int k = 0; k < CW; ++k) {
#pragma HLS UNROLL
            const ap_int<24> wr = aoa_search::stored24(w[k].real());
            const ap_int<24> wi = aoa_search::stored24(w[k].imag());
            const p_t t = p_t(AOA_UR[col + k][row]) * wr - p_t(AOA_UI[col + k][row]) * wi;
            p[col + k] = (row == 0 ? p_t(0) : p[col + k]) + t;
        }
    }
WAIT_WST: while (s_est.empty()) {
    }
    EngineStatus wst;
    streamutils::read_msg<64>(wst, s_est);
    // The largest p_l / norm2_l -- p_a norm2_b > p_b norm2_a, exact -- and the first of equals, as
    // np.argmax.  Eight running bests, direction l into best l % 8, so a best is updated every eighth
    // cycle: the products and the compare are not a one-cycle recurrence (one best was, at 6.7 ns).
    const int NB = 8;
    ap_int<PB> bp[NB];
    ap_uint<40> bn[NB];
    ap_uint<16> bi[NB];
#pragma HLS ARRAY_PARTITION variable = bp complete dim = 1
#pragma HLS ARRAY_PARTITION variable = bn complete dim = 1
#pragma HLS ARRAY_PARTITION variable = bi complete dim = 1
ARGMAX: for (int l = 0; l < L; ++l) {
#pragma HLS PIPELINE II = 1
#pragma HLS DEPENDENCE variable = bp inter distance = 8 true
#pragma HLS DEPENDENCE variable = bn inter distance = 8 true
#pragma HLS DEPENDENCE variable = bi inter distance = 8 true
        const int k = l % NB;
        const ap_int<PB> pl = aoa_search::requant<PB, PS>(p[l]);
        const ap_uint<40> nl = AOA_NORM2[l];
        if (l < NB || ap_int<PB + 41>(pl) * ap_int<41>(bn[k]) > ap_int<PB + 41>(bp[k]) * ap_int<41>(nl)) {
            bp[k] = pl;
            bn[k] = nl;
            bi[k] = l;
        }
    }
    ap_int<PB> best_p = bp[0];
    ap_uint<40> best_n = bn[0];
    ap_uint<16> best = bi[0];
BEST: for (int k = 1; k < NB; ++k) {  // the eight: the larger ratio, and of equal ratios the first
        const ap_int<PB + 41> x = ap_int<PB + 41>(bp[k]) * ap_int<41>(best_n);
        const ap_int<PB + 41> y = ap_int<PB + 41>(best_p) * ap_int<41>(bn[k]);
        if (x > y || (x == y && bi[k] < best)) {
            best_p = bp[k];
            best_n = bn[k];
            best = bi[k];
        }
    }
    r.status = ReadStatus::OK;
    r.ell = best;
    r.p = best_p;
    streamutils::write_msg<128>(r, m_res);
}

// The sequencer, the ring at one bank of NRX * 32 bits (C = 8): bank 0 at BASE.
template <int NRX, int B, int L, int C, unsigned long long BASE, unsigned long long HDR, int QB,
          int PS, int PB, int IOID, int WBW, typename TJob, typename TRes, typename TEng,
          typename TEngIn, typename TEst>
void aoa_search_seq_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                         hls::stream<ap_uint<NRX * 32> >& m_rcmd, hls::stream<ap_uint<NRX * 32> >& s_data,
                         hls::stream<TEng>& m_eng, hls::stream<TEngIn>& s_eng,
                         hls::stream<TEst>& s_est) {
    aoa_search_seq_body<NRX, B, L, C, 1, NRX * 32, BASE, 0, HDR, QB, PS, PB, IOID, WBW, 0>(
        s_job, m_res, m_rcmd, s_data, m_eng, s_eng, s_est);
}

// The sequencer, the ring in NBK banks of RBW bits (C = 12: 2 x 512, 4 x 256).
template <int NRX, int B, int L, int C, int NBK, int RBW, unsigned long long BASE, unsigned long long STRIDE,
          unsigned long long HDR, int QB, int PS, int PB, int IOID, int WBW, typename TJob, typename TRes,
          typename TEng, typename TEngIn, typename TEst>
void aoa_search_seq_nb_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                            hls::stream<ap_uint<RBW> >& m_rcmd, hls::stream<ap_uint<RBW> >& s_data,
                            hls::stream<TEng>& m_eng, hls::stream<TEngIn>& s_eng,
                            hls::stream<TEst>& s_est) {
    aoa_search_seq_body<NRX, B, L, C, NBK, RBW, BASE, STRIDE, HDR, QB, PS, PB, IOID, WBW, 0>(
        s_job, m_res, m_rcmd, s_data, m_eng, s_eng, s_est);
}

// The sequencer on the buffer pool (plans/aoa_buffer_pool.md): the same banks, each job's slot a buffer, no
// header read.
template <int NRX, int B, int L, int C, int NBK, int RBW, unsigned long long BASE, unsigned long long STRIDE,
          int QB, int PS, int PB, int IOID, int WBW, typename TJob, typename TRes, typename TEng,
          typename TEngIn, typename TEst>
void aoa_search_seq_nb_pool_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                                 hls::stream<ap_uint<RBW> >& m_rcmd, hls::stream<ap_uint<RBW> >& s_data,
                                 hls::stream<TEng>& m_eng, hls::stream<TEngIn>& s_eng,
                                 hls::stream<TEst>& s_est) {
    aoa_search_seq_body<NRX, B, L, C, NBK, RBW, BASE, STRIDE, 0, QB, PS, PB, IOID, WBW, 1>(
        s_job, m_res, m_rcmd, s_data, m_eng, s_eng, s_est);
}

#endif  // AOA_SEARCH_SEQ_TASK_H
