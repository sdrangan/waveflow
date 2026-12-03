// systolic_engine_core_task.h -- the systolic engine's core, in its two realizations, and the collectors
// that turn its output into C blocks (plans/systolic_core_v2.md).
//
//   PMAX 1 (every engine without a partial-sum store): the array is hand-written RTL beside the HLS,
//     waveflow/build/rtl/systolic_array.v -- no stall, clear or mux reaches the whole array, so its timing
//     does not grow with R x C.  Here: its FEEDER (systolic_engine_array_feed_task: the job's control, the X
//     and B blocks, one edge word a step) and its COLLECTOR (systolic_engine_collect_acc_task: the exact
//     sums, rounded once); the words' layout (wf_engine::edge_word / group_word) is the RTL's contract.
//     The array's C++ model, for C simulation (systolic_engine_array_task + _merge_task), is at the end.
//   PMAX > 1: the array in HLS, systolic_engine_core_task below, with its partial-sum store (until the
//     RTL element holds the store, Phase 2b).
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
// systolic_engine_collect_task: one job per firing; per output, the m n / L groups off c_in in the
// core's drain order (row tiles, column tiles, diagonals), each into its place in a C block.
//
// Python twins: waveflow.linalg.systolic_engine.EngineCore / EngineCollect (PMAX > 1), EngineFeed /
// EngineCollectAcc / SystolicArray (PMAX 1).  Types: wf_systolic_traits<FID>.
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

// PMAX 1: the array is hand-written RTL beside the HLS (waveflow/build/rtl/systolic_array.v); the core
// is its FEEDER (systolic_engine_array_feed_task) and the collector rounds what the array returns
// (systolic_engine_collect_acc_task).  The two meet the array on two streams of words whose layout
// is the RTL's contract, defined here once:
//   the EDGE WORD (feeder -> array), from bit 0: the X lanes (R lanes of a_t, lane i row i's value),
//   the B lanes (C lanes of ba_t, conj(B) applied), FLAG (a tile starts with this step's values),
//   DRAIN (the tile that ends goes to C), zeros to a whole byte;
//   the GROUP WORD (array -> collector): L lanes of acc_t, one group's exact sums, in the central
//   drain's order (per tile, dn = i + cg R), zeros to a whole byte.
// A lane is a complex value, real low; the lanes go in and out of a word through the generated array
// utils, wf_systolic_traits<FID>::a_lanes / ba_lanes / acc_lanes (waveflow.linalg.formats, rendered at
// Pmax 1).  The words pass ap_int's default 1,024 bits: wf_apint.h, first in every translation unit.
template <int FID, int R, int C>
struct edge_word {
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::a_lanes::value_type xa_t;    // a lane of X
    typedef typename TR::ba_lanes::value_type xb_t;   // a lane of conj(B)
    static const int XW = 2 * xa_t::value_type::width * R, BW = 2 * xb_t::value_type::width * C;
    static const int W = 8 * ((XW + BW + 2 + 7) / 8);
    static_assert(W <= AP_INT_MAX_W, "the edge word is wider than AP_INT_MAX_W: include wf_apint.h first");
    typedef ap_uint<W> type;
    typedef ap_uint<XW> x_word;                       // X's lanes (TR::a_lanes::set / get)
    typedef ap_uint<BW> b_word;                       // B's lanes (TR::ba_lanes::set / get)
    // the word: X's lanes, B's lanes, FLAG, DRAIN
    static type make(const x_word& xw, const b_word& bw, bool flag, bool drain) {
#pragma HLS INLINE
        ap_uint<W - XW - BW> fl = 0;
        fl[0] = flag;
        fl[1] = drain;
        return (fl, bw, xw);
    }
    // make's inverse
    static void split(const type& w, x_word& xw, b_word& bw, bool& flag, bool& drain) {
#pragma HLS INLINE
        xw = w(XW - 1, 0);
        bw = w(XW + BW - 1, XW);
        flag = w[XW + BW];
        drain = w[XW + BW + 1];
    }
};
template <int FID, int L>
struct group_word {
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::acc_lanes::value_type lane_t;   // a lane of exact sums
    static const int GW = 2 * lane_t::value_type::width * L;
    static const int W = 8 * ((GW + 7) / 8);
    static_assert(W <= AP_INT_MAX_W, "the group word is wider than AP_INT_MAX_W: include wf_apint.h first");
    typedef ap_uint<W> type;
    typedef ap_uint<GW> lanes_word;                       // the L lanes (TR::acc_lanes::set / get)
    static type make(const lanes_word& g) {
#pragma HLS INLINE
        return type(g);
    }
    static lanes_word lanes(const type& w) {
#pragma HLS INLINE
        return w;
    }
};
// The RTL array's tile period: the core's, and more than C - L steps, so a row's last group of a
// tile and its first of the next never load its drain register at once (R < L only; R = L gives
// R C / L = C already).
static inline int rtl_period(int kp, int G, int L, int C) {
    return imax(imax(kp, G), imax(L, C - L + 1));
}

}  // namespace wf_engine

