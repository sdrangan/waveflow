#ifndef AOA_CAPTURE_TASK_H
#define AOA_CAPTURE_TASK_H
// aoa_capture_task.h -- the capture and power detector: every block's samples written into the ring
// through BRAM windows' port B, each channel's energy summed in the same pass, and at the block's end
// the comparisons, the notifications and the counters (plans/aoa_capture_rtl.md).
//
// Its Python twin is `CaptureKernel` (examples/aoa_detect/capture.py), the pysim golden and NOT the
// source of this file: a composite of two stages, a task each, joined by one `BlockEnergy` message a
// block, so the end of one block runs while the next block's samples arrive -- in series it would add
// its 55-76 cycles (csynth's estimate) to the 2,049 of the sample loop, slower than a block every 2,083
// cycles.  Each task fires once a block, a straight-line body (the loop-optimization guide's shape):
//
// The sample task (`aoa_capture_samples_<n>b_task`, CaptureSamples.run_iter):
//   1. the samples, C * B sample words of 512 bits (16 complex int16 antennas a word, sample after
//      sample, channel after channel within a sample), a word a cycle (II=1), each unpacked by the
//      generated lane routine into its 16 samples: |x|^2 summed into its channel's accumulator, and
//      the samples packed by the same routines into the bank word(s) at its channel's address.  The
//      slot's header (`SlotHeader`, the block index) is written with the first word -- the block's
//      first blocking read comes first;
//   2. the block's `BlockEnergy` (its index, each channel's sum) to the decide task.
//
// The decide task (`aoa_capture_decide_task`, CaptureDecide.run_iter; `aoa_capture_decide_g_task` with the
// sector gate of arrivals, golden.sector_gate, at C = 12), on each `BlockEnergy`:
//   1. never blocking: the controller's answers (`StateMsg`: a channel's state, and a credit back),
//      then the thresholds (`Thresholds`, from the register bank), then this block's energies and two
//      bits a channel (below the departure threshold, at or above the arrival one) kept R blocks deep;
//   2. which channels to notify, decided before the sends: a channel not pending whose bit for its
//      state is set -- for the current block, or with catch-up (CU) the earliest block in
//      [max(since, n - R + 2), n] -- departures first by channel, then arrivals round-robin; the
//      credits free counted once, a notification only with one, otherwise a drop counted;
//   3. the counters (`Counters`), on the register bank's status stream.
//
// State kept across blocks, as the golden keeps it, each cleared by the kernel's reset: the sample
// task's block index; the decide task's every channel's state, its pending block and `since`, the
// thresholds, the credits out, the next tx_id, the round-robin start and the counters.  The last R
// blocks' energies and bits need no reset (only blocks already written are read).
//
// Two sample bodies, one a bank count -- their bank-write loops differ, and so do their ports:
//   * one bank of 512 bits: each sample word is one bank word, written the cycle it arrives;
//   * four banks of 128 bits: channel j's words go to bank j % 4, a 512-bit word every fourth cycle
//     into each bank, which writes it as four 128-bit words, one a cycle: every bank writes lane
//     (t - b) mod 4 of the last word it received, so all four write every cycle and the loop runs
//     three cycles longer to finish the last words.
//
// At C = 12 (the three-sector site, plans/aoa_site_c12_rtl.md) the samples come two words a cycle:
// a beat of 1,024 bits is channels 2k and 2k+1 of one sample (capture.sample_burst's order), C / 2
// beats a sample, and the ring is 1,024 bits a cycle wide -- two more bodies, `_w2`, their banks padded
// to a power of two (RingLayout.mem_words; the addresses never pass bank_words):
//   * two banks of 512 bits: channel 2k's word to bank 0 and 2k+1's to bank 1, both at the beat's one
//     address, the cycle it arrives;
//   * four banks of 256 bits: a channel's word is two bank words, and a beat's two channels go to one
//     bank pair -- banks 0 and 1 on even beats, 2 and 3 on odd (C / 2 is even) -- so each bank writes
//     the first half of its word the beat it arrives and the second the next, when the other pair
//     takes the beat: all four write every cycle, the loop one beat longer.
// Both sum both channels' |x|^2 a beat.
//
// The buffer pool (plans/aoa_buffer_pool.md; pysim: CaptureKernel(store="pool")), at C = 12 two words a
// cycle: the same memories, used as single-channel buffers (global buffer g is buffer g / NB of bank
// g % NB), a notified block's buffer held until its answer.  Three tasks beside the ring's, `_pool`:
//   * the sample tasks (`aoa_capture_samples_<n>b_w2_pool_task`): the block's `BufAlloc` first (the
//     buffer each channel writes, from the decide task; channel j's own buffer j at block 0), then the
//     ring's loop with each channel's words at its buffer's address -- no header;
//   * the decide task (`aoa_capture_decide_pool_task`): the answers, each freeing its channel's buffer
//     to the tail of its bank's free list; the thresholds and this block's bits (no catch-up); the
//     allocation, decided before anything is sent -- departures first by channel, then arrivals
//     round-robin, each taking the head of its bank's free list (the bank's never-used buffers first, in
//     order, then the freed ones in the order they were freed) or dropped; the next block's `BufAlloc`;
//     then the notifications, each carrying the buffer it filled; the counters.  No credits: the free
//     buffers are the credits.
//   * with catch-up (`aoa_capture_decide_pool_cu_task`, a firing of its own so the body without it is
//     untouched): while a channel is pending, the first block that crosses the threshold its job's likely
//     outcome watches (below the departure one for a search, at or above the arrival one for a check) is
//     held -- its buffer kept, the channel moved to a free one -- and when the answer makes it count it
//     is notified from that buffer, otherwise the buffer is freed; with no buffer free it is not held.
//     A channel caught up at a block's end counts as pending with the new job's kind for that block's
//     holds, so the block itself may be held (one held block a channel).
#include "hls_stream.h"
#include <ap_int.h>

#include "block_energy.h"
#if __has_include("block_energy12.h")
#include "block_energy12.h"  // generated where a C = 12 body is built
#define AOA_CAPTURE_C12 1
#endif
#if __has_include("buf_alloc12.h")
#include "buf_alloc12.h"  // generated where the pool's C = 12 bodies are built
#define AOA_CAPTURE_POOL 1
#endif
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

/// A block's message by its channel count: BlockEnergy at the design's 8, BlockEnergy12 at 12.
template <int C>
struct blk_msg;
// ... and the stages' link width (capture.blk_bits): the message one word at 12.
template <>
struct blk_msg<8> {
    typedef BlockEnergy type;
    static const int W = 512;
};
#ifdef AOA_CAPTURE_C12
template <>
struct blk_msg<12> {
    typedef BlockEnergy12 type;
    static const int W = 1024;
};
#endif

/// The next power of two at or above n: a bram_t2p window's depth.
constexpr int pow2ceil(int n) { return n <= 1 ? 1 : 2 * pow2ceil((n + 1) / 2); }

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

