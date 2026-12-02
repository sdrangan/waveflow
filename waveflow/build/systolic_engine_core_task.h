// systolic_engine_core_task.h -- the systolic engine's core: a streaming systolic array, continuous
// across panels, outputs and jobs; and the collector that turns its output into C blocks.
//
// systolic_engine_core_task: one firing is one job (EngineJob): per output, per panel, it holds the X
// block (A, or A^T for MUL_AH) and the B block and sweeps them in place -- no copy: the blocks are
// banked as the array reads them (X a bank per row, B a bank per array column).  keep_a is the A
// loader's: it repeats its one A per output, so the core takes an X block per panel either way (one
// call site of the array).
//
// The array has R x C complex processing elements, output-stationary.  Tiles follow each other every
// P = max(kp, R C / L, L) steps (a tile shorter than P is padded with zero steps, which add nothing):
// at tile step kk the edges read X[i][kk] for every row i and B[kk][j] for every column j at once, and
// delay lines hand row i its value i steps later and column j its value j steps later, so element
// (i, j) meets X[i][kk] and B[kk][j] at one step and a panel's reads all fall in its own T P steps.  A
// "first" flag rides with the X input: when it reaches an element, the element latches its sum into a
// shadow register and starts the next tile at once -- from zero on an output's first panel, from its
// partial sum (the accumulator store) on the others.
//
// Continuous (plans/systolic_characterization.md, "continuous panels"): within a job, the array, the
// delay lines and the drain carry over from panel to panel and output to output, so the next tile
// starts the step after this one ends, and tile g drains while tile g + 1 runs: group (i, cg) at
// L + n steps after tile g + 1 starts, n = i + cg L its diagonal (distinct while R <= L) -- into the
// accumulator store on all panels but an output's last, and on the last rounded once to c_t onto c_out
// (for MUL_AH, conj(B) as B enters, in ba_t, and the exact imaginary sum negated before the rounding;
// GRAM, MUL_AH with B = A, the same).  With GID (SystolicEngine.c_gram), GRAM rounds to its own
// register cg_t -- c_t's width, its own binary point -- whose bits go on as c_t's: one engine for a
// product and a Gram matrix that round at two places.  GID 0 (the default): today's core.
// One tile (T = 1): the next panel's tile is the same tile, so the elements keep accumulating -- no
// latch into the store, no read back.  Two waits remain: a gap before a panel whose tiles read partial
// sums written too recently (T = 2, 3 at the centre), and an empty tile at the end of each job that runs
// its last tile out (L + G steps).  (Carrying the state from job to job as `static` registers made
// Vitis 2025.1 csynth run out of memory -- 6.7 GB against 0.4 -- so each firing starts the array clean.)
//
// The scaling options (SystolicEngine.core_options; plans/aoa_devices_rtl.md, "the engine's timing
// against the array's size"), a bit each of OPT, all off by default -- OPT 0 is the core above, and an
// engine without options names neither GID nor OPT:
//   NOSTORE (1): at PMAX 1 an output is one panel, so the accumulator store is never written or read:
//     it is not built, and no element has an S_STORE path.
//   SDRAIN (2): the systolic drain.  The drained tile's destination (and index) ride with the flag; a
//     group is due the step after the flag leaves its last element -- when the central drain reads it --
//     and goes to the store from its own row, or into the row's hold register.  Row i's word enters the
//     output bus (a register a row, moving down) i steps later and leaves the bottom row R steps after
//     the central drain's time, one a step, in its order: no central mux, no counter fanned out to the
//     array.  The job's run-out is R steps longer.
//   FREERUN (4): no global stall.  The step loop is a free-running pipeline (PIPELINE style=frp: the
//     stall gone from every register's enable -- Vitis puts a FIFO at c_out instead), and a firing
//     zeroes only the control (the flags and what rides with them, the drain's state): a data value
//     before its element's first flag never reaches C, so no clear is fanned out to the array.
// systolic_engine_collect_task: one job per firing; per output, the m n / L groups off c_in in the
// core's drain order (row tiles, column tiles, diagonals), each into its place in a C block.
//
// Python twins: waveflow.linalg.systolic_engine.EngineCore / EngineCollect.  Types: wf_systolic_traits<FID>.
#ifndef WF_SYSTOLIC_ENGINE_CORE_TASK_H
#define WF_SYSTOLIC_ENGINE_CORE_TASK_H
#include "hls_stream.h"
#include "hls_streamofblocks.h"
#include <ap_fixed.h>
#include <ap_int.h>
#include <type_traits>
#include "complex_utils.hpp"
#include "wf_lanes.h"
#include "wf_linalg_traits.h"
#include "wf_engine_job.h"

template <int ID>
struct wf_systolic_gram_traits;  // generated in wf_linalg_traits.h for an engine that names c_gram

namespace wf_engine {

static inline int imax(int a, int b) { return a > b ? a : b; }

// GRAM's output register: wf_systolic_gram_traits<GID>::cg_t (wf_linalg_traits.h), or c_t at GID 0.
template <int GID, typename C_T>
struct gram_out {
    typedef typename wf_systolic_gram_traits<GID>::cg_t type;
};
template <typename C_T>
struct gram_out<0, C_T> {
    typedef C_T type;
};

// Where a tile's sums go when it drains: nowhere (the empty tile that runs the last one out, or a
// lone tile that keeps accumulating), the accumulator store, or c_out.
enum { D_NONE = 0, D_ACC = 1, D_C = 2 };
// How a tile starts: from zero (an output's first panel), from its partial sum in the store, or --
// one tile, a later panel -- from the sum the element holds.
enum { S_ZERO = 0, S_STORE = 1, S_KEEP = 2 };
// The core's options (OPT), a bit each.
enum { O_NOSTORE = 1, O_SDRAIN = 2, O_FREERUN = 4, O_RTL = 8, O_HLSARRAY = 16, O_HLSROWS = 32 };

// RTL (8): the array is hand-written RTL beside the HLS (waveflow/build/rtl/systolic_array.v); the
// core is its FEEDER (systolic_engine_feed_task) and the collector rounds what the array returns
// (systolic_engine_collect_acc_task).  The two meet the array on two streams of words whose layout
// is the RTL's contract, defined here once:
//   the EDGE WORD (feeder -> array), from bit 0: the X lane group (R lanes of a_t, lane i row i's
//   value, wf_lanes order), the B lane group (C lanes of ba_t, conj(B) applied), FLAG (a tile
//   starts with this step's values), DRAIN (the tile that ends goes to C), zeros to a whole byte;
//   the GROUP WORD (array -> collector): a lane group of L lanes of acc_t, one group's exact sums,
//   in the central drain's order (per tile, dn = i + cg R), zeros to a whole byte.
template <class A_T, class BA_T, int R, int C>
struct edge_word {
    static const int XW = 2 * A_T::width * R, BW = 2 * BA_T::width * C;
    static const int W = 8 * ((XW + BW + 2 + 7) / 8);
    typedef ap_uint<W> type;
    static type make(const typename wf_lanes::group<A_T, R>::type& x,
                     const typename wf_lanes::group<BA_T, C>::type& b, bool flag, bool drain) {
#pragma HLS INLINE
        type w = 0;
        w.range(XW - 1, 0) = x;
        w.range(XW + BW - 1, XW) = b;
        w[XW + BW] = flag;
        w[XW + BW + 1] = drain;
        return w;
    }
};
template <class ACC_T, int L>
struct group_word {
    static const int GW = 2 * ACC_T::width * L;
    static const int W = 8 * ((GW + 7) / 8);
    typedef ap_uint<W> type;
    static typename wf_lanes::group<ACC_T, L>::type sums(const type& w) {
#pragma HLS INLINE
        return w.range(GW - 1, 0);
    }
};
// The RTL array's tile period: the core's, and more than C - L steps, so a row's last group of a
// tile and its first of the next never load its drain register at once (R < L only; R = L gives
// R C / L = C already).
static inline int rtl_period(int kp, int G, int L, int C) {
    return imax(imax(kp, G), imax(L, C - L + 1));
}

}  // namespace wf_engine