template <int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int FORM, int SD, int LW,
          int FID, int GID = 0>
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
    const int TMAX = (MMAX / R) * (NMAX / C), G = R * C / L;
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

    // the partial sums of every tile of one output, between its panels (all within this firing)
    acc_t accs_r[TMAX][R][C], accs_i[TMAX][R][C];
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
    for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
        for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
            acc_r[i][jj] = 0;
            acc_i[i][jj] = 0;
            sh_r[i][jj] = 0;
            sh_i[i][jj] = 0;
            ax_r[i][jj] = 0;
            ax_i[i][jj] = 0;
            bx_r[i][jj] = 0;
            bx_i[i][jj] = 0;
            fl[i][jj] = false;
            pv[i][jj] = wf_engine::S_ZERO;
            qt[i][jj] = 0;
        }
        for (int d = 0; d < R; ++d) {
#pragma HLS UNROLL
            xd_r[i][d] = 0;
            xd_i[i][d] = 0;
            xd_f[i][d] = false;
            xd_v[i][d] = wf_engine::S_ZERO;
            xd_q[i][d] = 0;
        }
    }
    for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
        for (int d = 0; d < C; ++d) {
#pragma HLS UNROLL
            bd_r[jj][d] = 0;
            bd_i[jj][d] = 0;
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
            const int steps = TP + (lastp ? 0 : gap) + (run_out ? L + G : 0);
            cnt_t kk = 0, ct = 0, rt = 0;
            ap_uint<8> q = 0;  // the edge: tile q (row tile rt, column tile ct), tile step kk
        STEP:
            for (int t = 0; t < steps; ++t) {
#pragma HLS LOOP_TRIPCOUNT max = (MMAX / R) * (NMAX / C) * KMAX + 3 * KMAX
#pragma HLS PIPELINE II = 1
                const bool real = t < TP;  // a tile step; past it, the gap or the empty tile
                const bool start = (real && kk == 0) || (run_out && t == TP);
                // 1. the drain, before the elements overwrite any shadow
                if (qu_on && qu_wait == 0) {
                    ac_on = true;
                    ac_dest = qu_dest;
                    ac_q = qu_q;
                    ac_adj = qu_adj;
                    dn = 0;
                    qu_on = false;
                } else if (qu_on) {
                    --qu_wait;
                }
                if (ac_on) {
                    const int i = dn % R, cg = dn / R;  // the group of diagonal dn (R <= L)
                    if (ac_dest == wf_engine::D_C) {
                        c_t re[L], im[L];
                        for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                            const acc_t v = sh_i[i][cg * L + l];
                            if (GID != 0 && to_cg) {  // GRAM's register, its bits carried as c_t's
                                const cg_t qr = sh_r[i][cg * L + l];
                                const cg_t qi = ac_adj ? acc_t(-v) : v;
                                re[l].range() = qr.range();
                                im[l].range() = qi.range();
                            } else {
                                re[l] = sh_r[i][cg * L + l];     // q_c: the one rounding
                                im[l] = ac_adj ? acc_t(-v) : v;  // conj before the rounding
                            }
                        }
                        c_out.write(wf_lanes::pack<c_t, L>(re, im));
                    } else if (ac_dest == wf_engine::D_ACC) {
                        for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                            accs_r[ac_q][i][cg * L + l] = sh_r[i][cg * L + l];
                            accs_i[ac_q][i][cg * L + l] = sh_i[i][cg * L + l];
                        }
                    }
                    if (dn == G - 1) {
                        ac_on = false;
                    } else {
                        ++dn;
                    }
                }
                if (start) {  // the tile before the one started now drains L steps from now
                    qu_on = true;
                    qu_wait = L - 1;
                    qu_dest = pn_dest;
                    qu_q = pn_q;
                    qu_adj = pn_adj;
                    pn_dest = !real  ? wf_engine::D_NONE
                              : lastp ? wf_engine::D_C
                              : lone  ? wf_engine::D_NONE
                                      : wf_engine::D_ACC;
                    pn_q = q;
                    pn_adj = adj;
                }
                // 2. the edges: this step's values for every row and column, into the delay lines
                const bool rd = real && kk < kp;
                for (int i = R - 1; i >= 0; --i) {
#pragma HLS UNROLL
                    for (int d = i; d > 0; --d) {
#pragma HLS UNROLL
                        xd_r[i][d] = xd_r[i][d - 1];
                        xd_i[i][d] = xd_i[i][d - 1];
                        xd_f[i][d] = xd_f[i][d - 1];
                        xd_v[i][d] = xd_v[i][d - 1];
                        xd_q[i][d] = xd_q[i][d - 1];
                    }
                    a_t ar = 0, ai = 0;
                    if (rd) wf_lanes::get<a_t, 1>(a[rt * R + i][kk], 0, ar, ai);
                    xd_r[i][0] = ar;
                    xd_i[i][0] = ai;
                    xd_f[i][0] = start;
                    xd_v[i][0] = (!real || first) ? wf_engine::S_ZERO
                                 : lone               ? wf_engine::S_KEEP
                                                      : wf_engine::S_STORE;
                    xd_q[i][0] = q;
                }
                for (int jj = C - 1; jj >= 0; --jj) {
#pragma HLS UNROLL
                    for (int d = jj; d > 0; --d) {
#pragma HLS UNROLL
                        bd_r[jj][d] = bd_r[jj][d - 1];
                        bd_i[jj][d] = bd_i[jj][d - 1];
                    }
                    ba_t vr = 0, vi = 0;
                    if (rd) {
                        b_t br, bi;
                        wf_lanes::get<b_t, 1>(b[kk][ct][jj / LW][jj % LW], 0, br, bi);
                        vr = br;
                        vi = adj ? ba_t(-ba_t(bi)) : ba_t(bi);  // conj(B) as it enters
                    }
                    bd_r[jj][0] = vr;
                    bd_i[jj][0] = vi;
                }
                // 3. the elements, last first, so each reads its neighbours' values from the step before
                for (int i = R - 1; i >= 0; --i) {
#pragma HLS UNROLL
                    for (int jj = C - 1; jj >= 0; --jj) {
#pragma HLS UNROLL
                        a_t ar, ai;
                        ba_t vr, vi;
                        bool f;
                        ap_uint<2> v;
                        ap_uint<8> qq;
                        if (jj == 0) {
                            ar = xd_r[i][i];
                            ai = xd_i[i][i];
                            f = xd_f[i][i];
                            v = xd_v[i][i];
                            qq = xd_q[i][i];
                        } else {
                            ar = ax_r[i][jj - 1];
                            ai = ax_i[i][jj - 1];
                            f = fl[i][jj - 1];
                            v = pv[i][jj - 1];
                            qq = qt[i][jj - 1];
                        }
                        if (i == 0) {
                            vr = bd_r[jj][jj];
                            vi = bd_i[jj][jj];
                        } else {
                            vr = bx_r[i - 1][jj];
                            vi = bx_i[i - 1][jj];
                        }
                        acc_t pr = 0, pi = 0;
                        if (FORM == 3) {
                            p_t re3, im3;
                            complex_utils::cmult3_parts(ar, ai, vr, vi, re3, im3);
                            pr = re3;
                            pi = im3;
                        } else {
                            pr = ar * vr - ai * vi;
                            pi = ar * vi + ai * vr;
                        }
                        // a new tile starts from zero, from its partial sum in the store, or (one
                        // tile) from the sum it holds; one adder
                        acc_t base_r = acc_r[i][jj], base_i = acc_i[i][jj];
                        if (f) {
                            sh_r[i][jj] = acc_r[i][jj];
                            sh_i[i][jj] = acc_i[i][jj];
                            if (v == wf_engine::S_STORE) {
                                base_r = accs_r[qq][i][jj];
                                base_i = accs_i[qq][i][jj];
                            } else if (v == wf_engine::S_ZERO) {
                                base_r = 0;
                                base_i = 0;
                            }
                        }
                        acc_r[i][jj] = base_r + pr;
                        acc_i[i][jj] = base_i + pi;
                        ax_r[i][jj] = ar;
                        ax_i[i][jj] = ai;
                        fl[i][jj] = f;
                        pv[i][jj] = v;
                        qt[i][jj] = qq;
                        bx_r[i][jj] = vr;
                        bx_i[i][jj] = vi;
                    }
                }
                // 4. the edge counters (tiles: row tiles outer, column tiles inner)
                if (real) {
                    if (kk == P - 1) {
                        kk = 0;
                        ++q;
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
}

// PMAX 1: the RTL array's feeder.  One firing is one job, as the core's: per output, per panel, it holds
// the X and B blocks and sends the array one edge word a step -- row i's X[rt R + i][kk] and column
// j's B[kk][ct C + j] for every tile (row tiles outer), FLAG on each tile's first step, DRAIN on every
// FLAG but the job's first (the tile before it is the last job's empty one) -- then the run-out: a
// FLAG that drains the job's last tile and L - 1 empty steps (the next FLAG must come L steps later).
// The array steps on its own between words; the feeder decides only what goes in.  PMAX 1 (no store).
template <int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int FORM, int SD, int LW,
          int FID>
static void systolic_engine_array_feed_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::a_t, 1>::type
                              [MMAX][KMAX],
                          SD>& a_blk,
    hls::stream_of_blocks<typename wf_lanes::group<typename wf_systolic_traits<FID>::b_t, 1>::type
                              [KMAX][NMAX / C][C / LW][LW],
                          SD>& b_blk,
    hls::stream<ap_uint<64> >& col_job,
    hls::stream<typename wf_engine::edge_word<FID, R, C>::type>& e_out) {
    typedef wf_systolic_traits<FID> TR;
    typedef typename wf_lanes::group<typename TR::a_t, 1>::type ae_t;
    typedef typename wf_lanes::group<typename TR::b_t, 1>::type be_t;
    typedef typename TR::a_t a_t;
    typedef typename TR::b_t b_t;
    typedef typename TR::ba_t ba_t;
    typedef wf_engine::edge_word<FID, R, C> EW;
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
            typename EW::x_word xw = 0;
            typename EW::b_word bw = 0;
            for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
                a_t ar = 0, ai = 0;
                if (rd) wf_lanes::get<a_t, 1>(a[rt * R + i][kk], 0, ar, ai);
                TR::a_lanes::template set<EW::XW>(xw, i, typename EW::xa_t(ar, ai));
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
                TR::ba_lanes::template set<EW::BW>(bw, jj, typename EW::xb_t(vr, vi));
            }
            e_out.write(EW::make(xw, bw, start, drain));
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