/// |x|^2 of one sample word as a balanced tree with registers between its levels: the same value as
/// word_energy (unsigned sums, exact at every level), for the two-words-a-cycle bodies (C = 12).
/// word_energy's adds, two chained straight off the squares' DSP outputs, were the capture's worst path
/// at 4 ns (plans/aoa_buffer_pool.md, *The capture's word energy at 4 ns*).  Here each antenna's
/// re^2 + im^2 (32 bits) is registered as it leaves the DSPs -- one add after a DSP in a cycle -- then
/// the 16 -> 8 -> 4 -> 2 -> 1 tree (33 to 36 bits) two levels a cycle from registers: l0, l2 and l4 bound
/// to fabric adds of one cycle's latency, l1 and l3 chained into the level after.  The sample loop's
/// iteration is one cycle longer than with word_energy (6 against 5, Vitis HLS 2025.1), so the block's
/// message and every C = 12 notification a cycle later (capture.END_CYCLES_C12, END_CYCLES_POOL_C12).
inline ap_uint<36> word_energy_tree(const cu::value_type x[NRX]) {
#pragma HLS INLINE
    ap_uint<32> l0[NRX];
#pragma HLS ARRAY_PARTITION variable=l0 complete dim=1
#pragma HLS BIND_OP variable=l0 op=add impl=fabric latency=1
    ap_uint<33> l1[NRX / 2];
#pragma HLS ARRAY_PARTITION variable=l1 complete dim=1
    ap_uint<34> l2[NRX / 4];
#pragma HLS ARRAY_PARTITION variable=l2 complete dim=1
#pragma HLS BIND_OP variable=l2 op=add impl=fabric latency=1
    ap_uint<35> l3[NRX / 8];
#pragma HLS ARRAY_PARTITION variable=l3 complete dim=1
    ap_uint<36> l4;
#pragma HLS BIND_OP variable=l4 op=add impl=fabric latency=1
    for (int k = 0; k < NRX; k++) {
#pragma HLS UNROLL
        const ap_int<32> re2 = x[k].re * x[k].re;
        const ap_int<32> im2 = x[k].im * x[k].im;
        l0[k] = (ap_uint<32>)((ap_uint<31>)re2 + (ap_uint<31>)im2);
    }
    for (int k = 0; k < NRX / 2; k++) {
#pragma HLS UNROLL
        l1[k] = (ap_uint<33>)l0[2 * k] + l0[2 * k + 1];
    }
    for (int k = 0; k < NRX / 4; k++) {
#pragma HLS UNROLL
        l2[k] = (ap_uint<34>)l1[2 * k] + l1[2 * k + 1];
    }
    for (int k = 0; k < NRX / 8; k++) {
#pragma HLS UNROLL
        l3[k] = (ap_uint<35>)l2[2 * k] + l2[2 * k + 1];
    }
    l4 = (ap_uint<36>)l3[0] + l3[1];
    return l4;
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
        // The header with the block's first word -- its enable taken from that word's TLAST (a block's
        // first word is not its last), a value only the read gives, so the store cannot be scheduled
        // before the read: with `i == 0` alone Vitis 2025.1 issued it a state earlier, and a firing
        // waiting for a block that had not come wrote that block's header.  (A test the compiler can
        // prove, `tl != tlast_early`, was folded away and moved nothing.)
        if (i == 0 && tl == streamutils::tlast_status::no_tlast) ring_hdr[n % R] = hw;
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
            // the header with the block's first word, its enable from that word's read (as samples_1b)
            if (t == 0 && tl == streamutils::tlast_status::no_tlast) ring_hdr[n % R] = hw;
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

/// A bank of the two-words-a-cycle ring: R slots of its C / NB channels, each B * 512 / BW words,
/// padded to a power of two.
template <int C, int B, int R, int NB, int BW>
struct ring2 {
    static const int CHW = B * WORD / BW;         // a channel's block in its bank
    static const int SLOTW = (C / NB) * CHW;      // a slot in a bank
    static const int MEMW = pow2ceil(R * SLOTW);  // the window's depth
};

/// The samples of block n, two words a cycle, into two 512-bit banks, and each channel's energy.
template <int C, int B, int R, typename TSamp>
void samples_2x512(hls::stream<TSamp>& s_samp, ap_uint<WORD> ring_hdr[R],
                   ap_uint<WORD> ring_b0[ring2<C, B, R, 2, WORD>::MEMW],
                   ap_uint<WORD> ring_b1[ring2<C, B, R, 2, WORD>::MEMW], ap_uint<32> n, energy_t acc[C]) {
    typedef ring2<C, B, R, 2, WORD> RL;
    static_assert(C % 2 == 0, "two channels a beat");
    const int NBEAT = C * B / 2, HALF = C / 2;    // beats a block; beats a sample
    const ap_uint<16> base = (n % R) * RL::SLOTW;
    const ap_uint<WORD> hw = header_word<WORD>(n);
samples:
    for (int i = 0; i < NBEAT; i++) {
#pragma HLS PIPELINE II=1
        cu::value_type x[2 * NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
        streamutils::tlast_status tl;
        cu::read_boundary_lane<2 * WORD>(s_samp, x, 2 * NRX, tl);
        // the header with the block's first word, its enable from that word's read (as samples_1b)
        if (i == 0 && tl == streamutils::tlast_status::no_tlast) ring_hdr[n % R] = hw;
        const int k = i % HALF, sm = i / HALF;    // channels 2k (bank 0) and 2k+1 (bank 1); the sample
        ap_uint<WORD> w0, w1;
        cu::write_array_lane<WORD>(&x[0], &w0, NRX);
        cu::write_array_lane<WORD>(&x[NRX], &w1, NRX);
        const ap_uint<16> a = base + k * RL::CHW + sm;   // the beat's one address in both banks
        ring_b0[a] = w0;
        ring_b1[a] = w1;
        acc[2 * k] += word_energy_tree(&x[0]);
        acc[2 * k + 1] += word_energy_tree(&x[NRX]);
    }
}

/// Bank BB of four 256-bit banks at beat t: half (t - BB / 2) mod 2 of the last word it received.
template <int BB, int NBEAT>
void bank_write2(ap_uint<256> ring[], int t, const ap_uint<16> base[4], const ap_uint<256> pk[4][2]) {
#pragma HLS INLINE
    const int h = (t - BB / 2) & 1;
    const int t0 = t - h;
    if (t0 >= 0 && t0 < NBEAT) ring[base[BB] + h] = pk[BB][h];
}

/// The samples of block n, two words a cycle, into four 256-bit banks, and each channel's energy.
template <int C, int B, int R, typename TSamp>
void samples_4x256(hls::stream<TSamp>& s_samp, ap_uint<256> ring_hdr[R],
                   ap_uint<256> ring_b0[ring2<C, B, R, 4, 256>::MEMW],
                   ap_uint<256> ring_b1[ring2<C, B, R, 4, 256>::MEMW],
                   ap_uint<256> ring_b2[ring2<C, B, R, 4, 256>::MEMW],
                   ap_uint<256> ring_b3[ring2<C, B, R, 4, 256>::MEMW], ap_uint<32> n, energy_t acc[C]) {
    typedef ring2<C, B, R, 4, 256> RL;
    static_assert(C % 4 == 0 && (C / 2) % 2 == 0, "a beat's channels to one bank pair, alternating");
    const int NBEAT = C * B / 2, HALF = C / 2;
    const int PB = cu::lane_capacity<256>();      // samples a bank word
    static_assert(cu::lane_capacity<256>() * 2 == NRX, "a sample word is two bank words");
    const ap_uint<16> slot_base = (n % R) * RL::SLOTW;
    const ap_uint<256> hw = header_word<256>(n);
    ap_uint<256> pk[4][2];                        // per bank, its last word as two bank words
#pragma HLS ARRAY_PARTITION variable=pk complete dim=0
    ap_uint<16> base[4];                          // per bank, that word's first address
#pragma HLS ARRAY_PARTITION variable=base complete dim=1
samples:
    for (int t = 0; t < NBEAT + 1; t++) {
#pragma HLS PIPELINE II=1
        if (t < NBEAT) {
            cu::value_type x[2 * NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
            streamutils::tlast_status tl;
            cu::read_boundary_lane<2 * WORD>(s_samp, x, 2 * NRX, tl);
            // the header with the block's first word, its enable from that word's read (as samples_1b)
            if (t == 0 && tl == streamutils::tlast_status::no_tlast) ring_hdr[n % R] = hw;
            const int k = t % HALF, sm = t / HALF;
            const int pr = t & 1;                 // the beat's bank pair: banks 2 pr and 2 pr + 1
            for (int c = 0; c < 2; c++) {         // channel 2k + c, to bank 2 pr + c
#pragma HLS UNROLL
                for (int b = 0; b < 4; b++) {
#pragma HLS UNROLL
                    if (b == 2 * pr + c) {
                        for (int h = 0; h < 2; h++) {
#pragma HLS UNROLL
                            cu::write_array_lane<256>(&x[c * NRX + h * PB], &pk[b][h], PB);
                        }
                        base[b] = slot_base + ((2 * k + c) / 4) * RL::CHW + 2 * sm;
                    }
                }
            }
            acc[2 * k] += word_energy_tree(&x[0]);
            acc[2 * k + 1] += word_energy_tree(&x[NRX]);
        }
        bank_write2<0, NBEAT>(ring_b0, t, base, pk);
        bank_write2<1, NBEAT>(ring_b1, t, base, pk);
        bank_write2<2, NBEAT>(ring_b2, t, base, pk);
        bank_write2<3, NBEAT>(ring_b3, t, base, pk);
    }
}

/// The sector gate (golden.sector_gate): with NSECT sectors of C / NSECT frequency channels (stream
/// j = s * NF + f), stream j may start an arrival only if its energy shifted left GSHIFT bits is at least
/// the largest of its frequency's sectors.  GSHIFT < 0: no gate (every stream may).  Constant indices
/// only -- a max of NSECT and a compare a stream, once a block.
template <int C, int NSECT, int GSHIFT>
void sector_gate(const energy_t acc[C], bool gate[C]) {
#pragma HLS INLINE
    static_assert(GSHIFT < 0 || C % NSECT == 0, "sectors of equal frequency channels");
    const int NF = C / NSECT;
    const int SH = GSHIFT < 0 ? 0 : GSHIFT;
frequencies:
    for (int f = 0; f < NF; f++) {
#pragma HLS UNROLL
        energy_t m = acc[f];
        for (int s = 1; s < NSECT; s++) {
#pragma HLS UNROLL
            if (acc[s * NF + f] > m) m = acc[s * NF + f];
        }
        for (int s = 0; s < NSECT; s++) {
#pragma HLS UNROLL
            gate[s * NF + f] = GSHIFT < 0 || (((ap_uint<64>)acc[s * NF + f]) << SH) >= (ap_uint<64>)m;
        }
    }
}

/// The end of block n: answers, thresholds, this block's bits, the notifications, the counters.
/// NSECT / GSHIFT: the sector gate of arrivals (sector_gate; GSHIFT < 0, the default, none).
template <int C, int R, int NCRED, int CU, int BW, int NSECT = 1, int GSHIFT = -1, typename TCfg,
          typename TState, typename TNotif, typename TCount>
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
    // the arrival bit gated by sector (all true without a gate): the bit catch-up keeps
    bool gate[C];
#pragma HLS ARRAY_PARTITION variable=gate complete dim=1
    sector_gate<C, NSECT, GSHIFT>(acc, gate);
bits:
    for (int j = 0; j < C; j++) {
        ehist[slot][j] = acc[j];
        below[slot][j] = acc[j] < departure;
        above[slot][j] = acc[j] >= arrival && gate[j];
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

/// A block's energies, as the sample task sends them.
template <int C>
typename blk_msg<C>::type block_message(ap_uint<32> n, const energy_t acc[C]) {
#pragma HLS INLINE
    typename blk_msg<C>::type m;
    m.block = n;
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        m.energy.data[j] = acc[j];
    }
    return m;
}

#ifdef AOA_CAPTURE_POOL
// ---- the buffer pool (plans/aoa_buffer_pool.md) ------------------------------------------------

/// The pool's allocation message by its channel count: BufAlloc12 at 12.
template <int C>
struct alloc_msg;
template <>
struct alloc_msg<12> {
    typedef BufAlloc12 type;
};

/// The pool's banks: the ring's memories (ring2's depth) as buffers of one channel's block each.
template <int C, int B, int R, int NB, int BW>
struct pool2 {
    static const int CHW = B * WORD / BW;                     // a buffer: one channel's block
    static const int MEMW = ring2<C, B, R, NB, BW>::MEMW;     // a bank, the ring's depth
};

/// The free lists, a bank each: NBUF buffers in all, BPB a bank, C / NB of each bank's always being
/// written, so FRESH = BPB - C / NB never used at reset and at most FRESH free at once (a queue of QN).
template <int C, int NB, int NBUF>
struct pool_lists {
    static const int BPB = NBUF / NB;
    static const int FRESH = BPB - C / NB;
    static const int QN = pow2ceil(FRESH);
    static_assert(NB > 0 && (NB & (NB - 1)) == 0 && C % NB == 0, "C channels over a power-of-two of banks");
    static_assert(FRESH >= 1, "a bank holds more buffers than its channels");
};

/// Each channel's buffer for this block: its own (j) at block 0, else the decide task's BufAlloc -- the
/// firing's first blocking read.
template <int C, typename TAlloc>
void pool_buffers(hls::stream<TAlloc>& s_alloc, ap_uint<32> n, ap_uint<8> buf[C]) {
#pragma HLS INLINE
    if (n == 0) {
        for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
            buf[j] = j;
        }
    } else {
        typename alloc_msg<C>::type a;
        streamutils::read_msg<MSG>(a, s_alloc);
        for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
            buf[j] = a.buf.data[j];
        }
    }
}

/// The samples of a block, two words a cycle, into the pool's two 512-bit banks: channel j's words into
/// its buffer buf[j] (bank j % 2), and each channel's energy.  The ring's loop, the address per channel.
template <int C, int B, int R, typename TSamp>
void samples_pool_2x512(hls::stream<TSamp>& s_samp, ap_uint<WORD> ring_b0[pool2<C, B, R, 2, WORD>::MEMW],
                        ap_uint<WORD> ring_b1[pool2<C, B, R, 2, WORD>::MEMW], const ap_uint<8> buf[C],
                        energy_t acc[C]) {
    typedef pool2<C, B, R, 2, WORD> PL;
    static_assert(C % 2 == 0, "two channels a beat");
    const int NBEAT = C * B / 2, HALF = C / 2;    // beats a block; beats a sample
    ap_uint<16> cb[C];                            // each channel's buffer's first word in its bank
#pragma HLS ARRAY_PARTITION variable=cb complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        cb[j] = (ap_uint<16>)((buf[j] >> 1) * PL::CHW);
    }
samples:
    for (int i = 0; i < NBEAT; i++) {
#pragma HLS PIPELINE II=1
        cu::value_type x[2 * NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
        streamutils::tlast_status tl;
        cu::read_boundary_lane<2 * WORD>(s_samp, x, 2 * NRX, tl);
        const int k = i % HALF, sm = i / HALF;    // channels 2k (bank 0) and 2k+1 (bank 1); the sample
        ap_uint<WORD> w0, w1;
        cu::write_array_lane<WORD>(&x[0], &w0, NRX);
        cu::write_array_lane<WORD>(&x[NRX], &w1, NRX);
        ring_b0[cb[2 * k] + sm] = w0;
        ring_b1[cb[2 * k + 1] + sm] = w1;
        acc[2 * k] += word_energy_tree(&x[0]);
        acc[2 * k + 1] += word_energy_tree(&x[NRX]);
    }
}

/// The samples of a block, two words a cycle, into the pool's four 256-bit banks: the ring's bank pairs
/// (samples_4x256), each word at its channel's buffer, and each channel's energy.
template <int C, int B, int R, typename TSamp>
void samples_pool_4x256(hls::stream<TSamp>& s_samp, ap_uint<256> ring_b0[pool2<C, B, R, 4, 256>::MEMW],
                        ap_uint<256> ring_b1[pool2<C, B, R, 4, 256>::MEMW],
                        ap_uint<256> ring_b2[pool2<C, B, R, 4, 256>::MEMW],
                        ap_uint<256> ring_b3[pool2<C, B, R, 4, 256>::MEMW], const ap_uint<8> buf[C],
                        energy_t acc[C]) {
    typedef pool2<C, B, R, 4, 256> PL;
    static_assert(C % 4 == 0 && (C / 2) % 2 == 0, "a beat's channels to one bank pair, alternating");
    const int NBEAT = C * B / 2, HALF = C / 2;
    const int PB = cu::lane_capacity<256>();      // samples a bank word
    static_assert(cu::lane_capacity<256>() * 2 == NRX, "a sample word is two bank words");
    ap_uint<16> cb[C];                            // each channel's buffer's first word in its bank
#pragma HLS ARRAY_PARTITION variable=cb complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        cb[j] = (ap_uint<16>)((buf[j] >> 2) * PL::CHW);
    }
    ap_uint<256> pk[4][2];                        // per bank, its last word as two bank words
#pragma HLS ARRAY_PARTITION variable=pk complete dim=0
    ap_uint<16> base[4];                          // per bank, that word's first address
#pragma HLS ARRAY_PARTITION variable=base complete dim=1
samples:
    for (int t = 0; t < NBEAT + 1; t++) {
#pragma HLS PIPELINE II=1
        if (t < NBEAT) {
            cu::value_type x[2 * NRX];
#pragma HLS ARRAY_PARTITION variable=x complete dim=1
            streamutils::tlast_status tl;
            cu::read_boundary_lane<2 * WORD>(s_samp, x, 2 * NRX, tl);
            const int k = t % HALF, sm = t / HALF;
            const int pr = t & 1;                 // the beat's bank pair: banks 2 pr and 2 pr + 1
            for (int c = 0; c < 2; c++) {         // channel 2k + c, in bank 2 pr + c = (2k + c) % 4
#pragma HLS UNROLL
                for (int b = 0; b < 4; b++) {
#pragma HLS UNROLL
                    if (b == 2 * pr + c) {
                        for (int h = 0; h < 2; h++) {
#pragma HLS UNROLL
                            cu::write_array_lane<256>(&x[c * NRX + h * PB], &pk[b][h], PB);
                        }
                        base[b] = cb[2 * k + c] + 2 * sm;
                    }
                }
            }
            acc[2 * k] += word_energy_tree(&x[0]);
            acc[2 * k + 1] += word_energy_tree(&x[NRX]);
        }
        bank_write2<0, NBEAT>(ring_b0, t, base, pk);
        bank_write2<1, NBEAT>(ring_b1, t, base, pk);
        bank_write2<2, NBEAT>(ring_b2, t, base, pk);
        bank_write2<3, NBEAT>(ring_b3, t, base, pk);
    }
}

