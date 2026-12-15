#ifndef WAVEFLOW_STREAMS_STREAM_PASS_TASK_H
#define WAVEFLOW_STREAMS_STREAM_PASS_TASK_H
// stream_pass_task.h -- StreamPass's hls::task bodies (waveflow/streams/passthru.py), framework.
//
// A FREE-RUNNING ELEMENT STAGE: one while(1) loop at II=1 that copies a word, TLAST included, whenever
// one is waiting (docs/guide/vectorization/hls/loop_optimization.md).  A word a cycle in either direction:
// a word per firing, unpipelined, took two cycles a word into a top's AXI-Stream port.  Nothing is decided.  Two bodies, one per kind of port:
//
//   stream_pass_task<W, K, TI, TO> framed ports -- TI / TO each streamutils::axi4s_word<W> at a top's port,
//                                 streamutils::framed_word<W> on an internal FIFO (the generator supplies
//                                 them: KernelTask.framed);
//   stream_pass_raw_task<W, K>     plain word streams, ap_uint<W>, framed by count (no TLAST).
//
// K is the copy (waveflow.build.hls_copies): nothing in the body, but each K is its own function, so two
// passes of one width and one pair of port types in a top are two RTL instances the trace manifest can
// name (stream_pass_task_<W>_<K>_..._U0), not _U0 / _U1.  Always given: in the framed body the
// port types follow it.
//
// Its use: a calibration shell (waveflow.hw.shell) puts one on every port of the module being calibrated,
// so the module's ports are internal FIFOs, as they are inside the composite it is used in.
#include "hls_stream.h"
#include <ap_int.h>
#include "streamutils_hls.h"

template <int W, int K, typename TI, typename TO>
static void stream_pass_task(hls::stream<TI>& s_in, hls::stream<TO>& m_out) {
    while (1) {
#pragma HLS PIPELINE II=1
        if (!s_in.empty()) {
            bool last;
            const ap_uint<W> x = streamutils::read_boundary_word<TI, W>(s_in, last);
            streamutils::write_boundary_word<TO, W>(m_out, x, last);
        }
    }
}

template <int W, int K>
static void stream_pass_raw_task(hls::stream<ap_uint<W> >& s_in, hls::stream<ap_uint<W> >& m_out) {
    while (1) {
#pragma HLS PIPELINE II=1
        if (!s_in.empty()) m_out.write(s_in.read());
    }
}

#endif  // WAVEFLOW_STREAMS_STREAM_PASS_TASK_H