// One step of the array: the body of the core's step loop, shared by the default loop and
// FREERUN's (a PIPELINE pragma's style cannot follow a template argument), its pragmas as
// _Pragma.  It uses the core's locals by name.
#define WF_ENGINE_STEP_BODY                                                                                    \
                const bool real = t < TP; /* a tile step; past it, the gap or the empty tile */                \
                const bool start = (real && kk == 0) || (run_out && t == TP);                                  \
                /* 1. the drain, before the elements overwrite any shadow */                                   \
                if (!SDRAIN) {                                                                                 \
                    if (qu_on && qu_wait == 0) {                                                               \
                        ac_on = true;                                                                          \
                        ac_dest = qu_dest;                                                                     \
                        ac_q = qu_q;                                                                           \
                        ac_adj = qu_adj;                                                                       \
                        dn = 0;                                                                                \
                        qu_on = false;                                                                         \
                    } else if (qu_on) {                                                                        \
                        --qu_wait;                                                                             \
                    }                                                                                          \
                    if (ac_on) {                                                                               \
                        const int i = dn % R, cg = dn / R; /* the group of diagonal dn (R <= L) */             \
                        if (ac_dest == wf_engine::D_C) {                                                       \
                            c_t re[L], im[L];                                                                  \
                            for (int l = 0; l < L; ++l) {                                                      \
_Pragma("HLS UNROLL")                                                                                          \
                                const acc_t v = sh_i[i][cg * L + l];                                           \
                                if (GID != 0 && to_cg) { /* GRAM's register, its bits carried as c_t's */      \
                                    const cg_t qr = sh_r[i][cg * L + l];                                       \
                                    const cg_t qi = ac_adj ? acc_t(-v) : v;                                    \
                                    re[l].range() = qr.range();                                                \
                                    im[l].range() = qi.range();                                                \
                                } else {                                                                       \
                                    re[l] = sh_r[i][cg * L + l]; /* q_c: the one rounding */                   \
                                    im[l] = ac_adj ? acc_t(-v) : v; /* conj before the rounding */             \
                                }                                                                              \
                            }                                                                                  \
                            c_out.write(wf_lanes::pack<c_t, L>(re, im));                                       \
                        } else if (STORE && ac_dest == wf_engine::D_ACC) {                                     \
                            for (int l = 0; l < L; ++l) {                                                      \
_Pragma("HLS UNROLL")                                                                                          \
                                accs_r[ac_q][i][cg * L + l] = sh_r[i][cg * L + l];                             \
                                accs_i[ac_q][i][cg * L + l] = sh_i[i][cg * L + l];                             \
                            }                                                                                  \
                        }                                                                                      \
                        if (dn == G - 1) {                                                                     \
                            ac_on = false;                                                                     \
                        } else {                                                                               \
                            ++dn;                                                                              \
                        }                                                                                      \
                    }                                                                                          \
                } else {                                                                                       \
                    /* SDRAIN.  The bottom row's word leaves: the one rounding, conj before it, as above. */   \
                    if (ov[R - 1]) {                                                                           \
                        c_t re[L], im[L];                                                                      \
                        for (int l = 0; l < L; ++l) {                                                          \
_Pragma("HLS UNROLL")                                                                                          \
                            const acc_t v = ob_i[R - 1][l];                                                    \
                            if (GID != 0 && to_cg) {                                                           \
                                const cg_t qr = ob_r[R - 1][l];                                                \
                                const cg_t qi = adj ? acc_t(-v) : v;                                           \
                                re[l].range() = qr.range();                                                    \
                                im[l].range() = qi.range();                                                    \
                            } else {                                                                           \
                                re[l] = ob_r[R - 1][l];                                                        \
                                im[l] = adj ? acc_t(-v) : v;                                                   \
                            }                                                                                  \
                        }                                                                                      \
                        c_out.write(wf_lanes::pack<c_t, L>(re, im));                                           \
                    }                                                                                          \
                    /* Each row, the last first (each moves the word its neighbour above held a step */        \
                    /* before): a group is due the step after the flag leaves its last element -- into */      \
                    /* the store from its row, or into the row's hold register; the held word enters */        \
                    /* the bus i steps later (row 0 at once); otherwise the word above moves down. */          \
                    for (int i = R - 1; i >= 0; --i) {                                                         \
_Pragma("HLS UNROLL")                                                                                          \
                        for (int cg = 0; cg < C / L; ++cg) {                                                   \
_Pragma("HLS UNROLL")                                                                                          \
                            const int e = cg * L + L - 1;                                                      \
                            if (fl[i][e] && pd[i][e] == wf_engine::D_C) {                                      \
                                for (int l = 0; l < L; ++l) {                                                  \
_Pragma("HLS UNROLL")                                                                                          \
                                    hr_r[i][l] = sh_r[i][cg * L + l];                                          \
                                    hr_i[i][l] = sh_i[i][cg * L + l];                                          \
                                }                                                                              \
                                ho[i] = true;                                                                  \
                                hc[i] = i;                                                                     \
                            } else if (STORE && fl[i][e] && pd[i][e] == wf_engine::D_ACC) {                    \
                                for (int l = 0; l < L; ++l) {                                                  \
_Pragma("HLS UNROLL")                                                                                          \
                                    accs_r[pq[i][e]][i][cg * L + l] = sh_r[i][cg * L + l];                     \
                                    accs_i[pq[i][e]][i][cg * L + l] = sh_i[i][cg * L + l];                     \
                                }                                                                              \
                            }                                                                                  \
                        }                                                                                      \
                        if (ho[i] && hc[i] == 0) {                                                             \
                            for (int l = 0; l < L; ++l) {                                                      \
_Pragma("HLS UNROLL")                                                                                          \
                                ob_r[i][l] = hr_r[i][l];                                                       \
                                ob_i[i][l] = hr_i[i][l];                                                       \
                            }                                                                                  \
                            ov[i] = true;                                                                      \
                            ho[i] = false;                                                                     \
                        } else {                                                                               \
                            if (i > 0) {                                                                       \
                                for (int l = 0; l < L; ++l) {                                                  \
_Pragma("HLS UNROLL")                                                                                          \
                                    ob_r[i][l] = ob_r[i - 1][l];                                               \
                                    ob_i[i][l] = ob_i[i - 1][l];                                               \
                                }                                                                              \
                                ov[i] = ov[i - 1];                                                             \
                            } else {                                                                           \
                                ov[i] = false;                                                                 \
                            }                                                                                  \
                            if (ho[i]) --hc[i];                                                                \
                        }                                                                                      \
                    }                                                                                          \
                }                                                                                              \
                if (start) { /* the tile before the one started now drains L steps from now */                 \
                    if (SDRAIN) { /* its destination and index ride with this start's flag */                  \
                        cd = pn_dest;                                                                          \
                        cq = pn_q;                                                                             \
                    }                                                                                          \
                    qu_on = true;                                                                              \
                    qu_wait = L - 1;                                                                           \
                    qu_dest = pn_dest;                                                                         \
                    qu_q = pn_q;                                                                               \
                    qu_adj = pn_adj;                                                                           \
                    pn_dest = !real  ? wf_engine::D_NONE                                                       \
                              : lastp ? wf_engine::D_C                                                         \
                              : lone  ? wf_engine::D_NONE                                                      \
                                      : wf_engine::D_ACC;                                                      \
                    pn_q = q;                                                                                  \
                    pn_adj = adj;                                                                              \
                }                                                                                              \
                /* 2. the edges: this step's values for every row and column, into the delay lines */          \
                const bool rd = real && kk < kp;                                                               \
                for (int i = R - 1; i >= 0; --i) {                                                             \
_Pragma("HLS UNROLL")                                                                                          \
                    for (int d = i; d > 0; --d) {                                                              \
_Pragma("HLS UNROLL")                                                                                          \
                        xd_r[i][d] = xd_r[i][d - 1];                                                           \
                        xd_i[i][d] = xd_i[i][d - 1];                                                           \
                        xd_f[i][d] = xd_f[i][d - 1];                                                           \
                        xd_v[i][d] = xd_v[i][d - 1];                                                           \
                        xd_q[i][d] = xd_q[i][d - 1];                                                           \
                        if (SDRAIN) {                                                                          \
                            xd_d[i][d] = xd_d[i][d - 1];                                                       \
                            xd_p[i][d] = xd_p[i][d - 1];                                                       \
                        }                                                                                      \
                    }                                                                                          \
                    a_t ar = 0, ai = 0;                                                                        \
                    if (rd) wf_lanes::get<a_t, 1>(a[rt * R + i][kk], 0, ar, ai);                               \
                    xd_r[i][0] = ar;                                                                           \
                    xd_i[i][0] = ai;                                                                           \
                    xd_f[i][0] = start;                                                                        \
                    xd_v[i][0] = (!real || first) ? wf_engine::S_ZERO                                          \
                                 : lone               ? wf_engine::S_KEEP                                      \
                                                      : wf_engine::S_STORE;                                    \
                    xd_q[i][0] = q;                                                                            \
                    if (SDRAIN) {                                                                              \
                        xd_d[i][0] = cd;                                                                       \
                        xd_p[i][0] = cq;                                                                       \
                    }                                                                                          \
                }                                                                                              \
                for (int jj = C - 1; jj >= 0; --jj) {                                                          \
_Pragma("HLS UNROLL")                                                                                          \
                    for (int d = jj; d > 0; --d) {                                                             \
_Pragma("HLS UNROLL")                                                                                          \
                        bd_r[jj][d] = bd_r[jj][d - 1];                                                         \
                        bd_i[jj][d] = bd_i[jj][d - 1];                                                         \
                    }                                                                                          \
                    ba_t vr = 0, vi = 0;                                                                       \
                    if (rd) {                                                                                  \
                        b_t br, bi;                                                                            \
                        wf_lanes::get<b_t, 1>(b[kk][ct][jj / LW][jj % LW], 0, br, bi);                         \
                        vr = br;                                                                               \
                        vi = adj ? ba_t(-ba_t(bi)) : ba_t(bi); /* conj(B) as it enters */                      \
                    }                                                                                          \
                    bd_r[jj][0] = vr;                                                                          \
                    bd_i[jj][0] = vi;                                                                          \
                }                                                                                              \
                /* 3. the elements, last first, so each reads its neighbours' values from the step before */   \
                for (int i = R - 1; i >= 0; --i) {                                                             \
_Pragma("HLS UNROLL")                                                                                          \
                    for (int jj = C - 1; jj >= 0; --jj) {                                                      \
_Pragma("HLS UNROLL")                                                                                          \
                        a_t ar, ai;                                                                            \
                        ba_t vr, vi;                                                                           \
                        bool f;                                                                                \
                        ap_uint<2> v;                                                                          \
                        ap_uint<8> qq;                                                                         \
                        if (jj == 0) {                                                                         \
                            ar = xd_r[i][i];                                                                   \
                            ai = xd_i[i][i];                                                                   \
                            f = xd_f[i][i];                                                                    \
                            v = xd_v[i][i];                                                                    \
                            qq = xd_q[i][i];                                                                   \
                        } else {                                                                               \
                            ar = ax_r[i][jj - 1];                                                              \
                            ai = ax_i[i][jj - 1];                                                              \
                            f = fl[i][jj - 1];                                                                 \
                            v = pv[i][jj - 1];                                                                 \
                            qq = qt[i][jj - 1];                                                                \
                        }                                                                                      \
                        if (i == 0) {                                                                          \
                            vr = bd_r[jj][jj];                                                                 \
                            vi = bd_i[jj][jj];                                                                 \
                        } else {                                                                               \
                            vr = bx_r[i - 1][jj];                                                              \
                            vi = bx_i[i - 1][jj];                                                              \
                        }                                                                                      \
                        acc_t pr = 0, pi = 0;                                                                  \
                        if (FORM == 3) {                                                                       \
                            p_t re3, im3;                                                                      \
                            complex_utils::cmult3_parts(ar, ai, vr, vi, re3, im3);                             \
                            pr = re3;                                                                          \
                            pi = im3;                                                                          \
                        } else {                                                                               \
                            pr = ar * vr - ai * vi;                                                            \
                            pi = ar * vi + ai * vr;                                                            \
                        }                                                                                      \
                        /* a new tile starts from zero, from its partial sum in the store, or (one */          \
                        /* tile) from the sum it holds; one adder */                                           \
                        acc_t base_r = acc_r[i][jj], base_i = acc_i[i][jj];                                    \
                        if (f) {                                                                               \
                            sh_r[i][jj] = acc_r[i][jj];                                                        \
                            sh_i[i][jj] = acc_i[i][jj];                                                        \
                            if (STORE && v == wf_engine::S_STORE) {                                            \
                                base_r = accs_r[qq][i][jj];                                                    \
                                base_i = accs_i[qq][i][jj];                                                    \
                            } else if (v == wf_engine::S_ZERO) {                                               \
                                base_r = 0;                                                                    \
                                base_i = 0;                                                                    \
                            }                                                                                  \
                        }                                                                                      \
                        acc_r[i][jj] = base_r + pr;                                                            \
                        acc_i[i][jj] = base_i + pi;                                                            \
                        ax_r[i][jj] = ar;                                                                      \
                        ax_i[i][jj] = ai;                                                                      \
                        fl[i][jj] = f;                                                                         \
                        pv[i][jj] = v;                                                                         \
                        qt[i][jj] = qq;                                                                        \
                        bx_r[i][jj] = vr;                                                                      \
                        bx_i[i][jj] = vi;                                                                      \
                    }                                                                                          \
                }                                                                                              \
                /* SDRAIN: what each start drains rides along the row with its flag, as qt does (in a loop */  \
                /* of its own, last first: the elements' loop is the default's, statement for statement) */    \
                if (SDRAIN) {                                                                                  \
                    for (int i = R - 1; i >= 0; --i) {                                                         \
_Pragma("HLS UNROLL")                                                                                          \
                        for (int jj = C - 1; jj >= 0; --jj) {                                                  \
_Pragma("HLS UNROLL")                                                                                          \
                            pd[i][jj] = jj == 0 ? xd_d[i][i] : pd[i][jj - 1];                                  \
                            pq[i][jj] = jj == 0 ? xd_p[i][i] : pq[i][jj - 1];                                  \
                        }                                                                                      \
                    }                                                                                          \
                }                                                                                              \
                /* 4. the edge counters (tiles: row tiles outer, column tiles inner) */                        \
                if (real) {                                                                                    \
                    if (kk == P - 1) {                                                                         \
                        kk = 0;                                                                                \
                        ++q;                                                                                   \
                        if (ct == nct - 1) {                                                                   \
                            ct = 0;                                                                            \
                            ++rt;                                                                              \
                        } else {                                                                               \
                            ++ct;                                                                              \
                        }                                                                                      \
                    } else {                                                                                   \
                        ++kk;                                                                                  \
                    }                                                                                          \
                }