/// The channel at place i of the order: departures 0..C-1 by channel, then arrivals round-robin from rr
/// (a compare and a subtract, not a remainder by C).
template <int C>
int pool_order(int i, ap_uint<8> rr) {
#pragma HLS INLINE
    if (i < C) return i;
    const int t = (int)rr + (i - C);
    return t >= C ? t - C : t;
}

/// The pool's end of block n.  NB banks, NBUF buffers; NSECT / GSHIFT: the sector gate of arrivals
/// (sector_gate; GSHIFT < 0, none).
template <int C, int NB, int NBUF, int BW, int NSECT, int GSHIFT, typename TCfg, typename TState,
          typename TNotif, typename TCount, typename TAlloc>
void end_of_block_pool(hls::stream<TCfg>& s_cfg, hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                       hls::stream<TCount>& m_count, hls::stream<TAlloc>& m_alloc, const energy_t acc[C],
                       ap_uint<32> n, ap_uint<2> state[C], ap_uint<8> cur[C], ap_uint<8> held[C],
                       ap_uint<8> fq[NB][pool_lists<C, NB, NBUF>::QN], ap_uint<8> nfresh[NB],
                       ap_uint<8> qh[NB], ap_uint<8> qc[NB], energy_t& arrival, energy_t& departure,
                       ap_uint<16>& next_tx, ap_uint<8>& rr, ap_uint<32>& c_blocks, ap_uint<32>& c_notified,
                       ap_uint<32>& c_dropped) {
    typedef pool_lists<C, NB, NBUF> FL;
    // 1. the controller's answers: each ends a channel's pending state and frees the buffer it held,
    //    to the tail of its bank's list (at most C: a channel holds one)
answers:
    for (int q = 0; q < C; q++) {
        if (s_state.empty()) break;
        StateMsg m;
        streamutils::read_msg<MSG>(m, s_state);
        const ap_uint<8> j = m.channel;
        if (j < C) {
            state[j] = (m.state == ChState::ACTIVE) ? ACTIVE : ABSENT;
            const int b = (int)j & (NB - 1);
            fq[b][(qh[b] + qc[b]) & (FL::QN - 1)] = held[j];
            qc[b]++;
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
    // ... and this block's crossings, by each channel's state (no catch-up: this block only)
    bool gate[C];
#pragma HLS ARRAY_PARTITION variable=gate complete dim=1
    sector_gate<C, NSECT, GSHIFT>(acc, gate);
    bool hit[C];
#pragma HLS ARRAY_PARTITION variable=hit complete dim=1
bits:
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        hit[j] = (state[j] == ACTIVE) ? (bool)(acc[j] < departure)
                                      : (state[j] == ABSENT && acc[j] >= arrival && gate[j]);
    }
    // 3. the allocation, decided before anything is sent: each channel to notify takes the head of its
    //    bank's list -- a never-used buffer while there is one, else the oldest freed -- or is dropped
    bool send[C];
    ap_uint<8> fill[C];                           // the buffer a notified channel just filled
#pragma HLS ARRAY_PARTITION variable=send complete dim=1
#pragma HLS ARRAY_PARTITION variable=fill complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        send[j] = false;
        fill[j] = cur[j];
    }
alloc:
    for (int i = 0; i < 2 * C; i++) {
#pragma HLS PIPELINE II=1
        const bool departures = i < C;
        const int j = pool_order<C>(i, rr);
        const bool want = hit[j] && (departures ? state[j] == ACTIVE : state[j] == ABSENT);
        if (want) {
            const int b = j & (NB - 1);
            if (nfresh[b] < FL::FRESH) {
                cur[j] = (ap_uint<8>)(C + b + NB * (int)nfresh[b]);
                nfresh[b]++;
                send[j] = true;
            } else if (qc[b] > 0) {
                cur[j] = fq[b][qh[b]];
                qh[b] = (qh[b] + 1) & (FL::QN - 1);
                qc[b]--;
                send[j] = true;
            } else {
                c_dropped++;                      // its state unchanged; its buffer written again
            }
        }
    }
    // 4. the next block's buffers, before its first word
    typename alloc_msg<C>::type al;
    al.block = n;
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        al.buf.data[j] = cur[j];
    }
    streamutils::write_msg<MSG>(al, m_alloc);
    // 5. the notifications, in the same order, each with the buffer its block is in
