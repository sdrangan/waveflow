#ifndef WAVEFLOW_DSP_NCO_NCO_SINCOS_TASK_H
#define WAVEFLOW_DSP_NCO_NCO_SINCOS_TASK_H
// nco_sincos_task.h -- SinCos's hls::task body (waveflow/dsp/nco/hw.py), framework: the twin of
// SinCos.run_iter.
//
// A FREE-RUNNING ELEMENT STAGE (docs/guide/vectorization/hls/loop_optimization.md): one while(1) loop at
// II=1 -- a word of S angles in, a word of S (cos, sin) out, TLAST passed through.  No message, no state:
// the framing travels with the words, so each burst of angles gives one burst of results.  The
// arithmetic is wf_nco::sincos, S copies unrolled.
//
// Template parameters: C the configuration (waveflow.dsp.nco.hls.render_cfg), WI / WO the input and
// output word widths, then each port's word type (KernelTask.framed).
#include "hls_stream.h"
#include <ap_int.h>
#include "streamutils_hls.h"
#include "wf_nco.h"

template <class C, int WI, int WO, typename TI, typename TO>
static void nco_sincos_task(hls::stream<TI>& s_in, hls::stream<TO>& m_out) {
    while (1) {
#pragma HLS PIPELINE II=1
        if (!s_in.empty()) {
            typename C::angle_t a[C::S];
            typename C::out_cx_t y[C::S];
#pragma HLS ARRAY_PARTITION variable=a complete dim=1
#pragma HLS ARRAY_PARTITION variable=y complete dim=1
            streamutils::tlast_status tl = streamutils::tlast_status::no_tlast;
            C::template read_angles<WI>(s_in, a, C::S, tl);
            for (int k = 0; k < C::S; ++k) {
#pragma HLS UNROLL
                typename C::tone_req_t c, s;
                wf_nco::sincos<C>(a[k], c, s);
                const typename C::out_t oc = c, os = s;
                y[k] = typename C::out_cx_t(oc, os);
            }
            C::template write_out<WO>(y, m_out, tl != streamutils::tlast_status::no_tlast, C::S);
        }
    }
}

#endif  // WAVEFLOW_DSP_NCO_NCO_SINCOS_TASK_H
