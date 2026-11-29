#ifndef AOA_SEARCH_STANDIN_TASK_H
#define AOA_SEARCH_STANDIN_TASK_H
// aoa_search_standin_task.h -- the systolic unit's stand-in at RTL (plans/aoa_devices_rtl.md, Part E):
// the RTL twin of SearchUnit's timing, its result the golden's.  One ArrivalJob a firing, as the unit:
// one MRCmd for the channel's block, its words taken a cycle each (and dropped: the search is not
// computed here), then the slot's header (a 1-word MRCmd, issued after the block's last word); the
// result COMPUTE cycles after the block's last word, or when the header has come if later -- the pysim
// unit's `t_read + compute_cycles`, `systolic_cycles(16, 256, 256, A, lanes)` -- from the scenario's
// table of the golden's (ell, p) by block and channel (aoa_search_table.h, generated); LATE when the
// header names another block.  Its reads load the crossbar as the real unit's would.
#include <ap_int.h>
#include <hls_stream.h>

#include "arrival_job.h"
#include "arrival_result.h"
#include "m_r_cmd.h"
#include "slot_header.h"
#include "streamutils_hls.h"
#include "aoa_search_table.h"

// TAB: the scenario's table type (aoa_search_table.h): BLOCKS, and ELL / P by block * C + channel.
template <int NRX, int B, int C, int NB, int BW, unsigned long long BASE, unsigned long long STRIDE,
          unsigned long long HDR, int COMPUTE, typename TAB, typename TJob, typename TRes>
void aoa_search_standin_task(hls::stream<TJob>& s_job, hls::stream<TRes>& m_res,
                             hls::stream<ap_uint<BW> >& m_rcmd, hls::stream<ap_uint<BW> >& s_data) {
    const int PF = BW / 32;                         // complex int16 a lane
    const int NW = B * NRX / PF;
    const int SLOT_W = (C / NB) * NW;

    ArrivalJob job;
    streamutils::read_msg<128>(job, s_job);
    const int ch = (int)job.channel;
    MRCmd rd;
    rd.addr = BASE + (unsigned long long)(ch % NB) * STRIDE + (int)job.slot * SLOT_W + (ch / NB) * NW;
    rd.len = NW;
    rd.write_stream<BW>(m_rcmd);
WAIT_BLOCK: while (s_data.empty()) {
    }
DATA: for (int i = 0; i < NW; ++i) {
#pragma HLS PIPELINE II=1
        (void)s_data.read();
    }
    MRCmd hr;
    hr.addr = HDR + job.slot;
    hr.len = 1;
    hr.write_stream<BW>(m_rcmd);
    // The compute's cycles from the block's last word, and the header in that time (or after).
    SlotHeader h;
    bool got = false;
    int c = 0;
COMPUTE_WAIT: while (c < COMPUTE || !got) {
#pragma HLS PIPELINE II=1
        if (!got && !s_data.empty()) {
            h.read_stream<BW>(s_data);
            got = true;
        }
        ++c;
    }
    ArrivalResult r;
    r.kind = Kind::ARRIVAL;
    r.tx_id = job.tx_id;
    const int e = ((int)job.block % TAB::BLOCKS) * C + ch;
    if (h.block == job.block && (int)job.block < TAB::BLOCKS) {
        r.status = ReadStatus::OK;
        r.ell = TAB::ELL[e];
        r.p = TAB::P[e];
    } else {
        r.status = ReadStatus::LATE;
        r.ell = 0;
        r.p = 0;
    }
    streamutils::write_msg<128>(r, m_res);
}

#endif  // AOA_SEARCH_STANDIN_TASK_H