notify:
    for (int i = 0; i < 2 * C; i++) {
#pragma HLS PIPELINE II=1
        const bool departures = i < C;
        const int j = pool_order<C>(i, rr);
        if (send[j] && (departures ? state[j] == ACTIVE : state[j] == ABSENT)) {
            Notification m;
            m.tx_id = next_tx;
            m.block = n;
            m.channel = j;
            m.kind = departures ? Kind::DEPARTURE : Kind::ARRIVAL;
            m.slot = fill[j];
            m.energy = acc[j];
            streamutils::write_msg<MSG>(m, m_notif);
            next_tx++;
            state[j] = PENDING;
            held[j] = fill[j];
            c_notified++;
        }
    }
    rr = (rr == C - 1) ? (ap_uint<8>)0 : (ap_uint<8>)(rr + 1);
    // 6. the counters
    c_blocks++;
    Counters ct;
    ct.blocks = c_blocks;
    ct.notified = c_notified;
    ct.dropped = c_dropped;
    streamutils::write_msg<BW>(ct, m_count);
}
/// The head of bank b's free list into g: a never-used buffer while there is one, else the oldest freed;
/// false when the bank has none.
template <int C, int NB, int NBUF>
bool pool_pop(int b, ap_uint<8> fq[NB][pool_lists<C, NB, NBUF>::QN], ap_uint<8> nfresh[NB], ap_uint<8> qh[NB],
              ap_uint<8> qc[NB], ap_uint<8>& g) {
#pragma HLS INLINE
    typedef pool_lists<C, NB, NBUF> FL;
    if (nfresh[b] < FL::FRESH) {
        g = (ap_uint<8>)(C + b + NB * (int)nfresh[b]);
        nfresh[b]++;
        return true;
    }
    if (qc[b] > 0) {
        g = fq[b][qh[b]];
        qh[b] = (qh[b] + 1) & (FL::QN - 1);
        qc[b]--;
        return true;
    }
    return false;
}