template <int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int FORM, int SD, int LW,
          int FID, int GID = 0, int OPT = 0>
static void systolic_engine_core_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::a_t, 1>::type
                              [MMAX][KMAX],
                          SD>& a_blk,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::b_t, 1>::type
                              [KMAX][NMAX / C][C / LW][LW],
                          SD>& b_blk,
    hls::stream<ap_uint<64> >& col_job,
    hls::stream<typename wf_lanes::group<typename wf_systolic_traits<FID>::c_t, L>::type>& c_out) {
    typedef wf_systolic_traits<FID> TR;
    typedef typename wf_lanes::group<typename TR::a_t, 1>::type ae_t;
    typedef typename wf_lanes::group<typename TR::b_t, 1>::type be_t;
    typedef typename TR::a_t a_t;
    typedef typename TR::b_t b_t;
    typedef typename TR::c_t c_t;
    typedef typename TR::ba_t ba_t;
    typedef typename TR::p_t p_t;
    typedef typename TR::acc_t acc_t;
    typedef ap_uint<10> cnt_t;  // narrow counters: a 32-bit int is a 32-bit select, adder and compare
    static_assert((L & (L - 1)) == 0 && C % L == 0 && NMAX % C == 0 && MMAX % R == 0 && R <= L,
                  "need L a power of two, L | C, C | NMAX, R | MMAX and R <= L");
    static_assert(!(OPT & wf_engine::O_NOSTORE) || PMAX == 1, "NOSTORE needs PMAX 1");
    const int TMAX = (MMAX / R) * (NMAX / C), G = R * C / L;
    const bool STORE = !(OPT & wf_engine::O_NOSTORE), SDRAIN = (OPT & wf_engine::O_SDRAIN) != 0;
    const bool FREERUN = (OPT & wf_engine::O_FREERUN) != 0;
    EngineJob j;
    j.template read_stream<64>(job_in);
    j.template write_stream<64>(col_job);
    // MUL_AH, and GRAM (op 3) where A and B share a format (elsewhere the receiver refuses it)
    const bool adj = j.op == 2 || (std::is_same<a_t, b_t>::value && j.op == 3);
    typedef typename wf_engine::gram_out<GID, c_t>::type cg_t;
    const bool to_cg = GID != 0 && j.op == 3;  // GRAM rounds to cg_t (GID 0: never)
    const int m = j.m, kp = j.kp, n = j.n, np = j.npanels, nb = j.nb;
    const int P = wf_engine::imax(wf_engine::imax(kp, G), L);
    const int nct = n / C, T = (m / R) * nct, TP = T * P;
    // Panel p's tile q drains into the store at L + n steps after tile q + 1 starts, and panel p + 1's
    // tile q reads it (T - 1) P steps later: with few tiles that is too close for the store (and the
    // pipeline's depth), so the panel's last tile runs longer by the difference.
    const bool lone = T == 1;
    const int gap = lone ? 0 : wf_engine::imax(0, L + 9 - (T - 1) * P);

    // the partial sums of every tile of one output, between its panels (all within this firing); not
    // built under NOSTORE (one entry, never written or read)
    acc_t accs_r[STORE ? TMAX : 1][R][C], accs_i[STORE ? TMAX : 1][R][C];
#pragma HLS ARRAY_PARTITION variable = accs_r dim = 2 complete
#pragma HLS ARRAY_PARTITION variable = accs_r dim = 3 complete
#pragma HLS ARRAY_PARTITION variable = accs_i dim = 2 complete
#pragma HLS ARRAY_PARTITION variable = accs_i dim = 3 complete
#pragma HLS BIND_STORAGE variable = accs_r type = ram_s2p impl = lutram
#pragma HLS BIND_STORAGE variable = accs_i type = ram_s2p impl = lutram

    // The array, its delay lines and the drain: carried across the job's panels and outputs.
    acc_t acc_r[R][C], acc_i[R][C], sh_r[R][C], sh_i[R][C];
    a_t ax_r[R][C], ax_i[R][C];
    ba_t bx_r[R][C], bx_i[R][C];
    bool fl[R][C];            // the first flag
    ap_uint<2> pv[R][C];      // and how the tile it starts begins (S_*)
    ap_uint<8> qt[R][C];      // the tile the flag starts, riding along the row with it
    a_t xd_r[R][R], xd_i[R][R];  // row i's delay line: xd[i][d], d <= i
    bool xd_f[R][R];
    ap_uint<2> xd_v[R][R];
    ap_uint<8> xd_q[R][R];
    ba_t bd_r[C][C], bd_i[C][C];  // column j's: bd[j][d], d <= j
#pragma HLS ARRAY_PARTITION variable = acc_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = acc_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = fl complete dim = 0
#pragma HLS ARRAY_PARTITION variable = pv complete dim = 0
#pragma HLS ARRAY_PARTITION variable = qt complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_f complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_v complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_q complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bd_i complete dim = 0
    // The drain: the started tile (pending), the one queued to drain L steps after its successor
    // started, and the one draining a group a step.  Consecutive drains never overlap (G <= P).
    ap_uint<2> pn_dest = wf_engine::D_NONE, qu_dest = wf_engine::D_NONE, ac_dest = wf_engine::D_NONE;
    ap_uint<8> pn_q = 0, qu_q = 0, ac_q = 0;
    bool pn_adj = false, qu_adj = false, ac_adj = false, qu_on = false, ac_on = false;
    cnt_t qu_wait = 0, dn = 0;
    // SDRAIN: the drained tile's destination and index, riding with the flag (pd, pq; the rows' delay
    // lines xd_d, xd_p); per row its hold register (hr), whether it holds (ho) and how long (hc), and
    // the output bus (ob, its valid ov), a register a row.  cd, cq: the tile a start drains.
    ap_uint<2> pd[R][C], xd_d[R][R], cd = wf_engine::D_NONE;
    ap_uint<8> pq[R][C], xd_p[R][R], cq = 0, hc[R];
    acc_t hr_r[R][L], hr_i[R][L], ob_r[R][L], ob_i[R][L];
    bool ho[R], ov[R];
#pragma HLS ARRAY_PARTITION variable = pd complete dim = 0
#pragma HLS ARRAY_PARTITION variable = pq complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_d complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_p complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hc complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hr_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hr_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ob_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ob_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ov complete dim = 0
    if (SDRAIN) {
        for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
            for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
                pd[i][jj] = wf_engine::D_NONE;
                pq[i][jj] = 0;
            }
            for (int d = 0; d < R; ++d) {
#pragma HLS UNROLL
                xd_d[i][d] = wf_engine::D_NONE;
                xd_p[i][d] = 0;
            }
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                if (!FREERUN) {
                    hr_r[i][l] = 0;
                    hr_i[i][l] = 0;
                    ob_r[i][l] = 0;
                    ob_i[i][l] = 0;
                }
            }
            ho[i] = false;
            ov[i] = false;
            hc[i] = 0;
        }
    }
    for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
        for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
            if (!FREERUN) {  // FREERUN: a value before its element's first flag never reaches C
                acc_r[i][jj] = 0;
                acc_i[i][jj] = 0;
                sh_r[i][jj] = 0;
                sh_i[i][jj] = 0;
                ax_r[i][jj] = 0;
                ax_i[i][jj] = 0;
                bx_r[i][jj] = 0;
                bx_i[i][jj] = 0;
            }
            fl[i][jj] = false;
            pv[i][jj] = wf_engine::S_ZERO;
            qt[i][jj] = 0;
        }
        for (int d = 0; d < R; ++d) {
#pragma HLS UNROLL
            if (!FREERUN) {
                xd_r[i][d] = 0;
                xd_i[i][d] = 0;
            }
            xd_f[i][d] = false;
            xd_v[i][d] = wf_engine::S_ZERO;
            xd_q[i][d] = 0;
        }
    }
    for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
        for (int d = 0; d < C; ++d) {
#pragma HLS UNROLL
            if (!FREERUN) {
                bd_r[jj][d] = 0;
                bd_i[jj][d] = 0;
            }
        }
    }

    // ONE call site of the array (each would be a copy of it in hardware): every panel of every output
    // takes an X block and a B block (with keep_a the A loader repeats its one A).
