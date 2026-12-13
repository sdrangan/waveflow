#ifndef EXAMPLES_FFT_CORR_RX_TASK_H
#define EXAMPLES_FFT_CORR_RX_TASK_H
// corr_rx_task.h -- the correlator's front (HAND-WRITTEN), the HLS twin of
// examples/fft_corr/fft_corr.py::CorrRx.  ONE FIRING = ONE COMMAND:
//
//   1. CorrCmd(tx_id, n) off s_in.  n = 0 is BAD_N: a tag saying so to tx, and stop;
//   2. the command's n * NW data words, ONE LOOP a word an iteration: each word's 8 lanes split, lanes
//      0-3 (x) to fft_x and 4-7 (y) to fft_y, with the generated lane routines.  On a frame's last word,
//      that frame's Tag to tx -- after the frame, so it can say the frame ended early.
//
// ONE FLAT LOOP, NOT A LOOP OF FRAMES.  A frame loop around a word loop spends a few cycles at every
// frame's end, and an FFT that sees an idle cycle between two frames starts the second no earlier than
// 2L/R after the first (SsrFft's gap rule, docs/guide/dsp/ssr_fft/timing.md): half the throughput.  So
// the frames of a command go out back to back, and the tag is written from inside the loop.
//
// AN EARLY TLAST: the rest of that frame is padded with zeros (the FFTs need whole frames), the frame's
// tag says TLAST_EARLY, and nothing more is read or written: the loop runs out its count idle -- no
// break, no done flag (a loop exit in a pipelined TLAST loop has hung at RTL; the head-tested count is
// the form that works) -- and the task stops until a reset.
#include "hls_stream.h"
#include <ap_int.h>
#include "streamutils_hls.h"
#include "fft_corr_config.h"
#include "corr_cmd.h"
#include "tag.h"

template <typename TI, typename TT>
static void corr_rx_task(hls::stream<TI>& s_in, hls::stream<ap_uint<CORR_W_X> >& m_x,
                         hls::stream<ap_uint<CORR_W_X> >& m_y, hls::stream<TT>& m_tag) {
    typedef corr_cx_in::value_type in_c;
    typedef typename in_c::value_type in_t;
    const int NW = CORR_NW;
    // The packing factors: samples a word of the FFTs' input (PF), and of the input word, which carries
    // PF of x and then the PF of y at the same index.
    const int PF = corr_cx_in::lane_capacity<CORR_W_X>();
    const int PF_IN = corr_cx_in::lane_capacity<CORR_W_IN>();
    static_assert(PF_IN == 2 * PF, "an input word is a word of x and a word of y");

    // Set by an error, cleared only by a reset.
    static bool halted = false;
#pragma HLS reset variable=halted
    if (halted) return;

    // 1. the command
    CorrCmd cmd;
    streamutils::read_msg<CORR_W_IN>(cmd, s_in);
    Tag t;
    t.tx_id = cmd.tx_id;
    t.n = cmd.n;
    if (cmd.n == 0) {
        t.frame = 0;
        t.err = StatusCode::BAD_N;
        streamutils::write_msg<CORR_W_TAG>(t, m_tag);
        halted = true;
        return;
    }

    // 2. the words: a word to each FFT an iteration, a tag at each frame's end
    const ap_uint<32> total = ap_uint<32>(cmd.n) * NW;
    ap_uint<16> w = 0;              // word within the frame
    ap_uint<16> f = 0;              // frame
    bool early = false;             // this frame's input ended (TLAST) before its last word
    bool dead = false;              // an error was tagged: read and write nothing more
WORDS:
    for (ap_uint<32> i = 0; i < total; ++i) {
#pragma HLS PIPELINE II=1
        in_c v[PF_IN];
#pragma HLS ARRAY_PARTITION variable=v complete dim=1
        bool tl_early = false;
        if (!dead && !early) {
            streamutils::tlast_status ts = streamutils::tlast_status::no_tlast;
            corr_cx_in::read_boundary_lane<CORR_W_IN>(s_in, v, PF_IN, ts);
            tl_early = (ts == streamutils::tlast_status::tlast_at_end) && (i != total - 1);
        } else {
            for (int q = 0; q < PF_IN; ++q) {
#pragma HLS UNROLL
                v[q] = in_c(in_t(0), in_t(0));
            }
        }
        const bool err = early || tl_early;
        if (!dead) {
            in_c x[PF], y[PF];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
#pragma HLS ARRAY_PARTITION variable=y complete dim=1
            for (int q = 0; q < PF; ++q) {
#pragma HLS UNROLL
                x[q] = v[q];
                y[q] = v[q + PF];
            }
            corr_cx_in::write_stream_lane<CORR_W_X>(x, m_x);
            corr_cx_in::write_stream_lane<CORR_W_X>(y, m_y);
            if (w == NW - 1) {
                t.frame = f;
                t.err = err ? StatusCode::TLAST_EARLY : StatusCode::OK;
                streamutils::write_msg<CORR_W_TAG>(t, m_tag);
            }
        }
        if (w == NW - 1) {
            dead = dead || err;
            early = false;
            w = 0;
            f = f + 1;
        } else {
            early = err;
            w = w + 1;
        }
    }
    if (dead) halted = true;
}

#endif  // EXAMPLES_FFT_CORR_RX_TASK_H
