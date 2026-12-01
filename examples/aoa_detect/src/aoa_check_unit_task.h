#ifndef AOA_CHECK_UNIT_TASK_H
#define AOA_CHECK_UNIT_TASK_H
// aoa_check_unit_task.h -- the vector unit's body (examples/aoa_detect/units.py, CheckUnit;
// plans/aoa_devices_rtl.md, Part B): one DepartureJob a firing, b.2 on its channel's block in the
// tracked direction, one DepartureResult -- AoaGolden.depart_stat line for line:
//
//     y  = a_ell^H x               per sample, the table row a_ell (AOA_UR / AOA_UI, aoa_steer.h)
//     y  = requant(y, YS, YB)      round half up, then saturate to YB signed bits
//     pb = sum |y|^2               over the block's B samples
//     pb = requant(pb, PBS, PBB)
//
// The block arrives from the unit's MemRStream (one MRCmd, the channel's chan_words words); then the
// slot's header (a 1-word MRCmd, issued after the block's last word): a header that does not name the
// job's block means the capture began writing the slot again during the read -- LATE, pb 0.
//
// A word holds PF = BW / 32 antennas; a sample is WPS = NRX / PF words (one at 512 bits, four at 128).
// The data loop takes a word a cycle (II=1), the dot product of its PF lanes unrolled; the sample's
// requantization and its |y|^2 at its last word.
//
// The request and its reply are on two streams: the first word of each reply is waited for with an
// empty() poll, never a blocking read in the request's state (waveflow-kernel-hls, rule 7).
#include <ap_int.h>
#include <hls_stream.h>

#include "complex__int16_array_utils.h"
#include "departure_job.h"
#include "departure_result.h"
#include "m_r_cmd.h"
#include "slot_header.h"
#include "streamutils_hls.h"
#include "aoa_steer.h"

namespace aoa_check {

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

}  // namespace aoa_check

// NRX antennas, B samples a block, C channels, NB banks of BW bits; bank b's base at bus word
// BASE + b * STRIDE, the header memory's at HDR (bus words); YS / PBS the golden's shifts, YB / PBB its
// widths.  POOL: the buffer pool's (plans/aoa_buffer_pool.md) -- the job's slot is a buffer, its block at
// (slot / NB) * NW in its bank, and no header is read (never LATE).  The firing, inlined into its task.
template <int NRX, int B, int C, int NB, int BW, unsigned long long BASE, unsigned long long STRIDE,
          unsigned long long HDR, int YS, int PBS, int YB, int PBB, int POOL, typename TJob, typename TRes>
