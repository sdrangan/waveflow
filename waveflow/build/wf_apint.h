// wf_apint.h -- the widest ap_int a flow may build, set in one place.
//
// The RTL systolic array's words pass ap_int's default limit of 1,024 bits (AP_INT_MAX_W): the group word is
// L lanes of the exact sums, 1,088 bits at 16 x 16 with 12-bit operands, 2,176 at 32 x 32 (plans/
// systolic_core_v2.md).  ap_common.h fixes the limit at its first inclusion, so this header must come
// before the first <ap_int.h> / <ap_fixed.h> of a translation unit: the generated top includes it first
// (its prelude, ahead of hls_task.h; SystolicEngine at Pmax 1 names it), and so do C simulation's
// testbenches and the array's C++-model test (waveflow/linalg/array_gate.py).  Too late, it stops the
// compile here rather than at the first wide word.
#ifndef WF_APINT_H
#define WF_APINT_H

#ifdef __AP_COMMON_H__
#error "wf_apint.h must come before the first <ap_int.h> or <ap_fixed.h>: ap_int's width limit is fixed by then"
#endif

#ifndef AP_INT_MAX_W
#define AP_INT_MAX_W 4096
#elif AP_INT_MAX_W < 4096
#error "wf_apint.h: AP_INT_MAX_W is set below the 4,096 bits the systolic array's words may need"
#endif

#endif  // WF_APINT_H