// PMAX 1: the RTL array's collector.  As systolic_engine_collect_task, the groups placed in the C block in
// the drain order; each arrives as the array's exact sums and is rounded here, once: to c_t, or for
// GRAM with GID to cg_t (its bits carried as c_t's), the imaginary sum negated first for MUL_AH and
// GRAM (Aᴴ B = conj(X conj(B))).
template <int WBW, int MMAX, int KMAX, int NMAX, int PMAX, int L, int R, int C, int SD, int FID,
          int GID = 0>
static void systolic_engine_collect_acc_task(
    hls::stream<ap_uint<64> >& job_in,
    hls::stream<typename wf_engine::group_word<FID, L>::type>& a_in,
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
    typedef wf_engine::group_word<FID, L> GWD;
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
            c_t re[L], im[L];
#pragma HLS ARRAY_PARTITION variable = re complete
#pragma HLS ARRAY_PARTITION variable = im complete
            const typename GWD::lanes_word g = GWD::lanes(a_in.read());
            for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
                const typename GWD::lane_t sl = TR::acc_lanes::template get<GWD::GW>(g, l);
                const acc_t u = sl.real(), v = sl.imag();    // the exact sums: the same bits
                if (GID != 0 && to_cg) {  // GRAM's register, its bits carried as c_t's
                    const cg_t qr = u;
                    const cg_t qi = adj ? acc_t(-v) : v;
                    re[l].range() = qr.range();
                    im[l].range() = qi.range();
                } else {
                    re[l] = u;                       // q_c: the one rounding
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

// The RTL array's C++ model (core option hls_array; plans/systolic_core_v2.md): systolic_array.v's
// design as HLS, bit for bit and at the same edge-word and group-word protocol -- the array as the
// static state of a never-exiting free-running task, one step a firing, and a merge task returning the
// credits.  It is what C simulation runs in place of the RTL (examples/systolic/engine_csim.py), and the
// shared vectors tie it, the RTL and matmul.py (tests/linalg/test_systolic_array_vectors.py).  It also
// synthesizes (candidate (b) of Phase 1: +0.105 ns at 16 x 16 against the RTL's +0.364).
//
// systolic_engine_array_task: a step a firing.  An edge word is taken (read_nb) only while a tile of
// results has room (cred > 0); a step without one is a bubble, its values marked invalid by xv.  Row i
// is delayed i steps, column j j steps; the elements as the RTL's (the flag latches the sum into the
// shadow and restarts); the drain a register a row moving two rows a step, its two ends written to
// the even and odd streams (write_nb: the credits keep room).
template <int R, int C, int L, int FID, int NT>
static void systolic_engine_array_task(
    hls::stream<typename wf_engine::edge_word<FID, R, C>::type>& s_in,
    hls::stream<typename wf_engine::group_word<FID, L>::type>& m_even,
    hls::stream<typename wf_engine::group_word<FID, L>::type>& m_odd,
    hls::stream<ap_uint<8> >& credit) {
#pragma HLS PIPELINE II = 1 style = frp
    typedef wf_systolic_traits<FID> TR;
    typedef typename TR::a_t a_t;
    typedef typename TR::ba_t ba_t;
    typedef typename TR::acc_t acc_t;
    typedef wf_engine::edge_word<FID, R, C> EW;
    typedef wf_engine::group_word<FID, L> GWD;
    const int CG = C / L;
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
    typename EW::x_word xw;
    typename EW::b_word bw;
    bool w_flag, w_drain;
    EW::split(w, xw, bw, w_flag, w_drain);
    const bool take = got && w_flag && w_drain;
    cred = cred - (take ? 1 : 0) + (give ? 1 : 0);
    a_t er[R], ei[R];
    ba_t fr[C], fi[C];
#pragma HLS ARRAY_PARTITION variable = er complete
#pragma HLS ARRAY_PARTITION variable = ei complete
#pragma HLS ARRAY_PARTITION variable = fr complete
#pragma HLS ARRAY_PARTITION variable = fi complete
    for (int i = 0; i < R; ++i) {
#pragma HLS UNROLL
        const typename EW::xa_t v = TR::a_lanes::template get<EW::XW>(xw, i);
        er[i] = v.real();
        ei[i] = v.imag();
    }
    for (int jj = 0; jj < C; ++jj) {
#pragma HLS UNROLL
        const typename EW::xb_t v = TR::ba_lanes::template get<EW::BW>(bw, jj);
        fr[jj] = v.real();
        fi[jj] = v.imag();
    }
    // 1. the drain: the chain moves two rows a step; a row loads its group the step after the
    //    group's last lane took a tile bound for C; the chains' ends go out
    typename GWD::lanes_word ge = 0, go = 0;
    for (int l = 0; l < L; ++l) {
#pragma HLS UNROLL
        TR::acc_lanes::template set<GWD::GW>(ge, l, typename GWD::lane_t(h_r[LE][l], h_i[LE][l]));
        TR::acc_lanes::template set<GWD::GW>(go, l, typename GWD::lane_t(h_r[LO][l], h_i[LO][l]));
    }
    if (hv[LE]) m_even.write_nb(GWD::make(ge));
    if (R >= 2) {
        if (hv[LO]) m_odd.write_nb(GWD::make(go));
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
        xd_f[i][0] = got && w_flag;
        xd_d[i][0] = w_drain;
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

// The model's merge -- the even and odd chains' groups in the drain order (per tile, its
// rows in turn), one a firing, onto the collector's stream; a credit back to the array each G groups.
template <int R, int C, int L, int FID, int NT>
static void systolic_engine_merge_task(
    hls::stream<typename wf_engine::group_word<FID, L>::type>& s_even,
    hls::stream<typename wf_engine::group_word<FID, L>::type>& s_odd,
    hls::stream<typename wf_engine::group_word<FID, L>::type>& m_out,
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

#endif  // WF_SYSTOLIC_ENGINE_CORE_TASK_H
