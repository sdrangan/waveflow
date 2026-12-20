#ifndef WAVEFLOW_DSP_NCO_NCO_TASK_H
#define WAVEFLOW_DSP_NCO_NCO_TASK_H
// nco_task.h -- Nco's hls::task bodies (waveflow/dsp/nco/hw.py), framework: the twins of Nco.run_iter,
// the mixer (nco_task) and the tone source (nco_src_task).
//
// ONE FIRING = ONE COMMAND (docs/guide/systems/command_response.md):
//   1. read the NcoCmd off s_cmd; a bad n (zero, or not a multiple of S) is BAD_N: the status, then halt;
//   2. head the results on m_out with an NcoResp;
//   3. one pipelined loop, a word of S samples an iteration: lane k's phase is phi + k*dphase (the
//      offsets made once a command; each lane keeps a phase register), advancing by S*dphase a
//      word -- ap_uint<WP> arithmetic, which wraps.  The mixer reads a data word and rotates each lane
//      (wf_nco::rotate); the source writes exp(j 2 pi phase) (wf_nco::sincos).  The word that completes
//      n carries TLAST, and so does the one answering a data word whose TLAST came early, which ends
//      the loop;
//   4. the status: OK, or TLAST_EARLY (then halt).
// The phase the command leaves is kept (`phase`, a static reset with the kernel) for continue_phase.
// AN ERROR IS FATAL: once `halted`, every firing returns at once, until a reset.
//
// Template parameters: C the configuration (waveflow.dsp.nco.hls.render_cfg), WD / WO the data and
// output word widths (the mixer), then each port's word type (KernelTask.framed).
#include "hls_stream.h"
#include <ap_int.h>
#include "streamutils_hls.h"
#include "wf_nco.h"
#include "nco_cmd.h"
#include "nco_resp.h"
#include "nco_status.h"

namespace nco_body {

// The lane offsets k * dphase and the step S * dphase, once a command.
template <class C>
static inline void offsets(const ap_uint<C::WP>& dp, ap_uint<C::WP> off[C::S], ap_uint<C::WP>& step) {
#pragma HLS INLINE
    for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
        off[k] = ap_uint<C::WP>(dp * k);
    }
    step = ap_uint<C::WP>(dp * C::S);
}

}  // namespace nco_body

template <class C, int WD, int WO, typename TC, typename TD, typename TO, typename TS>
static void nco_task(hls::stream<TC>& s_cmd, hls::stream<TD>& s_data, hls::stream<TO>& m_out,
                     hls::stream<TS>& m_status) {
    static bool halted = false;
#pragma HLS reset variable=halted
    static ap_uint<C::WP> phase = 0;
#pragma HLS reset variable=phase
    if (halted) {
        return;
    }
    NcoCmd cmd;
    streamutils::read_msg<32>(cmd, s_cmd);
    NcoStatus st;
    st.tx_id = cmd.tx_id;
    if (cmd.n == 0 || cmd.n % C::S != 0) {
        st.code = NcoCode::BAD_N;
        streamutils::write_msg<32>(st, m_status);
        halted = true;
        return;
    }
    NcoResp resp;
    resp.tx_id = cmd.tx_id;
    resp.n = cmd.n;
    streamutils::write_msg<WO>(resp, m_out);

    ap_uint<C::WP> off[C::S], step;
#pragma HLS ARRAY_PARTITION variable=off complete dim=1
    nco_body::offsets<C>(ap_uint<C::WP>(cmd.dphase), off, step);
    const ap_uint<C::WP> phi0 = (cmd.flags & 1) ? phase : ap_uint<C::WP>(cmd.phase0);
    // Each lane keeps its own phase, phi0 + k*dphase, and advances it by S*dphase a word: one add a lane
    // on the loop-carried path.  (One shared phi read as phi + off[k] let HLS chain the lanes' adds into
    // the recurrence: 4.49 ns at S = 4 against a 4 ns clock, Vitis HLS 2025.1, xczu48dr.)
    ap_uint<C::WP> ph[C::S];
#pragma HLS ARRAY_PARTITION variable=ph complete dim=1
    for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
        ph[k] = phi0 + off[k];
    }
    // One exit, at the bottom: the final word, or a data word's TLAST.  `last` is made once a command, so
    // the test is a compare against the counter, not an add and a compare chained into the exit
    // (loop_optimization.md: do not decide, compute and commit in one iteration).  n >= S here.
    const ap_uint<32> last = ap_uint<32>(cmd.n) - C::S;
    bool early = false;