/// The pool's end of block n with catch-up (end_of_block_pool's, and the holds).  Per channel besides:
/// hv (a block held), hbuf / hblk / he (its buffer, its index, its energy), karr (the pending job is a
/// search).  A pending channel is always one notified at an earlier block's end, so the hold's block is
/// always later than the job's.
template <int C, int NB, int NBUF, int BW, int NSECT, int GSHIFT, typename TCfg, typename TState,
          typename TNotif, typename TCount, typename TAlloc>
void end_of_block_pool_cu(hls::stream<TCfg>& s_cfg, hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                          hls::stream<TCount>& m_count, hls::stream<TAlloc>& m_alloc, const energy_t acc[C],
                          ap_uint<32> n, ap_uint<2> state[C], ap_uint<8> cur[C], ap_uint<8> held[C],
                          bool hv[C], ap_uint<8> hbuf[C], ap_uint<32> hblk[C], energy_t he[C], bool karr[C],
                          ap_uint<8> fq[NB][pool_lists<C, NB, NBUF>::QN], ap_uint<8> nfresh[NB],
                          ap_uint<8> qh[NB], ap_uint<8> qc[NB], energy_t& arrival, energy_t& departure,
                          ap_uint<16>& next_tx, ap_uint<8>& rr, ap_uint<32>& c_blocks, ap_uint<32>& c_notified,
                          ap_uint<32>& c_dropped) {
    typedef pool_lists<C, NB, NBUF> FL;
    bool ready[C];                                // a held block the answer made count: notified now
#pragma HLS ARRAY_PARTITION variable=ready complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        ready[j] = false;
    }
    // 1. the controller's answers: each frees the buffer its job held, then decides the held block --
    //    counting (its state the one the held block's bit watches for: notified below) or freed after it
