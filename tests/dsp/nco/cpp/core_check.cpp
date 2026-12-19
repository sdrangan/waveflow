// core_check.cpp -- drives the NCO core's C++ (waveflow/dsp/nco/src/wf_nco.h) on vectors from stdin, for
// tests/dsp/nco/test_hls_core.py, which compares every output with the Python model bit for bit.
// Compiled with -DCFG=<struct> -DCFG_HEADER="<struct>.h" (waveflow.dsp.nco.hls.render_cfg).
#include <cstdio>
#include <cstdint>
#include CFG_HEADER
#include "wf_nco.h"
// stdin: "s <angle>" -> cos sin bits ; "r <angle> <re> <im>" -> rotated re im bits
int main() {
    char op; unsigned long long a; long long re, im;
    while (scanf(" %c %llu", &op, &a) == 2) {
        typename CFG::angle_t ang; ang.range() = a;
        if (op == 's') {
            typename CFG::tone_req_t c, s; wf_nco::sincos<CFG>(ang, c, s);
            printf("%llu %llu\n", (unsigned long long)c.range().to_uint64(), (unsigned long long)s.range().to_uint64());
        } else {
            scanf("%lld %lld", &re, &im);
            typename CFG::data_t xr, xi; xr.range() = re; xi.range() = im;
            auto y = wf_nco::rotate<CFG>(typename CFG::data_cx_t(xr, xi), ang);
            printf("%llu %llu\n", (unsigned long long)y.real().range().to_uint64(), (unsigned long long)y.imag().range().to_uint64());
        }
    }
}