OUTS:
    for (int ob = 0; ob < nb; ++ob) {
#pragma HLS LOOP_TRIPCOUNT max = 4
    PANELS:
        for (int p = 0; p < np; ++p) {
#pragma HLS LOOP_TRIPCOUNT max = PMAX
            hls::read_lock<ae_t[MMAX][KMAX]> a(a_blk);
            hls::read_lock<be_t[KMAX][NMAX / C][C / LW][LW]> b(b_blk);
            const bool first = p == 0, lastp = p == np - 1;
            const bool run_out = lastp && ob == nb - 1;  // the job's last panel: run it out
            const int steps = TP + (lastp ? 0 : gap) + (run_out ? L + G + (SDRAIN ? R : 0) : 0);
            cnt_t kk = 0, ct = 0, rt = 0;
            ap_uint<8> q = 0;  // the edge: tile q (row tile rt, column tile ct), tile step kk
            if (!FREERUN) {
            STEP:
                for (int t = 0; t < steps; ++t) {
#pragma HLS LOOP_TRIPCOUNT max = (MMAX / R) * (NMAX / C) * KMAX + 3 * KMAX
#pragma HLS PIPELINE II = 1
                    WF_ENGINE_STEP_BODY
                }
            } else {  // FREERUN: the same step in a free-running pipeline (no stall, no enable)
            STEP_FR:
                for (int t = 0; t < steps; ++t) {
#pragma HLS LOOP_TRIPCOUNT max = (MMAX / R) * (NMAX / C) * KMAX + 3 * KMAX
#pragma HLS PIPELINE II = 1 style = frp
                    WF_ENGINE_STEP_BODY
                }
            }
        }
    }
}

#undef WF_ENGINE_STEP_BODY

// RTL (O_RTL): the feeder.  One firing is one job, as the core's: per output, per panel, it holds
// the X and B blocks and sends the array one edge word a step -- row i's X[rt R + i][kk] and column
// j's B[kk][ct C + j] for every tile (row tiles outer), FLAG on each tile's first step, DRAIN on every
// FLAG but the job's first (the tile before it is the last job's empty one) -- then the run-out: a
// FLAG that drains the job's last tile and L - 1 empty steps (the next FLAG must come L steps later).
// The array steps on its own between words; the feeder decides only what goes in.  PMAX 1 (no store).
template <int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int FORM, int SD, int LW,
          int FID, int GID = 0, int OPT = 0>