answers:
    for (int q = 0; q < C; q++) {
        if (s_state.empty()) break;
        StateMsg m;
        streamutils::read_msg<MSG>(m, s_state);
        const ap_uint<8> j = m.channel;
        if (j < C) {
            const bool active = m.state == ChState::ACTIVE;
            state[j] = active ? ACTIVE : ABSENT;
            const int b = (int)j & (NB - 1);
            const ap_uint<8> t0 = (qh[b] + qc[b]) & (FL::QN - 1);
            fq[b][t0] = held[j];
            const bool counts = hv[j] && (active == karr[j]);
            const bool drop_hold = hv[j] && !counts;
            if (drop_hold) {
                fq[b][(t0 + 1) & (FL::QN - 1)] = hbuf[j];
                hv[j] = false;
            }
            ready[j] = counts;
            qc[b] += drop_hold ? 2 : 1;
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
    // ... and this block's crossings, by each channel's state; a held block that counts is a crossing
    bool gate[C];
#pragma HLS ARRAY_PARTITION variable=gate complete dim=1
    sector_gate<C, NSECT, GSHIFT>(acc, gate);
    bool hit[C];
    bool below[C], above[C];                      // this block's two bits
#pragma HLS ARRAY_PARTITION variable=hit complete dim=1
#pragma HLS ARRAY_PARTITION variable=below complete dim=1
#pragma HLS ARRAY_PARTITION variable=above complete dim=1
bits:
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        below[j] = acc[j] < departure;
        above[j] = acc[j] >= arrival && gate[j];
        hit[j] = ready[j] || ((state[j] == ACTIVE) ? below[j] : (state[j] == ABSENT && above[j]));
    }
    // 3. the allocation, decided before anything is sent: a held block that counts is notified from its
    //    own buffer; any other takes the head of its bank's list, or is dropped
    bool send[C];
    ap_uint<8> fill[C];                           // the buffer the notified block is in
    ap_uint<32> nblk[C];                          // ... its index
    energy_t neng[C];                             // ... its energy
#pragma HLS ARRAY_PARTITION variable=send complete dim=1
#pragma HLS ARRAY_PARTITION variable=fill complete dim=1
#pragma HLS ARRAY_PARTITION variable=nblk complete dim=1
#pragma HLS ARRAY_PARTITION variable=neng complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        send[j] = false;
        fill[j] = cur[j];
        nblk[j] = n;
        neng[j] = acc[j];
    }
alloc:
    for (int i = 0; i < 2 * C; i++) {
#pragma HLS PIPELINE II=1
        const bool departures = i < C;
        const int j = pool_order<C>(i, rr);
        const bool want = hit[j] && (departures ? state[j] == ACTIVE : state[j] == ABSENT);
        if (want) {
            if (ready[j]) {                       // caught up: the held block, from its buffer
                fill[j] = hbuf[j];
                nblk[j] = hblk[j];
                neng[j] = he[j];
                hv[j] = false;
                send[j] = true;
            } else {
                ap_uint<8> g;
                if (pool_pop<C, NB, NBUF>(j & (NB - 1), fq, nfresh, qh, qc, g)) {
                    cur[j] = g;
                    send[j] = true;
                } else {
                    c_dropped++;                  // its state unchanged; its buffer written again
                }
            }
        }
    }
    // 4. the holds: a channel pending since an earlier block, holding nothing, whose block crosses the
    //    threshold its job's likely outcome watches keeps that block's buffer and moves to a free one --
    //    after the notifications, so they come first; with none free the block is not held.  A channel
    //    caught up at this block's end (ready: notified for its held block, below, from that block's
    //    buffer) counts as pending with the new job's kind -- a search when it is notified as an arrival
    //    (its state still ABSENT here) -- so this block, after that job's and still in cur, may be held
    //    (plans/aoa_buffer_pool.md, *Why the pool with catch-up misses about 2%*)
holds:
    for (int j = 0; j < C; j++) {
#pragma HLS PIPELINE II=1
        const bool kind_arr = ready[j] ? state[j] == ABSENT : karr[j];
        if ((state[j] == PENDING || ready[j]) && !hv[j] && (kind_arr ? below[j] : above[j])) {
            ap_uint<8> g;
            if (pool_pop<C, NB, NBUF>(j & (NB - 1), fq, nfresh, qh, qc, g)) {
                hbuf[j] = cur[j];
                hblk[j] = n;
                he[j] = acc[j];
                hv[j] = true;
                cur[j] = g;
            }
        }
    }
    // 5. the next block's buffers, before its first word
    typename alloc_msg<C>::type al;
    al.block = n;
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        al.buf.data[j] = cur[j];
    }
    streamutils::write_msg<MSG>(al, m_alloc);
    // 6. the notifications, in the same order
notify:
    for (int i = 0; i < 2 * C; i++) {
#pragma HLS PIPELINE II=1
        const bool departures = i < C;
        const int j = pool_order<C>(i, rr);
        if (send[j] && (departures ? state[j] == ACTIVE : state[j] == ABSENT)) {
            Notification m;
            m.tx_id = next_tx;
            m.block = nblk[j];
            m.channel = j;
            m.kind = departures ? Kind::DEPARTURE : Kind::ARRIVAL;
            m.slot = fill[j];
            m.energy = neng[j];
            streamutils::write_msg<MSG>(m, m_notif);
            next_tx++;
            state[j] = PENDING;
            held[j] = fill[j];
            karr[j] = !departures;
            c_notified++;
        }
    }
    rr = (rr == C - 1) ? (ap_uint<8>)0 : (ap_uint<8>)(rr + 1);
    // 7. the counters
    c_blocks++;
    Counters ct;
    ct.blocks = c_blocks;
    ct.notified = c_notified;
    ct.dropped = c_dropped;
    streamutils::write_msg<BW>(ct, m_count);
}
#endif  // AOA_CAPTURE_POOL

}  // namespace aoa_capture