void aoa_check_unit_body(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                         hls::stream<ap_uint<BW> >& m_rcmd, hls::stream<ap_uint<BW> >& s_data) {
#pragma HLS INLINE
    namespace xu = complex__int16_array_utils;
    const int PF = xu::lane_capacity<BW>();
    const int WPS = NRX / PF;                       // words a sample
    const int NW = B * WPS;                         // the channel's block, in words
    const int SLOT_W = (C / NB) * NW;               // a slot in a bank
    typedef ap_int<16 + 16 + 1 + 5> dot_t;          // a sum of NRX (<= 32) products of two int16 pairs
    typedef ap_int<2 * YB + 1 + 9> pb_t;            // a sum of B (<= 512) |y|^2

    DepartureJob job;
    streamutils::read_msg<128>(job, s_job);

    // The tracked direction's row of the table, into registers.
    ap_int<16> ar[NRX], ai[NRX];
#pragma HLS ARRAY_PARTITION variable=ar complete dim=1
#pragma HLS ARRAY_PARTITION variable=ai complete dim=1
ROW: for (int k = 0; k < NRX; ++k) {
#pragma HLS UNROLL
        ar[k] = AOA_UR[job.ell][k];
        ai[k] = AOA_UI[job.ell][k];
    }

    const int ch = (int)job.channel;
    MRCmd rd;
    if (POOL) {     // the buffer's block: buffer slot / NB of the channel's bank
        rd.addr = BASE + (unsigned long long)(ch % NB) * STRIDE + ((int)job.slot / NB) * NW;
    } else {
        rd.addr = BASE + (unsigned long long)(ch % NB) * STRIDE + (int)job.slot * SLOT_W + (ch / NB) * NW;
    }
    rd.len = NW;
    rd.write_stream<BW>(m_rcmd);
WAIT_BLOCK: while (s_data.empty()) {
    }

    dot_t yr = 0, yi = 0;
    pb_t pb = 0;
DATA: for (int i = 0; i < NW; ++i) {
#pragma HLS PIPELINE II=1
        xu::value_type x[PF];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
        xu::read_stream_lane<BW>(s_data, x);
        const int base = (i % WPS) * PF;
        dot_t pr = 0, pi = 0;
    LANE: for (int k = 0; k < PF; ++k) {
#pragma HLS UNROLL
            const ap_int<16> a_r = ar[base + k], a_i = ai[base + k];
            pr += x[k].re * a_r + x[k].im * a_i;          // Re(a^H x)
            pi += x[k].im * a_r - x[k].re * a_i;          // Im(a^H x)
        }
        const dot_t sr = (i % WPS == 0 ? dot_t(0) : yr) + pr;
        const dot_t si = (i % WPS == 0 ? dot_t(0) : yi) + pi;
        yr = sr;
        yi = si;
        if (i % WPS == WPS - 1) {
            const ap_int<YB> qr = aoa_check::requant<YB, YS>(sr);
            const ap_int<YB> qi = aoa_check::requant<YB, YS>(si);
            pb += qr * qr + qi * qi;
        }
    }

    bool ok = true;     // the pool's: no header to read
    if (!POOL) {
        MRCmd hr;
        hr.addr = HDR + job.slot;
        hr.len = 1;
        hr.write_stream<BW>(m_rcmd);
    WAIT_HEADER: while (s_data.empty()) {
        }
        SlotHeader h;
        h.read_stream<BW>(s_data);
        ok = h.block == job.block;
    }

    DepartureResult r;
    r.kind = Kind::DEPARTURE;
    r.tx_id = job.tx_id;
    if (ok) {
        r.status = ReadStatus::OK;
        r.pb = aoa_check::requant<PBB, PBS>(pb);
    } else {
        r.status = ReadStatus::LATE;
        r.pb = 0;
    }
    streamutils::write_msg<128>(r, m_res);
}

// The unit on the ring: the header read after the block (LATE when another block's).
template <int NRX, int B, int C, int NB, int BW, unsigned long long BASE, unsigned long long STRIDE,
          unsigned long long HDR, int YS, int PBS, int YB, int PBB, typename TJob, typename TRes>
void aoa_check_unit_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                         hls::stream<ap_uint<BW> >& m_rcmd, hls::stream<ap_uint<BW> >& s_data) {
    aoa_check_unit_body<NRX, B, C, NB, BW, BASE, STRIDE, HDR, YS, PBS, YB, PBB, 0>(s_job, m_res, m_rcmd, s_data);
}

// The unit on the buffer pool (plans/aoa_buffer_pool.md): each job's slot a buffer, no header read.
template <int NRX, int B, int C, int NB, int BW, unsigned long long BASE, unsigned long long STRIDE,
          int YS, int PBS, int YB, int PBB, typename TJob, typename TRes>
void aoa_check_unit_pool_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                              hls::stream<ap_uint<BW> >& m_rcmd, hls::stream<ap_uint<BW> >& s_data) {
    aoa_check_unit_body<NRX, B, C, NB, BW, BASE, STRIDE, 0, YS, PBS, YB, PBB, 1>(s_job, m_res, m_rcmd, s_data);
}

#endif  // AOA_CHECK_UNIT_TASK_H