static void systolic_engine_feed_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::a_t, 1>::type
                              [MMAX][KMAX],
                          SD>& a_blk,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::b_t, 1>::type
                              [KMAX][NMAX / C][C / LW][LW],
                          SD>& b_blk,
    hls::stream<ap_uint<64> >& col_job,
    hls::stream<typename wf_engine::edge_word<typename wf_systolic_traits<FID>::a_t,
                                              typename wf_systolic_traits<FID>::ba_t, R, C>::type>&
        e_out) {
    typedef wf_systolic_traits<FID> TR;
    typedef typename wf_lanes::group<typename TR::a_t, 1>::type ae_t;
    typedef typename wf_lanes::group<typename TR::b_t, 1>::type be_t;
    typedef typename TR::a_t a_t;
    typedef typename TR::b_t b_t;
    typedef typename TR::ba_t ba_t;
    typedef wf_engine::edge_word<a_t, ba_t, R, C> EW;
    typedef ap_uint<10> cnt_t;
    static_assert((L & (L - 1)) == 0 && C % L == 0 && NMAX % C == 0 && MMAX % R == 0 && R <= L,
                  "need L a power of two, L | C, C | NMAX, R | MMAX and R <= L");
    static_assert(PMAX == 1, "the RTL array has no partial-sum store yet: PMAX 1");
    const int G = R * C / L;
    EngineJob j;
    j.template read_stream<64>(job_in);
    j.template write_stream<64>(col_job);
    const bool adj = j.op == 2 || (std::is_same<a_t, b_t>::value && j.op == 3);
    const int kp = j.kp, n = j.n, nb = j.nb, m = j.m;
    const int P = wf_engine::rtl_period(kp, G, L, C);
    const int nct = n / C, T = (m / R) * nct, TP = T * P;
OUTS:
    for (int ob = 0; ob < nb; ++ob) {
#pragma HLS LOOP_TRIPCOUNT max = 4
        hls::read_lock<ae_t[MMAX][KMAX]> a(a_blk);
        hls::read_lock<be_t[KMAX][NMAX / C][C / LW][LW]> b(b_blk);
        const bool run_out = ob == nb - 1;  // the job's last output: run its last tile out
        const int steps = TP + (run_out ? L : 0);
        cnt_t kk = 0, ct = 0, rt = 0;
    STEP:
        for (int t = 0; t < steps; ++t) {
#pragma HLS LOOP_TRIPCOUNT max = (MMAX / R) * (NMAX / C) * KMAX + KMAX
#pragma HLS PIPELINE II = 1
            const bool real = t < TP;
            const bool start = (real && kk == 0) || (run_out && t == TP);
            const bool drain = start && !(ob == 0 && t == 0);
            const bool rd = real && kk < kp;
            a_t xr[R], xi[R];
            ba_t br[C], bi[C];
#pragma HLS ARRAY_PARTITION variable = xr complete
#pragma HLS ARRAY_PARTITION variable = xi complete
#pragma HLS ARRAY_PARTITION variable = br complete
#pragma HLS ARRAY_PARTITION variable = bi complete
            for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
                a_t ar = 0, ai = 0;
                if (rd) wf_lanes::get<a_t, 1>(a[rt * R + i][kk], 0, ar, ai);
                xr[i] = ar;
                xi[i] = ai;
            }
            for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
                ba_t vr = 0, vi = 0;
                if (rd) {
                    b_t qr, qi;
                    wf_lanes::get<b_t, 1>(b[kk][ct][jj / LW][jj % LW], 0, qr, qi);
                    vr = qr;
                    vi = adj ? ba_t(-ba_t(qi)) : ba_t(qi);  // conj(B) as it enters
                }
                br[jj] = vr;
                bi[jj] = vi;
            }
            e_out.write(EW::make(wf_lanes::pack<a_t, R>(xr, xi), wf_lanes::pack<ba_t, C>(br, bi), start,
                                 drain));
            if (real) {
                if (kk == P - 1) {
                    kk = 0;
                    if (ct == nct - 1) {
                        ct = 0;
                        ++rt;
                    } else {
                        ++ct;
                    }
                } else {
                    ++kk;
                }
            }
        }
    }
}

// RTL (O_RTL): the collector.  As systolic_engine_collect_task, the groups placed in the C block in
// the drain order; each arrives as the array's exact sums and is rounded here, once: to c_t, or for
// GRAM with GID to cg_t (its bits carried as c_t's), the imaginary sum negated first for MUL_AH and
// GRAM (Aᴴ B = conj(X conj(B))).
template <int WBW, int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int SD, int FID,
          int GID = 0>
static void systolic_engine_collect_acc_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& a_in,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::c_t, L>::type
                              [MMAX * NMAX / L],
                          SD>& c_blk) {
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::a_t a_t;
    typedef typename TR::b_t b_t;
    typedef typename TR::c_t c_t;
    typedef typename TR::acc_t acc_t;
    typedef typename wf_lanes::group<c_t, L>::type c_grp;
    typedef typename wf_engine::gram_out<GID, c_t>::type cg_t;
    typedef wf_engine::group_word<acc_t, L> GWD;
    typedef ap_uint<10> cnt_t;
    const int CGN = MMAX * NMAX / L, CL = C / L;
    EngineJob j;
    j.template read_stream<64>(job_in);
    const bool adj = j.op == 2 || (std::is_same<a_t, b_t>::value && j.op == 3);
    const bool to_cg = GID != 0 && j.op == 3;
    const int m = j.m, n = j.n, nb = j.nb;
    const int ng = n / L, nct = n / C, total = m * n / L;
OUTS:
    for (int ob = 0; ob < nb; ++ob) {
#pragma HLS LOOP_TRIPCOUNT max = 4
        hls::write_lock<c_grp[CGN]> cc(c_blk);
        cnt_t rt = 0, ct = 0, i = 0, cg = 0;  // the drain order: row tiles, column tiles, diagonals
    GROUPS:
        for (int k = 0; k < total; ++k) {
#pragma HLS LOOP_TRIPCOUNT max = MMAX * NMAX / L
#pragma HLS PIPELINE II = 1
            acc_t sr[L], si[L];
            c_t re[L], im[L];
#pragma HLS ARRAY_PARTITION variable = sr complete
#pragma HLS ARRAY_PARTITION variable = si complete
#pragma HLS ARRAY_PARTITION variable = re complete
#pragma HLS ARRAY_PARTITION variable = im complete
            wf_lanes::unpack<acc_t, L>(GWD::sums(a_in.read()), sr, si);
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                const acc_t v = si[l];
                if (GID != 0 && to_cg) {  // GRAM's register, its bits carried as c_t's
                    const cg_t qr = sr[l];
                    const cg_t qi = adj ? acc_t(-v) : v;
                    re[l].range() = qr.range();
                    im[l].range() = qi.range();
                } else {
                    re[l] = sr[l];                   // q_c: the one rounding
                    im[l] = adj ? acc_t(-v) : v;     // conj before the rounding
                }
            }
            cc[(rt * R + i) * ng + ct * CL + cg] = wf_lanes::pack<c_t, L>(re, im);
            if (i == R - 1) {
                i = 0;
                if (cg == CL - 1) {
                    cg = 0;
                    if (ct == nct - 1) {
                        ct = 0;
                        ++rt;
                    } else {
                        ++ct;
                    }
                } else {
                    ++cg;
                }
            } else {
                ++i;
            }
        }
    }
}

template <int WBW, int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int SD, int FID>
static void systolic_engine_collect_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream<typename wf_lanes::group<typename wf_systolic_traits<FID>::c_t, L>::type>& c_in,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::c_t, L>::type
                              [MMAX * NMAX / L],
                          SD>& c_blk) {
    typedef typename wf_lanes::group<typename wf_systolic_traits<FID>::c_t, L>::type c_grp;
    typedef ap_uint<10> cnt_t;
    const int CGN = MMAX * NMAX / L, G = R * C / L, CL = C / L;
    EngineJob j;
    j.template read_stream<64>(job_in);
    const int m = j.m, n = j.n, nb = j.nb;
    const int ng = n / L, nct = n / C, total = m * n / L;
OUTS:
    for (int ob = 0; ob < nb; ++ob) {
#pragma HLS LOOP_TRIPCOUNT max = 4
        hls::write_lock<c_grp[CGN]> cc(c_blk);
        cnt_t rt = 0, ct = 0, i = 0, cg = 0;  // the drain order: row tiles, column tiles, diagonals
    GROUPS:
        for (int k = 0; k < total; ++k) {
#pragma HLS LOOP_TRIPCOUNT max = MMAX * NMAX / L
#pragma HLS PIPELINE II = 1
            cc[(rt * R + i) * ng + ct * CL + cg] = c_in.read();
            if (i == R - 1) {
                i = 0;
                if (cg == CL - 1) {
                    cg = 0;
                    if (ct == nct - 1) {
                        ct = 0;
                        ++rt;
                    } else {
                        ++ct;
                    }
                } else {
                    ++cg;
                }
            } else {
                ++i;
            }
        }
    }
}

