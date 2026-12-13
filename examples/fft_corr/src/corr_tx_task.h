#ifndef EXAMPLES_FFT_CORR_TX_TASK_H
#define EXAMPLES_FFT_CORR_TX_TASK_H
// corr_tx_task.h -- the correlator's back (HAND-WRITTEN), the HLS twin of
// examples/fft_corr/fft_corr.py::CorrTx.  ONE FIRING = ONE COMMAND, which it learns from the tags
// beside the datapath (the FFTs frame by count and carry nothing through):
//
//   1. frame 0's Tag: it heads the answer with Resp(tx_id, n) -- Resp(tx_id, 0) for BAD_N, which has no
//      frames, then the status, and stop;
//   2. the command's n * NW words of z, ONE LOOP a word an iteration, forwarded from the inverse FFT as
//      they come: one burst, TLAST on the last word of the last frame.  At each later frame's first word,
//      that frame's tag.  A frame tagged TLAST_EARLY closes the burst at its last word, and nothing more
//      is read or written: the loop runs out its count idle (no break: corr_rx_task.h);
//   3. Status(tx_id, OK or the error).  An error stops the task until a reset.
//
// One flat loop for the same reason as rx's: a stall here between frames back-pressures the inverse
// FFT, and through it the whole chain.
#include "hls_stream.h"
#include <ap_int.h>
#include "streamutils_hls.h"
#include "fft_corr_config.h"
#include "tag.h"
#include "resp.h"
#include "status.h"

template <typename TT, typename TO, typename TS>
static void corr_tx_task(hls::stream<TT>& s_tag, hls::stream<ap_uint<CORR_W_Z> >& s_z,
                         hls::stream<TO>& m_out, hls::stream<TS>& m_status) {
    const int NW = CORR_NW;
    const int WO = CORR_W_OUT;

    static bool halted = false;
#pragma HLS reset variable=halted
    if (halted) return;

    // 1. frame 0's tag, and the answer's header
    Tag t;
    streamutils::read_msg<CORR_W_TAG>(t, s_tag);
    const ap_uint<16> tx_id = t.tx_id;
    const ap_uint<16> n = t.n;
    Resp r;
    r.tx_id = tx_id;
    r.n = (t.err == StatusCode::BAD_N) ? ap_uint<16>(0) : n;
    streamutils::write_msg<WO>(r, m_out);
    StatusCode err = t.err;
    if (err != StatusCode::BAD_N) {
        // 2. the words
        const ap_uint<32> total = ap_uint<32>(n) * NW;
        ap_uint<16> w = 0;
        ap_uint<16> f = 0;
        bool dead = false;
        // Whether the current frame closes the burst: decided at the frame's first word (from its tag),
        // used at its last.  Read before it is updated, so no iteration both reads a tag and sets TLAST
        // from it (the timing rule: do not decide, compute and commit in one iteration).
        bool bad = (err != StatusCode::OK);         // this frame's tag carried an error: one bit
        bool close = (n == 1) || bad;
    WORDS:
        for (ap_uint<32> i = 0; i < total; ++i) {
#pragma HLS PIPELINE II=1
            const bool last = (w == NW - 1) && close;
            if (!dead) {
                if (w == 0 && f != 0) {
                    streamutils::read_msg<CORR_W_TAG>(t, s_tag);
                    err = t.err;
                    bad = (err != StatusCode::OK);
                    close = (f == n - 1) || bad;
                }
                const ap_uint<CORR_W_Z> d = s_z.read();
                streamutils::write_boundary_word<TO, WO>(m_out, d, last);
            }
            if (w == NW - 1) {
                dead = dead || bad;
                w = 0;
                f = f + 1;
            } else {
                w = w + 1;
            }
        }
    }

    // 3. the status
    Status s;
    s.tx_id = tx_id;
    s.status = err;
    streamutils::write_msg<CORR_W_ST>(s, m_status);
    if (err != StatusCode::OK) halted = true;
}

#endif  // EXAMPLES_FFT_CORR_TX_TASK_H
