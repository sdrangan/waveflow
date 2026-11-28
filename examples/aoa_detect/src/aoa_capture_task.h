#ifndef AOA_CAPTURE_TASK_H
#define AOA_CAPTURE_TASK_H
// aoa_capture_task.h -- the capture and power detector: every block's samples written into the ring
// through BRAM windows' port B, each channel's energy summed in the same pass, and at the block's end
// the comparisons, the notifications and the counters (plans/aoa_capture_rtl.md).
//
// Its Python twin is `CaptureKernel.run_iter` (examples/aoa_detect/capture.py), the pysim golden and
// NOT the source of this file.  One firing is one block, a straight-line body (the loop-optimization
// guide's default shape):
//
//   1. the samples, C * B sample words of 512 bits (16 complex int16 antennas a word, sample after
//      sample, channel after channel within a sample), a word a cycle (II=1), each unpacked by the
//      generated lane routine into its 16 samples: |x|^2 summed into its channel's accumulator, and
//      the samples packed by the same routines into the bank word(s) at its channel's address.  The
//      slot's header (`SlotHeader`, the block index) is written with the first word -- the block's
//      first blocking read comes first;
//   2. at the block's end, never blocking: the controller's answers (`StateMsg`: a channel's state,
//      and a credit back), then the thresholds (`Thresholds`, from the register bank), then this
//      block's energies and two bits a channel (below the departure threshold, at or above the
//      arrival one) kept R blocks deep;
//   3. which channels to notify, decided before the sends: a channel not pending whose bit for its
//      state is set -- for the current block, or with catch-up (CU) the earliest block in
//      [max(since, n - R + 2), n] -- departures first by channel, then arrivals round-robin; the
//      credits free counted once, a notification only with one, otherwise a drop counted;
//   4. the counters (`Counters`), on the register bank's status stream.
//
// State kept across blocks, as the golden keeps it, each cleared by the kernel's reset: every
// channel's state, its pending block and `since`, the thresholds, the credits out, the next tx_id,
// the round-robin start, the counters and the block index; the last R blocks' energies and bits need
// no reset (only blocks already written are read).
//
// Two bodies, one a bank count -- their bank-write loops differ, and so do their ports:
//   * one bank of 512 bits: each sample word is one bank word, written the cycle it arrives;
//   * four banks of 128 bits: channel j's words go to bank j % 4, a 512-bit word every fourth cycle
//     into each bank, which writes it as four 128-bit words, one a cycle: every bank writes lane
//     (t - b) mod 4 of the last word it received, so all four write every cycle and the loop runs
//     three cycles longer to finish the last words.
#include "hls_stream.h"
#include <ap_int.h>

#include "ch_state.h"
#include "complex__int16_array_utils.h"
#include "counters.h"
#include "kind.h"
#include "notification.h"
#include "slot_header.h"
#include "state_msg.h"
#include "streamutils_hls.h"
#include "thresholds.h"