// HLSARRAY (O_HLSARRAY, plans/systolic_core_v2.md candidate (b)): systolic_array.v's design as HLS --
// the array as the static state of a never-exiting free-running task, one step a firing, no blocking
// access, so no stall and no hand-off; the same feeder before it and collector after it.  A probe of
// whether Vitis can hold the array without an enable to all of it.
//
// systolic_engine_array_task: a step a firing.  An edge word is taken (read_nb) only while a tile of
// results has room (cred > 0); a step without one is a bubble, its values marked invalid by xv.  Row i
// is delayed i steps, column j j steps; the elements as the RTL's (the flag latches the sum into the
// shadow and restarts); the drain a register a row moving two rows a step, its two ends written to
// the even and odd streams (write_nb: the credits keep room).
template <int R, int C, int L, int FID, int NT>
static void systolic_engine_array_task(
    hls::stream<typename wf_engine::edge_word<typename wf_systolic_traits<FID>::a_t,
                                              typename wf_systolic_traits<FID>::ba_t, R, C>::type>& s_in,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& m_even,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& m_odd,
    hls::stream<ap_uint<8> >& credit) {
#pragma HLS PIPELINE II = 1 style = frp
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::a_t a_t;
    typedef typename TR::ba_t ba_t;
    typedef typename TR::acc_t acc_t;
    typedef wf_engine::edge_word<a_t, ba_t, R, C> EW;
    typedef wf_engine::group_word<acc_t, L> GWD;
    const int CG = C / L, XW = EW::XW, BWD = EW::BW;
    const int LE = ((R - 1) % 2 == 0) ? R - 1 : R - 2, LO = ((R - 1) % 2 == 1) ? R - 1 : R - 2;
    static ap_uint<8> cred = NT;
#pragma HLS reset variable = cred
    // the skew lines (values, valid, flag, drain): row i i steps, column j j steps
    static a_t xd_r[R][R], xd_i[R][R];
    static bool xd_v[R][R], xd_f[R][R], xd_d[R][R];
    static ba_t bd_r[C][C], bd_i[C][C];
    // the elements
    static a_t ax_r[R][C], ax_i[R][C];
    static bool ax_v[R][C], ax_f[R][C], ax_d[R][C];
    static ba_t bx_r[R][C], bx_i[R][C];
    static acc_t acc_r[R][C], acc_i[R][C], sh_r[R][C], sh_i[R][C];
    static bool ld[R][C];
    // the drain chain
    static acc_t h_r[R][L], h_i[R][L];
    static bool hv[R];
#pragma HLS ARRAY_PARTITION variable = xd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_v complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_f complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_d complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bd_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_v complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_f complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_d complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = acc_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = acc_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ld complete dim = 0
#pragma HLS ARRAY_PARTITION variable = h_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = h_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hv complete dim = 0
#pragma HLS reset variable = xd_f
#pragma HLS reset variable = xd_v
#pragma HLS reset variable = ax_f
#pragma HLS reset variable = ax_v
#pragma HLS reset variable = ld
#pragma HLS reset variable = hv
    // the input: a word only while a tile of results has room
    typename EW::type w = 0;
    bool got = false;
    if (cred != 0) got = s_in.read_nb(w);
    ap_uint<8> tok;
    const bool give = credit.read_nb(tok);
    const bool take = got && w[XW + BWD] && w[XW + BWD + 1];
    cred = cred - (take ? 1 : 0) + (give ? 1 : 0);
    a_t er[R], ei[R];
    ba_t fr[C], fi[C];
#pragma HLS ARRAY_PARTITION variable = er complete
#pragma HLS ARRAY_PARTITION variable = ei complete
#pragma HLS ARRAY_PARTITION variable = fr complete
#pragma HLS ARRAY_PARTITION variable = fi complete
    wf_lanes::unpack<a_t, R>(w.range(XW - 1, 0), er, ei);
    wf_lanes::unpack<ba_t, C>(w.range(XW + BWD - 1, XW), fr, fi);
    // 1. the drain: the chain moves two rows a step; a row loads its group the step after the
    //    group's last lane took a tile bound for C; the chains' ends go out
    typename wf_lanes::group<acc_t, L>::type ge = wf_lanes::pack<acc_t, L>(h_r[LE], h_i[LE]);
    if (hv[LE]) m_even.write_nb(ge);
    if (R >= 2) {
        typename wf_lanes::group<acc_t, L>::type go = wf_lanes::pack<acc_t, L>(h_r[LO], h_i[LO]);
        if (hv[LO]) m_odd.write_nb(go);
    }
    for (int i = R - 1; i >= 0; --i) {
#pragma HLS UNROLL
        bool any = false;
        int g = 0;
        for (int cg = 0; cg < CG; ++cg) {
#pragma HLS UNROLL
            if (ld[i][cg * L + L - 1]) {
                any = true;
                g = cg;
            }
        }
        if (any) {
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                h_r[i][l] = sh_r[i][g * L + l];
                h_i[i][l] = sh_i[i][g * L + l];
            }
            hv[i] = true;
        } else if (i >= 2) {
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                h_r[i][l] = h_r[i - 2][l];
                h_i[i][l] = h_i[i - 2][l];
            }
            hv[i] = hv[i - 2];
        } else {
            hv[i] = false;
        }
    }
    // 2. the elements, last first (each reads its neighbours' registers from the step before)
    for (int i = R - 1; i >= 0; --i) {
#pragma HLS UNROLL
        for (int j = C - 1; j >= 0; --j) {
#pragma HLS UNROLL
            const a_t ar = j == 0 ? xd_r[i][i] : ax_r[i][j - 1];
            const a_t ai = j == 0 ? xd_i[i][i] : ax_i[i][j - 1];
            const bool v = j == 0 ? xd_v[i][i] : ax_v[i][j - 1];
            const bool f = j == 0 ? xd_f[i][i] : ax_f[i][j - 1];
            const bool d = j == 0 ? xd_d[i][i] : ax_d[i][j - 1];
            const ba_t vr = i == 0 ? bd_r[j][j] : bx_r[i - 1][j];
            const ba_t vi = i == 0 ? bd_i[j][j] : bx_i[i - 1][j];
            acc_t pr = 0, pi = 0;
            if (v) {
                pr = ar * vr - ai * vi;
                pi = ar * vi + ai * vr;
            }
            acc_t base_r = acc_r[i][j], base_i = acc_i[i][j];
            if (f) {
                sh_r[i][j] = acc_r[i][j];
                sh_i[i][j] = acc_i[i][j];
                base_r = 0;
                base_i = 0;
            }
            acc_r[i][j] = base_r + pr;
            acc_i[i][j] = base_i + pi;
            ld[i][j] = f && d;
            ax_r[i][j] = ar;
            ax_i[i][j] = ai;
            ax_v[i][j] = v;
            ax_f[i][j] = f;
            ax_d[i][j] = d;
            bx_r[i][j] = vr;
            bx_i[i][j] = vi;
        }
    }
    // 3. the skew lines take this step's word
    for (int i = R - 1; i >= 0; --i) {
#pragma HLS UNROLL
        for (int k = i; k > 0; --k) {
#pragma HLS UNROLL
            xd_r[i][k] = xd_r[i][k - 1];
            xd_i[i][k] = xd_i[i][k - 1];
            xd_v[i][k] = xd_v[i][k - 1];
            xd_f[i][k] = xd_f[i][k - 1];
            xd_d[i][k] = xd_d[i][k - 1];
        }
        xd_r[i][0] = er[i];
        xd_i[i][0] = ei[i];
        xd_v[i][0] = got;
        xd_f[i][0] = got && w[XW + BWD];
        xd_d[i][0] = w[XW + BWD + 1];
    }
    for (int j = C - 1; j >= 0; --j) {
#pragma HLS UNROLL
        for (int k = j; k > 0; --k) {
#pragma HLS UNROLL
            bd_r[j][k] = bd_r[j][k - 1];
            bd_i[j][k] = bd_i[j][k - 1];
        }
        bd_r[j][0] = fr[j];
        bd_i[j][0] = fi[j];
    }
}

// HLSARRAY: the drain's merge -- the even and odd chains' groups in the drain order (per tile, its
// rows in turn), one a firing, onto the collector's stream; a credit back to the array each G groups.
template <int R, int C, int L, int FID, int NT>
static void systolic_engine_merge_task(
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& s_even,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& s_odd,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& m_out,
    hls::stream<ap_uint<8> >& credit) {
    const int G = R * C / L;
GROUPS:
    for (int k = 0; k < G; ++k) {
#pragma HLS PIPELINE II = 1
        const bool odd = R >= 2 && ((k % R) % 2 == 1);
        m_out.write(odd ? s_odd.read() : s_even.read());
    }
    credit.write(1);
}

// HLSROWS (O_HLSROWS, plans/systolic_core_v2.md candidate (a)): HLSARRAY's array split into row groups,
// NR rows each, one free-running task a group -- each its own control (its stages' valid registers reach
// only its rows) -- linked by a word a step: the raw edge values the group took (its X lanes, FLAG,
// DRAIN, whether there was a word), the B values its last row used, and its last two rows' chain
// registers.  A link delays everything crossing it alike, so row i of group g is delayed i - g steps
// locally (not i) and the chain keeps its two rows a step.
template <class A_T, class BA_T, class ACC_T, int R, int C, int L>
struct rows_link {
    static const int XW = 2 * A_T::width * R, BW = 2 * BA_T::width * C, GW = 2 * ACC_T::width * L;
    static const int W = 8 * ((XW + 3 + BW + 2 * (GW + 1) + 7) / 8);
    typedef ap_uint<W> type;
};

