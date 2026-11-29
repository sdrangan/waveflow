// systolic_engine_rx_task.h -- the systolic engine's receiver: one command per firing.
//
// Reads an EngineCmd, validates it (the operation: BAD_OP; the dimensions against the maxima and the
// array, and keep_a only with one panel: BAD_DIMS), sends the job to both loaders and the core and the
// reply to the store, then forwards the operand bursts in order -- A bursts to one loader, B bursts
// to the other -- a word a cycle.  With keep_a the payload is A then the nb matrices B; otherwise, per
// output and per panel, A then B.  A refused command is answered (its status, no outputs) and is
// FATAL: the receiver stops taking input until a reset.  IN_T is s_in's word type (KernelTask.framed).
//
// GRAM (op 3, MatmulOp.GRAM) is MUL_AH with B = A: per output and panel ONE burst, the stored A
// (kp x m), each word forwarded to both loaders in the same cycle -- the one operand read once.  It
// needs n = m, no keep_a, and A and B in one format (the burst is read as both): an engine whose
// formats differ refuses it (BAD_OP), and compiles today's receiver unchanged (SAME_AB is false).
// Python twin: waveflow.linalg.systolic_engine.EngineRx.
#ifndef WF_SYSTOLIC_ENGINE_RX_TASK_H
#define WF_SYSTOLIC_ENGINE_RX_TASK_H
#include "hls_stream.h"
#include <ap_int.h>
#include <type_traits>
#include "streamutils_hls.h"
#include "wf_linalg_msg.h"
#include "wf_linalg_traits.h"
#include "wf_engine_cmd.h"
#include "wf_engine_job.h"
#include "wf_engine_reply.h"

template <int WBW, int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int IOID,
          typename IN_T>
static void systolic_engine_rx_task(hls::stream<IN_T>& s_in, hls::stream<ap_uint<64> >& a_job,
                                    hls::stream<ap_uint<64> >& b_job,
                                    hls::stream<ap_uint<64> >& core_job,
                                    hls::stream<ap_uint<64> >& reply,
                                    hls::stream<streamutils::framed_word<WBW> >& pay_a,
                                    hls::stream<streamutils::framed_word<WBW> >& pay_b) {
    // Set by a refused command, cleared only by a reset: then a firing reads nothing.
    static bool halted = false;
#pragma HLS reset variable = halted
    if (halted) return;
    typedef wf_systolic_io_traits<IOID> IO;
    const int LW = IO::a_mem::template lane_capacity<WBW>();  // memory elements per word
    // GRAM's operand is read as A and as B: only where they share a format
    const bool SAME_AB = std::is_same<typename IO::a_t, typename IO::b_t>::value;
    EngineCmd c;
    streamutils::read_msg<WBW>(c, s_in);
    const int op = c.op, m = c.m, kp = c.kp, n = c.n, np = c.npanels, nb = c.nb;
    const bool keep = c.keep_a != 0;
    const bool gram = SAME_AB && op == 3;
    int st = wf_linalg::OK;
    if (op != 1 && op != 2 && !gram) {  // waveflow.linalg.systolic.MatmulOp
        st = wf_linalg::BAD_OP;
    } else if (m < 1 || m > MMAX || kp < 1 || kp > KMAX || n < 1 || n > NMAX || np < 1 ||
               np > PMAX || nb < 1 || m % R != 0 || n % C != 0 || (keep && np != 1) ||
               (gram && (n != m || keep))) {
        st = wf_linalg::BAD_DIMS;
    }
    EngineReply r;
    r.tx_id = c.tx_id;
    r.status = st;
    r.m = m;
    r.n = n;
    r.nb = (st == wf_linalg::OK) ? nb : 0;
    if (st != wf_linalg::OK) {
        r.template write_stream<64>(reply);
        halted = true;
        return;
    }
    EngineJob j;
    j.op = op;
    j.keep_a = c.keep_a;
    j.m = m;
    j.kp = kp;
    j.n = n;
    j.npanels = np;
    j.nb = nb;
    j.template write_stream<64>(a_job);
    j.template write_stream<64>(b_job);
    j.template write_stream<64>(core_job);
    r.template write_stream<64>(reply);
    const int wa = (m * kp + LW - 1) / LW, wb = (kp * n + LW - 1) / LW;
    // Each output's payload in ONE pipelined loop, a word a cycle: a loop per burst paid its exit and
    // re-entry at every switch between A and B (plans/systolic_characterization.md).  Its words are
    // np (A, B) pairs -- np <= PMAX, so a few adds, no multiplier -- or with keep_a the one A on the
    // first output, then a B each; for GRAM np bursts of A alone.  (A bound of nb·np·(wa+wb) cost 6
    // DSP, or 2.4k LUT built from fabric; an exit tested on a burst count missed 4 ns.)
    int pair_words = 0;
    for (int p = 0; p < PMAX; ++p) {
#pragma HLS UNROLL
        if (p < np) pair_words += gram ? wa : wa + wb;
    }
OUTS:
    for (int ob = 0; ob < nb; ++ob) {
#pragma HLS LOOP_TRIPCOUNT max = 4
        const int words = keep ? (ob == 0 ? wa + wb : wb) : pair_words;
        ap_uint<16> w = 0;              // the word within the current burst
        bool is_a = !keep || ob == 0;   // keep_a: A on the first output only
    FWD:
        for (int i = 0; i < words; ++i) {
#pragma HLS LOOP_TRIPCOUNT max = PMAX * (MMAX * KMAX + KMAX * NMAX) / 2
#pragma HLS PIPELINE II = 1
            bool last;
            const ap_uint<WBW> d = streamutils::read_boundary_word<IN_T, WBW>(s_in, last);
            if (gram) {  // the one operand to both loaders (wa = wb: n = m)
                streamutils::write_boundary_word<streamutils::framed_word<WBW>, WBW>(pay_a, d, last);
                streamutils::write_boundary_word<streamutils::framed_word<WBW>, WBW>(pay_b, d, last);
            } else if (is_a) {
                streamutils::write_boundary_word<streamutils::framed_word<WBW>, WBW>(pay_a, d, last);
            } else {
                streamutils::write_boundary_word<streamutils::framed_word<WBW>, WBW>(pay_b, d, last);
            }
            if (w == (is_a ? wa : wb) - 1) {  // the burst's last word: the next burst
                w = 0;
                is_a = keep ? false : !is_a;
            } else {
                ++w;
            }
        }
    }
}

#endif  // WF_SYSTOLIC_ENGINE_RX_TASK_H
