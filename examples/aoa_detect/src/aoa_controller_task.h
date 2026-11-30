#ifndef AOA_CONTROLLER_TASK_H
#define AOA_CONTROLLER_TASK_H
// aoa_controller_task.h -- the controller's body (examples/aoa_detect/controller.py, Controller;
// plans/aoa_devices_rtl.md, Part C): one message handled a firing, the pysim model's order --
//
//     an ArrivalResult, else a DepartureResult, else a Notification   (empty() tests, in that order)
//
// * a notification: its channel, block and kind into the pending table at its tx_id's low bits, then
//   its job to the pool (an arrival: the slot and block; a departure: the channel's tracked direction);
// * a result: its pending entry; LATE decides nothing; an arrival detects when p >= tau_p[ell] (the
//   channel ACTIVE, tracking ell, a ResultMsg), a departure declares when pb < tau_pb[track] (ABSENT, a
//   ResultMsg); then the StateMsg answering the notification -- always, with the channel's state.
//
// A firing that finds nothing returns at once (the task runtime fires it again): it begins with no
// blocking read, and nothing is written or changed until a message is read, so a firing during reset
// advances nothing (waveflow-kernel-hls, rule 5).  The thresholds are the golden's tables (ceil),
// generated into aoa_thresh.h.  The channel table is registers, cleared on reset; the pending table a
// memory, every entry written by its notification before its result can read it.
#include <ap_int.h>
#include <hls_stream.h>

#include "aoa_thresh.h"
#include "arrival_job.h"
#include "arrival_result.h"
#include "departure_job.h"
#include "departure_result.h"
#include "notification.h"
#include "result_msg.h"
#include "state_msg.h"
#include "streamutils_hls.h"

/// A channel's index into the C-entry tables: the channel itself -- every channel the capture sends is
/// below C (pysim indexes with it as is).  At a power of two the wrap `% C` (a mask, as the body always
/// had); otherwise a clamp, a compare: at C = 12 `% C` was a 12-cycle sequential remainder, the firing
/// 2-17 cycles against 2-4 (Vitis HLS 2025.1, plans/aoa_site_c12_rtl.md, Part B).
template <int C>
inline int chan_idx(ap_uint<8> j) {
#pragma HLS INLINE
    return ((C & (C - 1)) == 0) ? (int)j % C : ((int)j < C ? (int)j : C - 1);
}

// C channels; NPEND pending entries (a power of two: a tx_id's low bits).
template <int C, int NPEND, typename TN, typename TS, typename TAJ, typename TDJ, typename TAR,
          typename TDR, typename TR>
void aoa_controller_task(hls::stream<TN>& s_notif, hls::stream<TS>& m_state, hls::stream<TAJ>& m_ajob,
                         hls::stream<TDJ>& m_djob, hls::stream<TAR>& s_ares, hls::stream<TDR>& s_dres,
                         hls::stream<TR>& m_result) {
    static ap_uint<1> active[C];
    static ap_uint<16> track[C];
#pragma HLS ARRAY_PARTITION variable=active complete dim=1
#pragma HLS ARRAY_PARTITION variable=track complete dim=1
#pragma HLS reset variable=active
#pragma HLS reset variable=track
    static ap_uint<8> pend_ch[NPEND];
    static ap_uint<32> pend_blk[NPEND];

    const bool ares = !s_ares.empty();
    const bool dres = !ares && !s_dres.empty();
    if (ares || dres) {
        ap_uint<16> tx;
        ReadStatus st = ReadStatus::OK;
        ap_uint<16> ell = 0;
        ap_int<24> p = 0;
        if (ares) {
            ArrivalResult r;
            streamutils::read_msg<128>(r, s_ares);
            tx = r.tx_id;
            st = r.status;
            ell = r.ell;
            p = r.p;
        } else {
            DepartureResult r;
            streamutils::read_msg<128>(r, s_dres);
            tx = r.tx_id;
            st = r.status;
            p = r.pb;
        }
        const int e = (int)(tx % NPEND);
        const ap_uint<8> j = pend_ch[e];
        const ap_uint<32> n = pend_blk[e];
        const int jj = chan_idx<C>(j);
        if (st == ReadStatus::OK) {
            if (ares) {
                if (p >= AOA_TAU_P[ell]) {                                   // a.4
                    active[jj] = 1;
                    track[jj] = ell;
                    ResultMsg m;
                    m.channel = j;
                    m.block = n;
                    m.kind = Kind::ARRIVAL;
                    m.ell = ell;
                    m.p = p;
                    streamutils::write_msg<128>(m, m_result);
                }
            } else {
                const ap_uint<16> t = track[jj];
                if (p < AOA_TAU_PB[t]) {                                     // b.2
                    active[jj] = 0;
                    track[jj] = 0xFFFF;
                    ResultMsg m;
                    m.channel = j;
                    m.block = n;
                    m.kind = Kind::DEPARTURE;
                    m.ell = t;
                    m.p = 0;
                    streamutils::write_msg<128>(m, m_result);
                }
            }
        }
        StateMsg s;
        s.tx_id = tx;
        s.channel = j;
        s.state = active[jj] ? ChState::ACTIVE : ChState::ABSENT;
        streamutils::write_msg<128>(s, m_state);
    } else if (!s_notif.empty()) {
        Notification m;
        streamutils::read_msg<128>(m, s_notif);
        const int e = (int)(m.tx_id % NPEND);
        pend_ch[e] = m.channel;
        pend_blk[e] = m.block;
        if (m.kind == Kind::ARRIVAL) {
            ArrivalJob a;
            a.tx_id = m.tx_id;
            a.channel = m.channel;
            a.slot = m.slot;
            a.block = m.block;
            streamutils::write_msg<128>(a, m_ajob);
        } else {
            DepartureJob d;
            d.tx_id = m.tx_id;
            d.channel = m.channel;
            d.slot = m.slot;
            d.block = m.block;
            d.ell = track[chan_idx<C>(m.channel)];
            streamutils::write_msg<128>(d, m_djob);
        }
    }
}

#endif  // AOA_CONTROLLER_TASK_H
