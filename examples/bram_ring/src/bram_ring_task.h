#ifndef BRAM_RING_TASK_H
#define BRAM_RING_TASK_H
// bram_ring_task.h -- the ring writer: a block written through BRAM windows' port B, the read of it
// forwarded to the MemRStream that reads the windows over the crossbar (plans/bram_window_port_b.md).
//
// Its Python twin is `RingWriter.run_iter` (examples/bram_ring/bram_ring.py), the pysim golden and NOT
// the source of this file.  One firing is one command, a straight-line body (the loop-optimization
// guide's default shape):
//
//   1. the command, read in one call (`RingCmd`, generated from the Python schema);
//   2. the decision, made once, before the loop: is the block (and the read) inside a bank, and is
//      `n` whole rows of banks?  A refused command still consumes its payload;
//   3. with `rfirst`, the read forwarded before the block -- one `MRCmd` a bank, on the bus's word
//      addresses (RB: bank 0's window as a word index; VW: words a 4 KB view);
//   4. the block: a payload word a cycle (II=1), word i to bank i % NB at waddr + i / NB.  The ring
//      ports are `mode=bram`, write-only (`storage_type=ram_1wnr`, one physical port: the A half; the
//      system top wires it to the window memory's port B and ties the B half);
//   5. without `rfirst`, the read forwarded after the block, so the reader sees it complete;
//   6. the response, echoing `tx_id`.
//
// THE READ LATENCY IS NOT HERE: the ports only write, and the `latency=` pragma on them comes from the
// window's memory (`bram_t2p.v`'s READ_LATENCY), reached through the bound BramIF.
#include "hls_stream.h"
#include <ap_int.h>

#include "bram_ring_cmd.h"
#include "bram_ring_resp.h"
#include "m_r_cmd.h"
#include "ring_status.h"

/// The command's block and read stay in a bank of NE words, and `n` is whole rows of NB banks.
template <int NB, int NE>
bool bram_ring_in_range(const RingCmd& c) {
    const ap_uint<18> per = c.n / NB;
    return (c.n % NB == 0) && (c.waddr + per <= NE) && (c.raddr + c.rlen <= NE);
}

/// The read of `rlen` words of each bank from `raddr`: one MRCmd a bank, bank 0 first.
template <int W, int NB, int RB, int VW>
void bram_ring_forward(const RingCmd& c, hls::stream<ap_uint<W> >& m_rd) {
forward_reads:
    for (int b = 0; b < NB; b++) {
        MRCmd m;
        m.addr = RB + b * VW + c.raddr;
        m.len = c.rlen;
        m.write_stream<W>(m_rd);
    }
}

template <int W>
void bram_ring_respond(const RingCmd& c, bool ok, hls::stream<ap_uint<W> >& m_resp) {
    RingResp r;
    r.tx_id = c.tx_id;
    r.status = ok ? RingStatus::OK : RingStatus::OUT_OF_RANGE;
    r.write_stream<W>(m_resp);
}

/// One bank of NE W-bit words.
template <int W, int NE, int RB, int VW>
void bram_ring_1b_task(hls::stream<ap_uint<W> >& s_cmd, hls::stream<ap_uint<W> >& s_data,
                       hls::stream<ap_uint<W> >& m_resp, hls::stream<ap_uint<W> >& m_rd,
                       ap_uint<W> ring_b0[NE]) {
    RingCmd c;
    c.read_stream<W>(s_cmd);
    const bool ok = bram_ring_in_range<1, NE>(c);
    const bool rd = ok && c.rlen != 0;
    if (rd && c.rfirst != 0) bram_ring_forward<W, 1, RB, VW>(c, m_rd);
write_block:
    for (ap_uint<17> i = 0; i < c.n; i++) {
#pragma HLS PIPELINE II=1
#pragma HLS LOOP_TRIPCOUNT min = 1 max = NE
        const ap_uint<W> x = s_data.read();
        if (ok) ring_b0[c.waddr + i] = x;           // refused: consumed, then dropped
    }
    if (rd && c.rfirst == 0) bram_ring_forward<W, 1, RB, VW>(c, m_rd);
    bram_ring_respond<W>(c, ok, m_resp);
}

/// Four banks of NE W-bit words: word i of the block to bank i % 4, at waddr + i / 4.
template <int W, int NE, int RB, int VW>
void bram_ring_4b_task(hls::stream<ap_uint<W> >& s_cmd, hls::stream<ap_uint<W> >& s_data,
                       hls::stream<ap_uint<W> >& m_resp, hls::stream<ap_uint<W> >& m_rd,
                       ap_uint<W> ring_b0[NE], ap_uint<W> ring_b1[NE], ap_uint<W> ring_b2[NE],
                       ap_uint<W> ring_b3[NE]) {
    RingCmd c;
    c.read_stream<W>(s_cmd);
    const bool ok = bram_ring_in_range<4, NE>(c);
    const bool rd = ok && c.rlen != 0;
    if (rd && c.rfirst != 0) bram_ring_forward<W, 4, RB, VW>(c, m_rd);
write_block:
    for (ap_uint<17> i = 0; i < c.n; i++) {
#pragma HLS PIPELINE II=1
#pragma HLS LOOP_TRIPCOUNT min = 1 max = 4 * NE
        const ap_uint<W> x = s_data.read();
        const ap_uint<16> a = c.waddr + (i >> 2);
        if (ok) {
            switch ((int)(i & 3)) {
                case 0: ring_b0[a] = x; break;
                case 1: ring_b1[a] = x; break;
                case 2: ring_b2[a] = x; break;
                default: ring_b3[a] = x; break;
            }
        }
    }
    if (rd && c.rfirst == 0) bram_ring_forward<W, 4, RB, VW>(c, m_rd);
    bram_ring_respond<W>(c, ok, m_resp);
}

#endif  // BRAM_RING_TASK_H