SAMPLES:
    for (ap_uint<32> i = 0;; i += C::S) {
#pragma HLS PIPELINE II=1
        typename C::data_cx_t x[C::S];
        typename C::out_cx_t y[C::S];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
#pragma HLS ARRAY_PARTITION variable=y complete dim=1
        streamutils::tlast_status tl = streamutils::tlast_status::no_tlast;
        C::template read_data<WD>(s_data, x, C::S, tl);
        const bool final_word = (i == last);
        const bool in_tlast = (tl != streamutils::tlast_status::no_tlast);
        for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
            y[k] = wf_nco::rotate<C>(x[k], wf_nco::phase_to_angle<C>(ph[k]));
            ph[k] += step;
        }
        C::template write_out<WO>(y, m_out, final_word || in_tlast, C::S);
        if (final_word || in_tlast) {
            early = !final_word;
            break;
        }
    }
    phase = ph[0];
    st.code = early ? NcoCode::TLAST_EARLY : NcoCode::OK;
    streamutils::write_msg<32>(st, m_status);
    if (early) {
        halted = true;
    }
}

template <class C, int WO, typename TC, typename TO, typename TS>
static void nco_src_task(hls::stream<TC>& s_cmd, hls::stream<TO>& m_out, hls::stream<TS>& m_status) {
    static bool halted = false;
#pragma HLS reset variable=halted
    static ap_uint<C::WP> phase = 0;
#pragma HLS reset variable=phase
    if (halted) {
        return;
    }
    NcoCmd cmd;
    streamutils::read_msg<32>(cmd, s_cmd);
    NcoStatus st;
    st.tx_id = cmd.tx_id;
    if (cmd.n == 0 || cmd.n % C::S != 0) {
        st.code = NcoCode::BAD_N;
        streamutils::write_msg<32>(st, m_status);
        halted = true;
        return;
    }
    NcoResp resp;
    resp.tx_id = cmd.tx_id;
    resp.n = cmd.n;
    streamutils::write_msg<WO>(resp, m_out);

    ap_uint<C::WP> off[C::S], step;
#pragma HLS ARRAY_PARTITION variable=off complete dim=1
    nco_body::offsets<C>(ap_uint<C::WP>(cmd.dphase), off, step);
    const ap_uint<C::WP> phi0 = (cmd.flags & 1) ? phase : ap_uint<C::WP>(cmd.phase0);
    // A phase register a lane, as the mixer's (see nco_task), and one exit at the bottom on the final
    // word, `last` made once a command.  The phase the command leaves is `end`, taken from lane 0's
    // register on the final word: a register the loop carries through a select, which has no closed
    // form.  Read from ph[0] after the loop instead, HLS sums the recurrence where it can count the
    // trips (S = 1: n of them) and computes phi0 + n * dphase, a 32 x 32 multiply -- 3 DSPs a block
    // (Vitis HLS 2025.1, xczu48dr; plans/nco_cordic.md, 6c).
    ap_uint<C::WP> ph[C::S];
#pragma HLS ARRAY_PARTITION variable=ph complete dim=1
    for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
        ph[k] = phi0 + off[k];
    }
    const ap_uint<32> last = ap_uint<32>(cmd.n) - C::S;
    ap_uint<C::WP> end = phi0;
TONE:
    for (ap_uint<32> i = 0;; i += C::S) {
#pragma HLS PIPELINE II=1
        typename C::out_cx_t y[C::S];
#pragma HLS ARRAY_PARTITION variable=y complete dim=1
        for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
            typename C::tone_req_t c, s;
            wf_nco::sincos<C>(wf_nco::phase_to_angle<C>(ph[k]), c, s);
            const typename C::out_t oc = c, os = s;
            y[k] = typename C::out_cx_t(oc, os);
            ph[k] += step;
        }
        const bool final_word = (i == last);
        end = final_word ? ph[0] : end;
        C::template write_out<WO>(y, m_out, final_word, C::S);
        if (final_word) {
            break;
        }
    }
    phase = end;
    st.code = NcoCode::OK;
    streamutils::write_msg<32>(st, m_status);
}

#endif  // WAVEFLOW_DSP_NCO_NCO_TASK_H