template <int R, int C, int L, int FID, int G, int NR>
struct rows_core {
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::a_t a_t;
    typedef typename TR::ba_t ba_t;
    typedef typename TR::acc_t acc_t;
    typedef rows_link<a_t, ba_t, acc_t, R, C, L> LK;
    static const int R0 = G * NR, CG = C / L, XW = LK::XW, BWD = LK::BW, GW = LK::GW;
    // One step of rows R0 .. R0 + NR - 1.  In: the raw edge values (x lanes, valid, flag, drain), the
    // B values the row above used (bin), the chain registers of rows R0 - 2, R0 - 1 (hin, a register a
    // parity).  Out: the B values the last row used, the last two rows' chain registers (after the step).
    static void step(const ap_uint<XW>& xw, bool v_in, bool f_in, bool d_in, const ba_t bin_r[C],
                     const ba_t bin_i[C], const acc_t hin_r[2][L], const acc_t hin_i[2][L],
                     const bool hin_v[2], ba_t bout_r[C], ba_t bout_i[C], acc_t hout_r[2][L],
                     acc_t hout_i[2][L], bool hout_v[2]) {
#pragma HLS INLINE
        static a_t xd_r[NR][R], xd_i[NR][R];
        static bool xd_v[NR][R], xd_f[NR][R], xd_d[NR][R];
        static a_t ax_r[NR][C], ax_i[NR][C];
        static bool ax_v[NR][C], ax_f[NR][C], ax_d[NR][C];
        static ba_t bx_r[NR][C], bx_i[NR][C];
        static acc_t acc_r[NR][C], acc_i[NR][C], sh_r[NR][C], sh_i[NR][C];
        static bool ld[NR][C];
        static acc_t h_r[NR][L], h_i[NR][L];
        static bool hv[NR];
#pragma HLS ARRAY_PARTITION variable = xd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_v complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_f complete dim = 0
#pragma HLS ARRAY_PARTITION variable = xd_d complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_v complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_f complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ax_d complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bx_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = acc_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = acc_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = sh_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ld complete dim = 0
#pragma HLS ARRAY_PARTITION variable = h_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = h_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hv complete dim = 0
#pragma HLS reset variable = xd_f
#pragma HLS reset variable = xd_v
#pragma HLS reset variable = ax_f
#pragma HLS reset variable = ax_v
#pragma HLS reset variable = ld
#pragma HLS reset variable = hv
        a_t er[R], ei[R];
#pragma HLS ARRAY_PARTITION variable = er complete
#pragma HLS ARRAY_PARTITION variable = ei complete
        wf_lanes::unpack<a_t, R>(xw, er, ei);
        // 1. the drain chain (two rows a step; rows R0, R0 + 1 from the link)
        for (int r = NR - 1; r >= 0; --r) {
#pragma HLS UNROLL
            bool any = false;
            int g = 0;
            for (int cg = 0; cg < CG; ++cg) {
#pragma HLS UNROLL
                if (ld[r][cg * L + L - 1]) {
                    any = true;
                    g = cg;
                }
            }
            if (any) {
                for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                    h_r[r][l] = sh_r[r][g * L + l];
                    h_i[r][l] = sh_i[r][g * L + l];
                }
                hv[r] = true;
            } else if (r >= 2) {
                for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                    h_r[r][l] = h_r[r - 2][l];
                    h_i[r][l] = h_i[r - 2][l];
                }
                hv[r] = hv[r - 2];
            } else {
                const int p = (R0 + r) % 2;   // the link's register of this row's parity
                for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                    h_r[r][l] = hin_r[p][l];
                    h_i[r][l] = hin_i[p][l];
                }
                hv[r] = R0 >= 2 && hin_v[p];
            }
        }
        // 2. the elements
        for (int r = NR - 1; r >= 0; --r) {
#pragma HLS UNROLL
            for (int j = C - 1; j >= 0; --j) {
#pragma HLS UNROLL
                const int D = R0 + r - G;     // the row's local delay
                const a_t ar = j == 0 ? xd_r[r][D] : ax_r[r][j - 1];
                const a_t ai = j == 0 ? xd_i[r][D] : ax_i[r][j - 1];
                const bool v = j == 0 ? xd_v[r][D] : ax_v[r][j - 1];
                const bool f = j == 0 ? xd_f[r][D] : ax_f[r][j - 1];
                const bool d = j == 0 ? xd_d[r][D] : ax_d[r][j - 1];
                const ba_t vr = r == 0 ? bin_r[j] : bx_r[r - 1][j];
                const ba_t vi = r == 0 ? bin_i[j] : bx_i[r - 1][j];
                acc_t pr = 0, pi = 0;
                if (v) {
                    pr = ar * vr - ai * vi;
                    pi = ar * vi + ai * vr;
                }
                acc_t base_r = acc_r[r][j], base_i = acc_i[r][j];
                if (f) {
                    sh_r[r][j] = acc_r[r][j];
                    sh_i[r][j] = acc_i[r][j];
                    base_r = 0;
                    base_i = 0;
                }
                acc_r[r][j] = base_r + pr;
                acc_i[r][j] = base_i + pi;
                ld[r][j] = f && d;
                ax_r[r][j] = ar;
                ax_i[r][j] = ai;
                ax_v[r][j] = v;
                ax_f[r][j] = f;
                ax_d[r][j] = d;
                bx_r[r][j] = vr;
                bx_i[r][j] = vi;
            }
        }
        // 3. the local skew lines take this step's raw values
        for (int r = NR - 1; r >= 0; --r) {
#pragma HLS UNROLL
            const int D = R0 + r - G;
            for (int k = D; k > 0; --k) {
#pragma HLS UNROLL
                xd_r[r][k] = xd_r[r][k - 1];
                xd_i[r][k] = xd_i[r][k - 1];
                xd_v[r][k] = xd_v[r][k - 1];
                xd_f[r][k] = xd_f[r][k - 1];
                xd_d[r][k] = xd_d[r][k - 1];
            }
            xd_r[r][0] = er[R0 + r];
            xd_i[r][0] = ei[R0 + r];
            xd_v[r][0] = v_in;
            xd_f[r][0] = v_in && f_in;
            xd_d[r][0] = d_in;
        }
        // the link out: the last row's B, the last two rows' chain registers
        for (int j = 0; j < C; ++j) {
#pragma HLS UNROLL
            bout_r[j] = bx_r[NR - 1][j];
            bout_i[j] = bx_i[NR - 1][j];
        }
        for (int q = 0; q < 2; ++q) {
#pragma HLS UNROLL
            const int r = NR - 2 + q;
            const int p = (R0 + r) % 2;
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                hout_r[p][l] = r >= 0 ? h_r[r < 0 ? 0 : r][l] : acc_t(0);
                hout_i[p][l] = r >= 0 ? h_i[r < 0 ? 0 : r][l] : acc_t(0);
            }
            hout_v[p] = r >= 0 && hv[r < 0 ? 0 : r];
        }
    }
    static typename LK::type pack(const ap_uint<XW>& xw, bool v, bool f, bool d, const ba_t br[C],
                                  const ba_t bi[C], const acc_t hr[2][L], const acc_t hi[2][L],
                                  const bool hv[2]) {
#pragma HLS INLINE
        typename LK::type w = 0;
        w.range(XW - 1, 0) = xw;
        w[XW] = v;
        w[XW + 1] = f;
        w[XW + 2] = d;
        w.range(XW + 3 + BWD - 1, XW + 3) = wf_lanes::pack<ba_t, C>(br, bi);
        for (int q = 0; q < 2; ++q) {
#pragma HLS UNROLL
            const int b0 = XW + 3 + BWD + q * (GW + 1);
            w.range(b0 + GW - 1, b0) = wf_lanes::pack<acc_t, L>(hr[q], hi[q]);
            w[b0 + GW] = hv[q];
        }
        return w;
    }
    static void unpack(const typename LK::type& w, ap_uint<XW>& xw, bool& v, bool& f, bool& d,
                       ba_t br[C], ba_t bi[C], acc_t hr[2][L], acc_t hi[2][L], bool hv[2]) {
#pragma HLS INLINE
        xw = w.range(XW - 1, 0);
        v = w[XW];
        f = w[XW + 1];
        d = w[XW + 2];
        wf_lanes::unpack<ba_t, C>(w.range(XW + 3 + BWD - 1, XW + 3), br, bi);
        for (int q = 0; q < 2; ++q) {
#pragma HLS UNROLL
            const int b0 = XW + 3 + BWD + q * (GW + 1);
            wf_lanes::unpack<acc_t, L>(w.range(b0 + GW - 1, b0), hr[q], hi[q]);
            hv[q] = w[b0 + GW];
        }
    }
};