namespace aoa_capture {

namespace cu = complex__int16_array_utils;

typedef ap_uint<48> energy_t;
/// A sample word: 16 complex int16 antennas.
static const int WORD = 512;
static const int NRX = 16;
/// The controller's messages.
static const int MSG = 128;
/// The detector's view of a channel: the controller's two states, and pending.
static const int ABSENT = 0, ACTIVE = 1, PENDING = 2;

/// |x|^2 of one sample word: the 16 antennas' re^2 + im^2, exact (36 bits).
inline ap_uint<36> word_energy(const cu::value_type x[NRX]) {
#pragma HLS INLINE
    ap_uint<36> e = 0;
    for (int k = 0; k < NRX; k++) {
#pragma HLS UNROLL
        const ap_int<32> re2 = x[k].re * x[k].re;
        const ap_int<32> im2 = x[k].im * x[k].im;
        e += (ap_uint<32>)((ap_uint<31>)re2 + (ap_uint<31>)im2);
    }
    return e;
}

/// The slot's header word at the bank width.
template <int BW>
ap_uint<BW> header_word(ap_uint<32> n) {
#pragma HLS INLINE
    SlotHeader h;
    h.block = n;
    ap_uint<BW> w[1];
    h.write_array<BW>(w);
    return w[0];
}

/// The samples of block n into one 512-bit bank, and each channel's energy.
template <int C, int B, int R, typename TSamp>
void samples_1b(hls::stream<TSamp>& s_samp, ap_uint<WORD> ring_hdr[R], ap_uint<WORD> ring_b0[R * C * B],
                ap_uint<32> n, energy_t acc[C]) {
    const int NW = C * B;                         // sample words a block
    const ap_uint<16> base = (n % R) * NW;        // the slot's first word: C channels of B words
    const ap_uint<WORD> hw = header_word<WORD>(n);
samples:
    for (int i = 0; i < NW; i++) {
#pragma HLS PIPELINE II=1
        cu::value_type x[NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
        streamutils::tlast_status tl;
        cu::read_boundary_lane<WORD>(s_samp, x, NRX, tl);
        if (i == 0) ring_hdr[n % R] = hw;         // the header with the block's first word
        const int j = i % C, s = i / C;
        ap_uint<WORD> bw;
        cu::write_array_lane<WORD>(x, &bw, NRX);
        ring_b0[base + j * B + s] = bw;
        acc[j] += word_energy(x);
    }
}

/// Bank BB's write at cycle t: lane (t - BB) mod 4 of the last word it received, when that word is one
/// of the block's.
template <int BB, int NW>
void bank_write(ap_uint<128> ring[], int t, const ap_uint<16> base[4], const ap_uint<128> pk[4][4]) {
#pragma HLS INLINE
    const int k = (t - BB) & 3;
    const int t0 = t - k;
    if (t0 >= 0 && t0 < NW) ring[base[BB] + k] = pk[BB][k];
}

/// The samples of block n into four 128-bit banks, and each channel's energy.
template <int C, int B, int R, typename TSamp>
void samples_4b(hls::stream<TSamp>& s_samp, ap_uint<128> ring_hdr[R], ap_uint<128> ring_b0[R * C * B],
                ap_uint<128> ring_b1[R * C * B], ap_uint<128> ring_b2[R * C * B],
                ap_uint<128> ring_b3[R * C * B], ap_uint<32> n, energy_t acc[C]) {
    const int NB = 4, NW = C * B;
    const int CHW = B * NB;                       // a channel's block in its bank: B words of 4
    const int SLOTW = (C / NB) * CHW;             // a slot in a bank: its C / 4 channels
    const int PB = cu::lane_capacity<128>();      // samples a bank word
    static_assert(cu::lane_capacity<128>() * NB == NRX, "a sample word is four bank words");
    const ap_uint<16> slot_base = (n % R) * SLOTW;
    const ap_uint<128> hw = header_word<128>(n);
    ap_uint<128> pk[4][4];                        // per bank, its last word as four bank words
#pragma HLS ARRAY_PARTITION variable=pk complete dim=0
    ap_uint<16> base[4];                          // per bank, that word's first address
#pragma HLS ARRAY_PARTITION variable=base complete dim=1
samples:
    for (int t = 0; t < NW + NB - 1; t++) {
#pragma HLS PIPELINE II=1
        if (t < NW) {
            cu::value_type x[NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
            streamutils::tlast_status tl;
            cu::read_boundary_lane<WORD>(s_samp, x, NRX, tl);
            if (t == 0) ring_hdr[n % R] = hw;     // the header with the block's first word
            const int j = t % C, s = t / C;
            for (int b = 0; b < NB; b++) {        // the word's bank, j % 4 = t % 4
#pragma HLS UNROLL
                if ((t % NB) == b) {
                    for (int k = 0; k < NB; k++) {
#pragma HLS UNROLL
                        cu::write_array_lane<128>(&x[k * PB], &pk[b][k], PB);
                    }
                    base[b] = slot_base + (j / NB) * CHW + s * NB;
                }
            }
            acc[j] += word_energy(x);
        }
        bank_write<0, NW>(ring_b0, t, base, pk);
        bank_write<1, NW>(ring_b1, t, base, pk);
        bank_write<2, NW>(ring_b2, t, base, pk);
        bank_write<3, NW>(ring_b3, t, base, pk);
    }
}

/// The end of block n: answers, thresholds, this block's bits, the notifications, the counters.
template <int C, int R, int NCRED, int CU, int BW, typename TCfg, typename TState, typename TNotif,
          typename TCount>
void end_of_block(hls::stream<TCfg>& s_cfg, hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                  hls::stream<TCount>& m_count, const energy_t acc[C], ap_uint<32> n,
                  ap_uint<2> state[C], ap_uint<32> blk_of[C], ap_uint<32> since[C],
                  energy_t ehist[R][C], ap_uint<1> below[R][C], ap_uint<1> above[R][C],
                  energy_t& arrival, energy_t& departure, ap_uint<8>& outstanding, ap_uint<16>& next_tx,
                  ap_uint<8>& rr, ap_uint<32>& c_blocks, ap_uint<32>& c_notified,
                  ap_uint<32>& c_dropped) {
    // 1. the controller's answers: each ends a channel's pending state and returns a credit
answers:
    for (int q = 0; q < NCRED; q++) {
        if (s_state.empty()) break;
        StateMsg m;
        streamutils::read_msg<MSG>(m, s_state);
        const ap_uint<8> j = m.channel;
        if (j < C) {
            state[j] = (m.state == ChState::ACTIVE) ? ACTIVE : ABSENT;
            since[j] = blk_of[j] + 1;
            outstanding--;
        }
    }
    // 2. the thresholds, if the host committed new ones (the register bank holds one at a time)
thresholds:
    for (int q = 0; q < 2; q++) {
        if (s_cfg.empty()) break;
        Thresholds th;
        streamutils::read_msg<BW>(th, s_cfg);
        arrival = th.arrival;
        departure = th.departure;
    }
    // ... and this block's energies and bits, against them
    const ap_uint<8> slot = n % R;
bits:
    for (int j = 0; j < C; j++) {
        ehist[slot][j] = acc[j];
        below[slot][j] = acc[j] < departure;
        above[slot][j] = acc[j] >= arrival;
    }
    // 3. which channels, and for which block -- decided before any is sent
    bool hit[C];
    ap_uint<32> hb[C];
#pragma HLS ARRAY_PARTITION variable=hit complete dim=1
#pragma HLS ARRAY_PARTITION variable=hb complete dim=1
scan:
    for (int j = 0; j < C; j++) {
        hit[j] = false;
        hb[j] = n;
        if (state[j] != PENDING) {
            const bool dep = state[j] == ACTIVE;
            if (CU) {
                // the earliest block in [max(since, n - R + 2), n] whose bit for the state is set
                ap_uint<32> first = (n >= R - 2) ? (ap_uint<32>)(n - (R - 2)) : (ap_uint<32>)0;
                if (since[j] > first) first = since[j];
            window:
                for (int d = 0; d < R - 1; d++) {
#pragma HLS UNROLL
                    const ap_int<34> b = (ap_int<34>)n - (R - 2) + d;
                    const ap_uint<8> bs = (ap_uint<8>)(b & (R - 1));
                    const bool bit = dep ? (bool)below[bs][j] : (bool)above[bs][j];
                    if (!hit[j] && b >= (ap_int<34>)first && bit) {
                        hit[j] = true;
                        hb[j] = (ap_uint<32>)b;
                    }
                }
            } else {
                hit[j] = dep ? (bool)below[slot][j] : (bool)above[slot][j];
            }
            if (!hit[j]) since[j] = n + 1;        // nothing crossed: compared up to n
        }
    }
    const ap_uint<8> free = NCRED - outstanding;  // the credits free, counted once
    ap_uint<8> sent = 0;
    // departures first, by channel; then arrivals round-robin from rr
notify:
    for (int i = 0; i < 2 * C; i++) {
        const bool departures = i < C;
        const int j = departures ? i : (int)((rr + (i - C)) % C);
        const bool want = hit[j] && (departures ? state[j] == ACTIVE : state[j] == ABSENT);
        if (want) {
            if (sent >= free) {
                c_dropped++;
            } else {
                const ap_uint<32> b = hb[j];
                Notification m;
                m.tx_id = next_tx;
                m.block = b;
                m.channel = j;
                m.kind = departures ? Kind::DEPARTURE : Kind::ARRIVAL;
                m.slot = b % R;
                m.energy = ehist[b % R][j];
                streamutils::write_msg<MSG>(m, m_notif);
                next_tx++;
                state[j] = PENDING;
                blk_of[j] = b;
                sent++;
                c_notified++;
            }
        }
    }
    rr = (rr + 1) % C;
    outstanding += sent;
    // 4. the counters
    c_blocks++;
    Counters ct;
    ct.blocks = c_blocks;
    ct.notified = c_notified;
    ct.dropped = c_dropped;
    streamutils::write_msg<BW>(ct, m_count);
}

}  // namespace aoa_capture

// The statics a body keeps, and their reset (a macro only to state them once for both bodies).
#define AOA_CAPTURE_STATE(C, R)                                                                     \
    static ap_uint<2> state[C];                                                                     \
    _Pragma("HLS ARRAY_PARTITION variable=state complete dim=1")                                    \
    _Pragma("HLS reset variable=state")                                                             \
    static ap_uint<32> blk_of[C];                                                                   \
    _Pragma("HLS ARRAY_PARTITION variable=blk_of complete dim=1")                                   \
    _Pragma("HLS reset variable=blk_of")                                                            \
    static ap_uint<32> since[C];                                                                    \
    _Pragma("HLS ARRAY_PARTITION variable=since complete dim=1")                                    \
    _Pragma("HLS reset variable=since")                                                             \
    static aoa_capture::energy_t ehist[R][C];                                                       \
    static ap_uint<1> below[R][C];                                                                  \
    _Pragma("HLS ARRAY_PARTITION variable=below complete dim=0")                                    \
    static ap_uint<1> above[R][C];                                                                  \
    _Pragma("HLS ARRAY_PARTITION variable=above complete dim=0")                                    \
    static aoa_capture::energy_t arrival = ~aoa_capture::energy_t(0);                               \
    _Pragma("HLS reset variable=arrival")                                                           \
    static aoa_capture::energy_t departure = 0;                                                     \
    _Pragma("HLS reset variable=departure")                                                         \
    static ap_uint<8> outstanding = 0;                                                              \
    _Pragma("HLS reset variable=outstanding")                                                       \
    static ap_uint<16> next_tx = 0;                                                                 \
    _Pragma("HLS reset variable=next_tx")                                                           \
    static ap_uint<8> rr = 0;                                                                       \
    _Pragma("HLS reset variable=rr")                                                                \
    static ap_uint<32> c_blocks = 0, c_notified = 0, c_dropped = 0;                                 \
    _Pragma("HLS reset variable=c_blocks")                                                          \
    _Pragma("HLS reset variable=c_notified")                                                        \
    _Pragma("HLS reset variable=c_dropped")                                                         \
    static ap_uint<32> block = 0;                                                                   \
    _Pragma("HLS reset variable=block")

/// One bank of 512 bits.
template <int C, int B, int R, int NCRED, int CU, typename TSamp, typename TCfg, typename TState,
          typename TNotif, typename TCount>
void aoa_capture_1b_task(hls::stream<TSamp>& s_samp, hls::stream<TCfg>& s_cfg,
                         hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                         hls::stream<TCount>& m_count, ap_uint<512> ring_hdr[R],
                         ap_uint<512> ring_b0[R * C * B]) {
    AOA_CAPTURE_STATE(C, R)
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_1b<C, B, R>(s_samp, ring_hdr, ring_b0, block, acc);
    aoa_capture::end_of_block<C, R, NCRED, CU, 512>(
        s_cfg, s_state, m_notif, m_count, acc, block, state, blk_of, since, ehist, below, above,
        arrival, departure, outstanding, next_tx, rr, c_blocks, c_notified, c_dropped);
    block++;
}

/// Four banks of 128 bits.
template <int C, int B, int R, int NCRED, int CU, typename TSamp, typename TCfg, typename TState,
          typename TNotif, typename TCount>
void aoa_capture_4b_task(hls::stream<TSamp>& s_samp, hls::stream<TCfg>& s_cfg,
                         hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                         hls::stream<TCount>& m_count, ap_uint<128> ring_hdr[R],
                         ap_uint<128> ring_b0[R * C * B], ap_uint<128> ring_b1[R * C * B],
                         ap_uint<128> ring_b2[R * C * B], ap_uint<128> ring_b3[R * C * B]) {
    AOA_CAPTURE_STATE(C, R)
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_4b<C, B, R>(s_samp, ring_hdr, ring_b0, ring_b1, ring_b2, ring_b3, block, acc);
    aoa_capture::end_of_block<C, R, NCRED, CU, 128>(
        s_cfg, s_state, m_notif, m_count, acc, block, state, blk_of, since, ehist, below, above,
        arrival, departure, outstanding, next_tx, rr, c_blocks, c_notified, c_dropped);
    block++;
}

#endif  // AOA_CAPTURE_TASK_H
