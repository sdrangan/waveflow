#ifndef WIDE_RING_TASK_H
#define WIDE_RING_TASK_H
// wide_ring_task.h -- the wide ring's writer: a 512-bit sample input written a word a cycle across four
// 128-bit BRAM windows' port B, the reads of the device forwarded to the MemRStream that reads it over
// a 128-bit crossbar (plans/stream_width_and_views.md).
//
// Its Python twin is `WideRingWriter.run_iter` (examples/bram_ring/wide_ring.py), the pysim golden and
// NOT the source of this file.  One firing is one command, a straight-line body (the loop-optimization
// guide's default shape):
//
//   1. the command, read in one blocking call (`WideCmd`, generated from the Python schema);
//   2. a configuration (`WideCfg`), if one is waiting: never blocking (at most one is: the register
//      bank holds one snapshot until it is taken);
//   3. the decision, made once, before the loop: does the block stay in a bank?  A refused command
//      still consumes its payload;
//   4. the block: a sample word a cycle (II=1), unpacked by the generated lane routine into its four
//      128-bit lanes, lane b to bank b at waddr + i -- the lane loop's "a word per iteration" shape,
//      the four bank writes its unrolled datapath.  The ring ports are `mode=bram`, write-only
//      (`storage_type=ram_1wnr`; the system top wires the A half to the window memory's port B);
//   5. the reads, forwarded after the block: `rcount` MRCmds of `rlen` words, the first at bus word
//      RB + raddr, each next one VW words (a bank's window) further;
//   6. the response, echoing `tx_id`, and the status (`WideStat`): the words written so far, the mark.
//
// State kept across commands, as the golden keeps it: the words written and the latest mark, each
// cleared by the kernel's reset.
#include "hls_stream.h"
#include <ap_int.h>

#include "bram_ring_resp.h"
#include "m_r_cmd.h"
#include "ring_status.h"
#include "uint128_array_utils.h"
#include "wide_ring_cfg.h"
#include "wide_ring_cmd.h"
#include "wide_ring_stat.h"

/// Four banks of NE 128-bit words; RB: the device's first bus word; VW: bus words a bank's window.
template <int NE, int RB, int VW>
void wide_ring_task(hls::stream<ap_uint<128> >& s_cmd, hls::stream<ap_uint<512> >& s_data,
                    hls::stream<ap_uint<128> >& m_resp, hls::stream<ap_uint<128> >& m_rd,
                    hls::stream<ap_uint<128> >& s_cfg, hls::stream<ap_uint<128> >& m_status,
                    ap_uint<128> ring_b0[NE], ap_uint<128> ring_b1[NE], ap_uint<128> ring_b2[NE],
                    ap_uint<128> ring_b3[NE]) {
    namespace au = uint128_array_utils;
    const int PF = au::lane_capacity<512>();          // bank words a sample word: the banks
    static_assert(au::lane_capacity<512>() == 4, "a 512-bit sample word is four 128-bit bank words");
    static ap_uint<32> words = 0;                     // sample words written so far
#pragma HLS reset variable=words
    static ap_uint<16> mark = 0;                      // the latest configuration's mark
#pragma HLS reset variable=mark

    WideCmd c;
    c.read_stream<128>(s_cmd);
    if (!s_cfg.empty()) {
        WideCfg g;
        g.read_stream<128>(s_cfg);
        mark = g.mark;
    }
    const bool ok = c.waddr + c.n <= NE;
write_block:
    for (ap_uint<17> i = 0; i < c.n; i++) {
#pragma HLS PIPELINE II=1
#pragma HLS LOOP_TRIPCOUNT min = 1 max = NE
        au::value_type lane[PF];
#pragma HLS ARRAY_PARTITION variable=lane complete dim=1
        au::read_stream_lane<512>(s_data, lane, PF);
        const ap_uint<17> a = c.waddr + i;
        if (ok) {                                     // refused: consumed, then dropped
            ring_b0[a] = lane[0];
            ring_b1[a] = lane[1];
            ring_b2[a] = lane[2];
            ring_b3[a] = lane[3];
        }
    }
    if (ok) {
        words += c.n;
forward_reads:
        for (ap_uint<9> j = 0; j < c.rcount; j++) {
            MRCmd m;
            m.addr = RB + c.raddr + j * VW;
            m.len = c.rlen;
            m.write_stream<128>(m_rd);
        }
    }
    RingResp r;
    r.tx_id = c.tx_id;
    r.status = ok ? RingStatus::OK : RingStatus::OUT_OF_RANGE;
    r.write_stream<128>(m_resp);
    WideStat s;
    s.words = words;
    s.mark = mark;
    s.write_stream<128>(m_status);
}

#endif  // WIDE_RING_TASK_H