// The first group: the feeder's edge words (gated by the credits), the column skew, the link out.
template <int R, int C, int L, int FID, int NT, int NR>
static void systolic_engine_rows0_task(
    hls::stream<typename wf_engine::edge_word<typename wf_systolic_traits<FID>::a_t,
                                              typename wf_systolic_traits<FID>::ba_t, R, C>::type>& s_in,
    hls::stream<ap_uint<8> >& credit,
    hls::stream<typename rows_link<typename wf_systolic_traits<FID>::a_t, typename wf_systolic_traits<FID>::ba_t,
                                   typename wf_systolic_traits<FID>::acc_t, R, C, L>::type>& m_link) {
#pragma HLS PIPELINE II = 1 style = frp
    typedef rows_core<R, C, L, FID, 0, NR> RC;
    typedef typename RC::a_t a_t;
    typedef typename RC::ba_t ba_t;
    typedef typename RC::acc_t acc_t;
    typedef wf_engine::edge_word<a_t, ba_t, R, C> EW;
    static ap_uint<8> cred = NT;
#pragma HLS reset variable = cred
    static ba_t bd_r[C][C], bd_i[C][C];
#pragma HLS ARRAY_PARTITION variable = bd_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = bd_i complete dim = 0
    typename EW::type w = 0;
    bool got = false;
    if (cred != 0) got = s_in.read_nb(w);
    ap_uint<8> tok;
    const bool give = credit.read_nb(tok);
    const bool take = got && w[EW::XW + EW::BW] && w[EW::XW + EW::BW + 1];
    cred = cred - (take ? 1 : 0) + (give ? 1 : 0);
    ba_t bin_r[C], bin_i[C], fr[C], fi[C], bo_r[C], bo_i[C];
    acc_t hz_r[2][L], hz_i[2][L], ho_r[2][L], ho_i[2][L];
    bool hz_v[2] = {false, false}, ho_v[2];
#pragma HLS ARRAY_PARTITION variable = bin_r complete
#pragma HLS ARRAY_PARTITION variable = bin_i complete
#pragma HLS ARRAY_PARTITION variable = fr complete
#pragma HLS ARRAY_PARTITION variable = fi complete
#pragma HLS ARRAY_PARTITION variable = bo_r complete
#pragma HLS ARRAY_PARTITION variable = bo_i complete
#pragma HLS ARRAY_PARTITION variable = hz_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hz_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_i complete dim = 0
    for (int q = 0; q < 2; ++q) {
#pragma HLS UNROLL
        for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
            hz_r[q][l] = 0;
            hz_i[q][l] = 0;
        }
    }
    wf_lanes::unpack<ba_t, C>(w.range(EW::XW + EW::BW - 1, EW::XW), fr, fi);
    for (int j = 0; j < C; ++j) {
#pragma HLS UNROLL
        bin_r[j] = bd_r[j][j];
        bin_i[j] = bd_i[j][j];
    }
    const ap_uint<RC::XW> xw = w.range(EW::XW - 1, 0);
    const bool f = w[EW::XW + EW::BW], d = w[EW::XW + EW::BW + 1];
    RC::step(xw, got, f, d, bin_r, bin_i, hz_r, hz_i, hz_v, bo_r, bo_i, ho_r, ho_i, ho_v);
    for (int j = C - 1; j >= 0; --j) {
#pragma HLS UNROLL
        for (int k = j; k > 0; --k) {
#pragma HLS UNROLL
            bd_r[j][k] = bd_r[j][k - 1];
            bd_i[j][k] = bd_i[j][k - 1];
        }
        bd_r[j][0] = fr[j];
        bd_i[j][0] = fi[j];
    }
    m_link.write_nb(RC::pack(xw, got, f, d, bo_r, bo_i, ho_r, ho_i, ho_v));
}

// A middle group: the link in, the link out.
template <int R, int C, int L, int FID, int G, int NR>
static void systolic_engine_rows_task(
    hls::stream<typename rows_link<typename wf_systolic_traits<FID>::a_t, typename wf_systolic_traits<FID>::ba_t,
                                   typename wf_systolic_traits<FID>::acc_t, R, C, L>::type>& s_link,
    hls::stream<typename rows_link<typename wf_systolic_traits<FID>::a_t, typename wf_systolic_traits<FID>::ba_t,
                                   typename wf_systolic_traits<FID>::acc_t, R, C, L>::type>& m_link) {
#pragma HLS PIPELINE II = 1 style = frp
    typedef rows_core<R, C, L, FID, G, NR> RC;
    typedef typename RC::ba_t ba_t;
    typedef typename RC::acc_t acc_t;
    typename RC::LK::type w = 0;
    s_link.read_nb(w);   // nothing yet (after a reset): a bubble, no chain
    ap_uint<RC::XW> xw;
    bool v, f, d, hv[2], ho_v[2];
    ba_t br[C], bi[C], bo_r[C], bo_i[C];
    acc_t hr[2][L], hi[2][L], ho_r[2][L], ho_i[2][L];
#pragma HLS ARRAY_PARTITION variable = br complete
#pragma HLS ARRAY_PARTITION variable = bi complete
#pragma HLS ARRAY_PARTITION variable = bo_r complete
#pragma HLS ARRAY_PARTITION variable = bo_i complete
#pragma HLS ARRAY_PARTITION variable = hr complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hi complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_i complete dim = 0
    RC::unpack(w, xw, v, f, d, br, bi, hr, hi, hv);
    RC::step(xw, v, f, d, br, bi, hr, hi, hv, bo_r, bo_i, ho_r, ho_i, ho_v);
    m_link.write_nb(RC::pack(xw, v, f, d, bo_r, bo_i, ho_r, ho_i, ho_v));
}

// The last group: the link in, the chains' ends out.
template <int R, int C, int L, int FID, int G, int NR>
static void systolic_engine_rowsz_task(
    hls::stream<typename rows_link<typename wf_systolic_traits<FID>::a_t, typename wf_systolic_traits<FID>::ba_t,
                                   typename wf_systolic_traits<FID>::acc_t, R, C, L>::type>& s_link,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& m_even,
    hls::stream<typename wf_engine::group_word<typename wf_systolic_traits<FID>::acc_t, L>::type>& m_odd) {
#pragma HLS PIPELINE II = 1 style = frp
    typedef rows_core<R, C, L, FID, G, NR> RC;
    typedef typename RC::ba_t ba_t;
    typedef typename RC::acc_t acc_t;
    typename RC::LK::type w = 0;
    s_link.read_nb(w);
    ap_uint<RC::XW> xw;
    bool v, f, d, hv[2], ho_v[2];
    ba_t br[C], bi[C], bo_r[C], bo_i[C];
    acc_t hr[2][L], hi[2][L], ho_r[2][L], ho_i[2][L];
#pragma HLS ARRAY_PARTITION variable = br complete
#pragma HLS ARRAY_PARTITION variable = bi complete
#pragma HLS ARRAY_PARTITION variable = bo_r complete
#pragma HLS ARRAY_PARTITION variable = bo_i complete
#pragma HLS ARRAY_PARTITION variable = hr complete dim = 0
#pragma HLS ARRAY_PARTITION variable = hi complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = ho_i complete dim = 0
    RC::unpack(w, xw, v, f, d, br, bi, hr, hi, hv);
    // the chains' ends as they stand before this step (the registers the step reads), as HLSARRAY
    // writes h[LE] / h[LO] before shifting
    static acc_t pe_r[2][L], pe_i[2][L];
    static bool pe_v[2];
#pragma HLS ARRAY_PARTITION variable = pe_r complete dim = 0
#pragma HLS ARRAY_PARTITION variable = pe_i complete dim = 0
#pragma HLS ARRAY_PARTITION variable = pe_v complete dim = 0
#pragma HLS reset variable = pe_v
    if (pe_v[0]) m_even.write_nb(wf_lanes::pack<acc_t, L>(pe_r[0], pe_i[0]));
    if (R >= 2 && pe_v[1]) m_odd.write_nb(wf_lanes::pack<acc_t, L>(pe_r[1], pe_i[1]));
    RC::step(xw, v, f, d, br, bi, hr, hi, hv, bo_r, bo_i, ho_r, ho_i, ho_v);
    for (int q = 0; q < 2; ++q) {
#pragma HLS UNROLL
        for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
            pe_r[q][l] = ho_r[q][l];
            pe_i[q][l] = ho_i[q][l];
        }
        pe_v[q] = ho_v[q];
    }
}

#endif  // WF_SYSTOLIC_ENGINE_CORE_TASK_H