/// The sample task, one bank of 512 bits.
template <int C, int B, int R, typename TSamp, typename TBlk>
void aoa_capture_samples_1b_task(hls::stream<TSamp>& s_samp, ap_uint<512> ring_hdr[R],
                                 ap_uint<512> ring_b0[R * C * B], hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_1b<C, B, R>(s_samp, ring_hdr, ring_b0, block, acc);
    streamutils::write_msg<512>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The sample task, four banks of 128 bits.
template <int C, int B, int R, typename TSamp, typename TBlk>
void aoa_capture_samples_4b_task(hls::stream<TSamp>& s_samp, ap_uint<128> ring_hdr[R],
                                 ap_uint<128> ring_b0[R * C * B], ap_uint<128> ring_b1[R * C * B],
                                 ap_uint<128> ring_b2[R * C * B], ap_uint<128> ring_b3[R * C * B],
                                 hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_4b<C, B, R>(s_samp, ring_hdr, ring_b0, ring_b1, ring_b2, ring_b3, block, acc);
    streamutils::write_msg<512>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The sample task at two words a cycle, two banks of 512 bits (C = 12).
template <int C, int B, int R, typename TSamp, typename TBlk>
void aoa_capture_samples_2b_w2_task(hls::stream<TSamp>& s_samp, ap_uint<512> ring_hdr[R],
                                    ap_uint<512> ring_b0[aoa_capture::ring2<C, B, R, 2, 512>::MEMW],
                                    ap_uint<512> ring_b1[aoa_capture::ring2<C, B, R, 2, 512>::MEMW],
                                    hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_2x512<C, B, R>(s_samp, ring_hdr, ring_b0, ring_b1, block, acc);
    streamutils::write_msg<aoa_capture::blk_msg<C>::W>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The sample task at two words a cycle, four banks of 256 bits (C = 12).
template <int C, int B, int R, typename TSamp, typename TBlk>
void aoa_capture_samples_4b_w2_task(hls::stream<TSamp>& s_samp, ap_uint<256> ring_hdr[R],
                                    ap_uint<256> ring_b0[aoa_capture::ring2<C, B, R, 4, 256>::MEMW],
                                    ap_uint<256> ring_b1[aoa_capture::ring2<C, B, R, 4, 256>::MEMW],
                                    ap_uint<256> ring_b2[aoa_capture::ring2<C, B, R, 4, 256>::MEMW],
                                    ap_uint<256> ring_b3[aoa_capture::ring2<C, B, R, 4, 256>::MEMW],
                                    hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_4x256<C, B, R>(s_samp, ring_hdr, ring_b0, ring_b1, ring_b2, ring_b3, block, acc);
    streamutils::write_msg<aoa_capture::blk_msg<C>::W>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The decide stage's firing, inlined into its task: the end of each block, its BlockEnergy read first
/// (the firing's blocking read).  BW: the register bank's word.  NSECT / GSHIFT: the sector gate of
/// arrivals (sector_gate; GSHIFT < 0, none).
template <int C, int R, int NCRED, int CU, int BW, int NSECT, int GSHIFT, typename TBlk, typename TCfg,
          typename TState, typename TNotif, typename TCount>
void aoa_capture_decide_body(hls::stream<TBlk>& s_blk, hls::stream<TCfg>& s_cfg,
                             hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                             hls::stream<TCount>& m_count) {
#pragma HLS INLINE
    static ap_uint<2> state[C];
#pragma HLS ARRAY_PARTITION variable=state complete dim=1
#pragma HLS reset variable=state
    static ap_uint<32> blk_of[C];
#pragma HLS ARRAY_PARTITION variable=blk_of complete dim=1
#pragma HLS reset variable=blk_of
    static ap_uint<32> since[C];
#pragma HLS ARRAY_PARTITION variable=since complete dim=1
#pragma HLS reset variable=since
    static aoa_capture::energy_t ehist[R][C];
    static ap_uint<1> below[R][C];
#pragma HLS ARRAY_PARTITION variable=below complete dim=0
    static ap_uint<1> above[R][C];
#pragma HLS ARRAY_PARTITION variable=above complete dim=0
    static aoa_capture::energy_t arrival = ~aoa_capture::energy_t(0);
#pragma HLS reset variable=arrival
    static aoa_capture::energy_t departure = 0;
#pragma HLS reset variable=departure
    static ap_uint<8> outstanding = 0;
#pragma HLS reset variable=outstanding
    static ap_uint<16> next_tx = 0;
#pragma HLS reset variable=next_tx
    static ap_uint<8> rr = 0;
#pragma HLS reset variable=rr
    static ap_uint<32> c_blocks = 0, c_notified = 0, c_dropped = 0;
#pragma HLS reset variable=c_blocks
#pragma HLS reset variable=c_notified
#pragma HLS reset variable=c_dropped
    typename aoa_capture::blk_msg<C>::type blk;
    streamutils::read_msg<aoa_capture::blk_msg<C>::W>(blk, s_blk);
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        acc[j] = blk.energy.data[j];
    }
    aoa_capture::end_of_block<C, R, NCRED, CU, BW, NSECT, GSHIFT>(
        s_cfg, s_state, m_notif, m_count, acc, blk.block, state, blk_of, since, ehist, below, above,
        arrival, departure, outstanding, next_tx, rr, c_blocks, c_notified, c_dropped);
}

/// The decide task, no gate: every stream may start an arrival (the C = 8 design's).
template <int C, int R, int NCRED, int CU, int BW, typename TBlk, typename TCfg, typename TState,
          typename TNotif, typename TCount>
void aoa_capture_decide_task(hls::stream<TBlk>& s_blk, hls::stream<TCfg>& s_cfg,
                             hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                             hls::stream<TCount>& m_count) {
    aoa_capture_decide_body<C, R, NCRED, CU, BW, 1, -1>(s_blk, s_cfg, s_state, m_notif, m_count);
}

/// The decide task with the sector gate of arrivals (C = 12, the three-sector site: NSECT = 3, GSHIFT = 1).
template <int C, int R, int NCRED, int CU, int BW, int NSECT, int GSHIFT, typename TBlk, typename TCfg,
          typename TState, typename TNotif, typename TCount>
void aoa_capture_decide_g_task(hls::stream<TBlk>& s_blk, hls::stream<TCfg>& s_cfg,
                               hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                               hls::stream<TCount>& m_count) {
    aoa_capture_decide_body<C, R, NCRED, CU, BW, NSECT, GSHIFT>(s_blk, s_cfg, s_state, m_notif, m_count);
}

#ifdef AOA_CAPTURE_POOL
/// The pool's sample task at two words a cycle, two banks of 512 bits (C = 12).
template <int C, int B, int R, typename TSamp, typename TAlloc, typename TBlk>
void aoa_capture_samples_2b_w2_pool_task(hls::stream<TSamp>& s_samp, hls::stream<TAlloc>& s_alloc,
                                         ap_uint<512> ring_b0[aoa_capture::pool2<C, B, R, 2, 512>::MEMW],
                                         ap_uint<512> ring_b1[aoa_capture::pool2<C, B, R, 2, 512>::MEMW],
                                         hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    ap_uint<8> buf[C];
#pragma HLS ARRAY_PARTITION variable=buf complete dim=1
    aoa_capture::pool_buffers<C>(s_alloc, block, buf);
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_pool_2x512<C, B, R>(s_samp, ring_b0, ring_b1, buf, acc);
    streamutils::write_msg<aoa_capture::blk_msg<C>::W>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The pool's sample task at two words a cycle, four banks of 256 bits (C = 12).
template <int C, int B, int R, typename TSamp, typename TAlloc, typename TBlk>
void aoa_capture_samples_4b_w2_pool_task(hls::stream<TSamp>& s_samp, hls::stream<TAlloc>& s_alloc,
                                         ap_uint<256> ring_b0[aoa_capture::pool2<C, B, R, 4, 256>::MEMW],
                                         ap_uint<256> ring_b1[aoa_capture::pool2<C, B, R, 4, 256>::MEMW],
                                         ap_uint<256> ring_b2[aoa_capture::pool2<C, B, R, 4, 256>::MEMW],
                                         ap_uint<256> ring_b3[aoa_capture::pool2<C, B, R, 4, 256>::MEMW],
                                         hls::stream<TBlk>& m_blk) {
    static ap_uint<32> block = 0;
#pragma HLS reset variable=block
    ap_uint<8> buf[C];
#pragma HLS ARRAY_PARTITION variable=buf complete dim=1
    aoa_capture::pool_buffers<C>(s_alloc, block, buf);
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) acc[j] = 0;
    aoa_capture::samples_pool_4x256<C, B, R>(s_samp, ring_b0, ring_b1, ring_b2, ring_b3, buf, acc);
    streamutils::write_msg<aoa_capture::blk_msg<C>::W>(aoa_capture::block_message<C>(block, acc), m_blk);
    block++;
}

/// The pool's decide task: the end of each block, its BlockEnergy read first (the firing's blocking
/// read).  NB banks, NBUF buffers in all (PoolLayout.n_bufs), BW the register bank's word; NSECT / GSHIFT
/// the sector gate of arrivals (GSHIFT < 0: none).
template <int C, int NB, int NBUF, int BW, int NSECT, int GSHIFT, typename TBlk, typename TCfg,
          typename TState, typename TNotif, typename TCount, typename TAlloc>
void aoa_capture_decide_pool_task(hls::stream<TBlk>& s_blk, hls::stream<TCfg>& s_cfg,
                                  hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                                  hls::stream<TCount>& m_count, hls::stream<TAlloc>& m_alloc) {
    typedef aoa_capture::pool_lists<C, NB, NBUF> FL;
    static ap_uint<2> state[C];
#pragma HLS ARRAY_PARTITION variable=state complete dim=1
#pragma HLS reset variable=state
    static ap_uint<8> cur[C];                     // each channel's buffer being written
#pragma HLS ARRAY_PARTITION variable=cur complete dim=1
    static ap_uint<8> held[C];                    // the buffer a pending channel holds (read only then)
#pragma HLS ARRAY_PARTITION variable=held complete dim=1
    static bool started = false;                  // cur set to each channel's own buffer
#pragma HLS reset variable=started
    static ap_uint<8> fq[NB][FL::QN];             // a bank's freed buffers, oldest at qh
#pragma HLS ARRAY_PARTITION variable=fq complete dim=1
    static ap_uint<8> nfresh[NB];                 // a bank's never-used buffers handed out
#pragma HLS ARRAY_PARTITION variable=nfresh complete dim=1
#pragma HLS reset variable=nfresh
    static ap_uint<8> qh[NB];
#pragma HLS ARRAY_PARTITION variable=qh complete dim=1
#pragma HLS reset variable=qh
    static ap_uint<8> qc[NB];
#pragma HLS ARRAY_PARTITION variable=qc complete dim=1
#pragma HLS reset variable=qc
    static aoa_capture::energy_t arrival = ~aoa_capture::energy_t(0);
#pragma HLS reset variable=arrival
    static aoa_capture::energy_t departure = 0;
#pragma HLS reset variable=departure
    static ap_uint<16> next_tx = 0;
#pragma HLS reset variable=next_tx
    static ap_uint<8> rr = 0;
#pragma HLS reset variable=rr
    static ap_uint<32> c_blocks = 0, c_notified = 0, c_dropped = 0;
#pragma HLS reset variable=c_blocks
#pragma HLS reset variable=c_notified
#pragma HLS reset variable=c_dropped
    typename aoa_capture::blk_msg<C>::type blk;
    streamutils::read_msg<aoa_capture::blk_msg<C>::W>(blk, s_blk);
    if (!started) {
        for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
            cur[j] = j;
        }
        started = true;
    }
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        acc[j] = blk.energy.data[j];
    }
    aoa_capture::end_of_block_pool<C, NB, NBUF, BW, NSECT, GSHIFT>(
        s_cfg, s_state, m_notif, m_count, m_alloc, acc, blk.block, state, cur, held, fq, nfresh, qh, qc,
        arrival, departure, next_tx, rr, c_blocks, c_notified, c_dropped);
}

/// The pool's decide task with catch-up (end_of_block_pool_cu): the task without it, and the holds' state.
/// Its free lists are registers (two pushes an answer: the job's buffer, then a held one freed).
template <int C, int NB, int NBUF, int BW, int NSECT, int GSHIFT, typename TBlk, typename TCfg,
          typename TState, typename TNotif, typename TCount, typename TAlloc>
void aoa_capture_decide_pool_cu_task(hls::stream<TBlk>& s_blk, hls::stream<TCfg>& s_cfg,
                                     hls::stream<TState>& s_state, hls::stream<TNotif>& m_notif,
                                     hls::stream<TCount>& m_count, hls::stream<TAlloc>& m_alloc) {
    typedef aoa_capture::pool_lists<C, NB, NBUF> FL;
    static ap_uint<2> state[C];
#pragma HLS ARRAY_PARTITION variable=state complete dim=1
#pragma HLS reset variable=state
    static ap_uint<8> cur[C];                     // each channel's buffer being written
#pragma HLS ARRAY_PARTITION variable=cur complete dim=1
    static ap_uint<8> held[C];                    // the buffer a pending channel's job holds
#pragma HLS ARRAY_PARTITION variable=held complete dim=1
    static bool hv[C];                            // a block held while pending (catch-up)
#pragma HLS ARRAY_PARTITION variable=hv complete dim=1
#pragma HLS reset variable=hv
    static ap_uint<8> hbuf[C];                    // ... its buffer, index and energy (read only while held)
#pragma HLS ARRAY_PARTITION variable=hbuf complete dim=1
    static ap_uint<32> hblk[C];
#pragma HLS ARRAY_PARTITION variable=hblk complete dim=1
    static aoa_capture::energy_t he[C];
#pragma HLS ARRAY_PARTITION variable=he complete dim=1
    static bool karr[C];                          // the pending job is a search (read only while pending)
#pragma HLS ARRAY_PARTITION variable=karr complete dim=1
    static bool started = false;                  // cur set to each channel's own buffer
#pragma HLS reset variable=started
    static ap_uint<8> fq[NB][FL::QN];             // a bank's freed buffers, oldest at qh
#pragma HLS ARRAY_PARTITION variable=fq complete dim=0
    static ap_uint<8> nfresh[NB];                 // a bank's never-used buffers handed out
#pragma HLS ARRAY_PARTITION variable=nfresh complete dim=1
#pragma HLS reset variable=nfresh
    static ap_uint<8> qh[NB];
#pragma HLS ARRAY_PARTITION variable=qh complete dim=1
#pragma HLS reset variable=qh
    static ap_uint<8> qc[NB];
#pragma HLS ARRAY_PARTITION variable=qc complete dim=1
#pragma HLS reset variable=qc
    static aoa_capture::energy_t arrival = ~aoa_capture::energy_t(0);
#pragma HLS reset variable=arrival
    static aoa_capture::energy_t departure = 0;
#pragma HLS reset variable=departure
    static ap_uint<16> next_tx = 0;
#pragma HLS reset variable=next_tx
    static ap_uint<8> rr = 0;
#pragma HLS reset variable=rr
    static ap_uint<32> c_blocks = 0, c_notified = 0, c_dropped = 0;
#pragma HLS reset variable=c_blocks
#pragma HLS reset variable=c_notified
#pragma HLS reset variable=c_dropped
    typename aoa_capture::blk_msg<C>::type blk;
    streamutils::read_msg<aoa_capture::blk_msg<C>::W>(blk, s_blk);
    if (!started) {
        for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
            cur[j] = j;
        }
        started = true;
    }
    aoa_capture::energy_t acc[C];
#pragma HLS ARRAY_PARTITION variable=acc complete dim=1
    for (int j = 0; j < C; j++) {
#pragma HLS UNROLL
        acc[j] = blk.energy.data[j];
    }
    aoa_capture::end_of_block_pool_cu<C, NB, NBUF, BW, NSECT, GSHIFT>(
        s_cfg, s_state, m_notif, m_count, m_alloc, acc, blk.block, state, cur, held, hv, hbuf, hblk, he, karr,
        fq, nfresh, qh, qc, arrival, departure, next_tx, rr, c_blocks, c_notified, c_dropped);
}
#endif  // AOA_CAPTURE_POOL

#endif  // AOA_CAPTURE_TASK_H
