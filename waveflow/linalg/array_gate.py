"""array_gate.py -- one set of vectors, three representations of the systolic array, bit for bit
(``plans/systolic_core_v2.md``, Phase 2a).

The array at ``Pmax`` 1 exists three times: the bit-exact model (:mod:`waveflow.linalg.matmul`, through the
protocol of :mod:`waveflow.linalg.array_protocol`), the hand-written RTL (``waveflow/build/rtl/
systolic_array.v``) and its C++ model (``systolic_engine_array_task`` / ``_merge_task``, what C simulation
runs).  This module ties them:

* :func:`vectors` -- random jobs (``MUL`` and the conjugated ``MUL_AH`` / ``GRAM`` form, outputs of one to
  three tile rows and columns, ``kp`` from 1 to past the period, several outputs a job) as the feeder sends
  them (:func:`~waveflow.linalg.array_protocol.feed_steps`), with random input gaps; the expected groups are
  each tile's exact sums by :func:`~waveflow.linalg.matmul.matmul_exact`, in the drain order;
* :func:`run_rtl` -- the RTL under xsim (Vivado 2025.1), the input gapped and the output back-pressured, or
  neither (``timed``: each group's cycle must then be the RTL's schedule,
  :func:`~waveflow.linalg.array_protocol.exit_cycles`);
* :func:`run_model` -- the C++ model under Vitis HLS C simulation on the same words.

Both write ``out.txt`` and are compared with the vectors' ``exp.txt`` group for group, counts first
(``tests/linalg/test_systolic_array_vectors.py``, ``-m xsi`` and ``-m vitis``).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from waveflow.linalg import matmul as mm
from waveflow.linalg.array_protocol import (
    ArrayShape,
    edge_words,
    feed_steps,
    tile_period,
)
from waveflow.utils.fixputils import Format


def _hex(row) -> str:
    """A word's chunks (low first) as one hexadecimal number."""
    return format(sum(int(c) << (64 * i) for i, c in enumerate(np.atleast_1d(row))), "x")


def vectors(shape: ArrayShape, *, seed: int = 1, n_jobs: int = 4, gaps: float = 0.15) -> dict:
    """Random jobs as the feeder's words, and the expected groups from ``matmul_exact``: ``{"words":
    (n, k) uint64, "gap": (n,) bool (hold the word back a cycle first), "groups": (g, k2) uint64,
    "drain_at": [the word index of each group's draining flag]}``."""
    rng = np.random.default_rng(seed)
    s = shape
    fa = Format(s.AW, s.AW, True)              # stored integers: the scale does not matter to a sum
    amax, bmax = 1 << (s.AW - 1), 1 << (s.BW - 2)   # B one bit narrower: conj(B) fits ba_t
    steps, groups, drain_at = [], [], []
    n_words = 0
    pending = None                                    # the tile whose drain the next flag carries
    for _job in range(int(n_jobs)):
        adj = bool(rng.integers(2))
        mt, nt, nb = (int(x) for x in rng.integers(1, 3, 3))
        kp = int(rng.choice([1, 2, s.L - 1, s.L, 2 * s.L + 3, tile_period(1, s) + 5]))
        m, n = mt * s.R, nt * s.C
        for ob in range(nb):
            X = rng.integers(-amax, amax, (2, m, kp))
            B = rng.integers(-bmax, bmax, (2, kp, n))
            st = feed_steps(s, X[0], X[1], B[0], B[1], kp=kp, adj=adj, first=ob == 0,
                            run_out=ob == nb - 1)
            flags = np.flatnonzero(st[4])
            bi = -B[1] if adj else B[1]
            tiles = [(rt, ct) for rt in range(mt) for ct in range(nt)]
            for t_idx, k in enumerate(flags):
                if st[5][k]:                           # this flag drains the tile before it
                    drain_at += [n_words + int(k)] * s.G
                    groups.append(pending)
                pending = None
                if t_idx < len(tiles):
                    rt, ct = tiles[t_idx]
                    re, im, _ = mm.matmul_exact(X[0][rt * s.R:(rt + 1) * s.R], X[1][rt * s.R:(rt + 1) * s.R], fa,
                                                B[0][:, ct * s.C:(ct + 1) * s.C], bi[:, ct * s.C:(ct + 1) * s.C],
                                                Format(s.BW, s.BW, True))
                    pending = (re, im)
            steps.append(st)
            n_words += len(st[4])
    words = edge_words(s, *(np.concatenate([st[k] for st in steps]) for k in range(6)))
    from waveflow.linalg.array_protocol import ArrayModel

    model = ArrayModel(s)
    gw = np.concatenate([model.group_words(re, im) for re, im in groups]) if groups else \
        np.zeros((0, -(-s.OW // 64)), np.uint64)
    return {"words": words, "gap": rng.random(len(words)) < gaps, "groups": gw, "drain_at": drain_at}


def write_vectors(v: dict, d: Path) -> None:
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "in.txt", "w") as f:
        f.writelines(f"{_hex(w)} {int(g)}\n" for w, g in zip(v["words"], v["gap"]))
    with open(d / "exp.txt", "w") as f:
        f.writelines(f"{_hex(g)}\n" for g in v["groups"])


def _read_out(path: Path) -> list[tuple[int, int]]:
    out = []
    for ln in Path(path).read_text().split("\n"):
        if ln.strip():
            parts = ln.split()
            out.append((int(parts[0], 16), int(parts[1]) if len(parts) > 1 else -1))
    return out


def compare(v: dict, out: list[tuple[int, int]], timed_in: list[int] | None = None,
            shape: ArrayShape | None = None) -> dict:
    """*out* (``(group, cycle)``) against the vectors: the count, every group, and with *timed_in* (each
    word's handshake cycle) each group's cycle against the RTL's schedule."""
    want = [int(_hex(g), 16) for g in v["groups"]]
    if len(out) != len(want):
        raise AssertionError(f"{len(out)} groups out, the model has {len(want)}")
    bad = [i for i, ((g, _c), w) in enumerate(zip(out, want)) if g != w]
    if bad:
        raise AssertionError(f"{len(bad)} groups differ from matmul_exact's, the first at {bad[:4]}")
    res = {"groups": len(out)}
    if timed_in is not None:
        from waveflow.linalg.array_protocol import exit_cycles

        ex = exit_cycles(shape)
        late = []
        for i, ((_g, c), k) in enumerate(zip(out, v["drain_at"])):
            want_c = timed_in[k] + ex[i % shape.G]
            if c != want_c:
                late.append((i, c, want_c))
        if late:
            raise AssertionError(f"{len(late)} groups off the RTL's schedule, the first {late[:3]}")
        res["timed"] = True
    return res


_TB = """`timescale 1ns/1ps
// GENERATED by waveflow/linalg/array_gate.py -- the RTL array on the shared vectors.
module tb;
    localparam integer EW = {EW}, OW = {OW};
    reg clk = 0, rst_n = 0;
    always #2 clk = ~clk;
    reg [EW-1:0] tdata; reg tvalid; wire tready;
    wire [OW-1:0] odata; wire ovalid; reg oready;
    systolic_array #(.R({R}), .C({C}), .L({L}), .AW({AW}), .BW({BW}), .ACCW({ACCW}), .EW(EW), .OW(OW), .NT({NT})) dut (
        .ap_clk(clk), .ap_rst_n(rst_n), .s_in_TDATA(tdata), .s_in_TVALID(tvalid), .s_in_TREADY(tready),
        .m_out_TDATA(odata), .m_out_TVALID(ovalid), .m_out_TREADY(oready));
    integer fi, fo, fa, r, gap, nin, cyc, idle;
    reg [EW-1:0] w;
    reg [31:0] lfsr = 32'h1234567;
    reg have, done;
    reg [1023:0] fin, fout, facc;
    initial begin
        if (!$value$plusargs("IN=%s", fin)) $fatal(1, "no +IN");
        if (!$value$plusargs("OUT=%s", fout)) $fatal(1, "no +OUT");
        if (!$value$plusargs("ACC=%s", facc)) $fatal(1, "no +ACC");
        fi = $fopen(fin, "r"); fo = $fopen(fout, "w"); fa = $fopen(facc, "w");
        tvalid = 0; oready = 0; nin = 0; have = 0; done = 0; idle = 0;
        repeat (5) @(posedge clk);
        rst_n = 1;
        for (cyc = 0; cyc < {MAXCYC} && idle < 400; cyc = cyc + 1) begin
            @(posedge clk);
            if (tvalid && tready) begin have = 0; nin = nin + 1; $fwrite(fa, "%0d\\n", cyc); end
            if (ovalid && oready) begin $fwrite(fo, "%h %0d\\n", odata, cyc); idle = 0; end
            else if (done && !have) idle = idle + 1;
            lfsr = {{lfsr[30:0], lfsr[31] ^ lfsr[21] ^ lfsr[1] ^ lfsr[0]}};
            oready <= {OREADY};
            if (!have && !done) begin
                r = $fscanf(fi, "%h %d\\n", w, gap);
                if (r == 2) have = 1; else done = 1;
            end
            if (have && {GAP}) tvalid <= 0;
            else begin tvalid <= have; tdata <= w; end
        end
        $fclose(fo); $fclose(fa);
        $display("ARRAY_TB: %0d words in", nin);
        $finish;
    end
endmodule
"""


def run_rtl(shape: ArrayShape, v: dict, root: Path, *, timed: bool = False) -> dict:
    """The RTL array on *v* under xsim: gapped input and output back-pressured 1 in 16, or (*timed*)
    neither, its groups then checked against the RTL's schedule too."""
    from waveflow.build.rtl_gen import RTL_SRC_DIR
    from waveflow.scripts.sv_sim import run_sv_sim

    root = Path(root)
    write_vectors(v, root)
    s = shape
    tb = root / "tb.v"
    tb.write_text(_TB.format(EW=s.EW, OW=s.OW, R=s.R, C=s.C, L=s.L, AW=s.AW, BW=s.BW, ACCW=s.ACCW, NT=s.NT,
                             MAXCYC=20 * len(v["words"]) + 10000,
                             OREADY="1'b1" if timed else "(lfsr[3:0] != 0)",
                             GAP="1'b0" if timed else "gap && lfsr[7]"), encoding="utf-8")
    run_sv_sim([RTL_SRC_DIR / "systolic_array.v"], tb, top="tb", sim_dir=root / "sim",
               plusargs={"IN": root / "in.txt", "OUT": root / "out.txt", "ACC": root / "acc.txt"},
               capture_output=True, echo=False)
    acc = [int(x) for x in (root / "acc.txt").read_text().split()]
    if len(acc) != len(v["words"]):
        raise AssertionError(f"the RTL took {len(acc)} of {len(v['words'])} words")
    return compare(v, _read_out(root / "out.txt"), acc if timed else None, shape)


_CPP = """// GENERATED by waveflow/linalg/array_gate.py -- the RTL array's C++ model on the shared vectors.
#include "wf_apint.h"
#include <cstdio>
#include <fstream>
#include <string>
#include "hls_stream.h"
#include "hls_streamofblocks.h"
#include <ap_int.h>
#include "systolic_engine_core_task.h"

static const int R = {R}, C = {C}, L = {L}, FID = {FID}, NT = {NT};
typedef wf_systolic_traits<FID> TR;
typedef wf_engine::edge_word<FID, R, C> EW;
typedef wf_engine::group_word<FID, L> GWD;

static void merge_ready(hls::stream<GWD::type>& ev, hls::stream<GWD::type>& od, hls::stream<GWD::type>& out,
                        hls::stream<ap_uint<8> >& credit) {{
    const int CG = C / L, NE = (R - R / 2) * CG, NO = (R / 2) * CG;
    while ((int)ev.size() >= NE && (int)od.size() >= NO) systolic_engine_merge_task<R, C, L, FID, NT>(ev, od, out, credit);
}}

int main(int argc, char** argv) {{
    const std::string d = argv[1];
    hls::stream<EW::type> s_in;
    hls::stream<GWD::type> ev, od, out;
    hls::stream<ap_uint<8> > credit;
    std::ifstream in(d + "/in.txt");
    std::string hex;
    int gap, n_in = 0;
    long steps = 0;
    while (in >> hex >> gap) {{
        s_in.write(EW::type(hex.c_str(), 16));
        ++n_in;
        while (!s_in.empty()) {{            // a step a firing until the word is taken (credits permitting)
            systolic_engine_array_task<R, C, L, FID, NT>(s_in, ev, od, credit);
            merge_ready(ev, od, out, credit);
            ++steps;
        }}
    }}
    for (int k = 0; k < 8 * (R + C) + 256; ++k) {{   // empty steps: the chains drain
        systolic_engine_array_task<R, C, L, FID, NT>(s_in, ev, od, credit);
        merge_ready(ev, od, out, credit);
    }}
    FILE* f = fopen((d + "/out.txt").c_str(), "w");
    int n_out = 0;
    while (!out.empty()) {{
        GWD::type g = out.read();
        fprintf(f, "%s\\n", g.to_string(16).c_str());
        ++n_out;
    }}
    fclose(f);
    printf("ARRAY_MODEL: %d words in, %d groups out, %ld steps\\n", n_in, n_out, steps);
    return 0;
}}
"""


def run_model(engine, v: dict, root: Path) -> dict:
    """The C++ model (*engine*'s traits: an engine of ``Pmax`` 1) on *v* under Vitis HLS C simulation."""
    from waveflow.build.build import BuildConfig
    from waveflow.build.streamutils import MemMgrStep
    from waveflow.linalg.build import collect_parts, linalg_headers_dag
    from waveflow.linalg import cost
    from waveflow.toolchain import toolchain

    root = Path(root)
    write_vectors(v, root)
    parts = collect_parts(engine)
    dag = linalg_headers_dag(parts.traits, parts.bodies, "include", sorted({32, 64, int(engine.word_bits)}),
                             parts.schemas)
    dag.add(MemMgrStep(output_dir="include"))
    res = dag.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"header generation failed: {bad}")
    s = engine.array_shape
    (root / "model_tb.cpp").write_text(_CPP.format(R=s.R, C=s.C, L=s.L, FID=engine.core_traits.id,
                                                   NT=s.NT), encoding="utf-8")
    inc = f"-I{(root / 'include').as_posix()} -std=c++14"   # the width limit: wf_apint.h, each file's first include
    # a non-template top for the project (C simulation runs the testbench's main)
    (root / "model_top.cpp").write_text(
        '#include "wf_apint.h"\n#include "hls_stream.h"\n#include "hls_streamofblocks.h"\n#include <ap_int.h>\n'
        '#include "systolic_engine_core_task.h"\n'
        f"typedef wf_systolic_traits<{engine.core_traits.id}> TR;\n"
        f"void array_model_top(hls::stream<wf_engine::edge_word<{engine.core_traits.id}, {s.R}, {s.C}>::type>& s_in,\n"
        f"                     hls::stream<wf_engine::group_word<{engine.core_traits.id}, {s.L}>::type>& ev,\n"
        f"                     hls::stream<wf_engine::group_word<{engine.core_traits.id}, {s.L}>::type>& od,\n"
        "                     hls::stream<ap_uint<8> >& credit) {\n"
        f"    systolic_engine_array_task<{s.R}, {s.C}, {s.L}, {engine.core_traits.id}, {s.NT}>"
        "(s_in, ev, od, credit);\n}\n", encoding="utf-8")
    (root / "model.tcl").write_text("\n".join([
        "open_project -reset model_proj", "set_top array_model_top",
        f'add_files {(root / "model_top.cpp").as_posix()} -cflags "{inc}"',
        f'add_files -tb {(root / "model_tb.cpp").as_posix()} -cflags "{inc}"',
        "open_solution -reset solution1 -flow_target vivado", f"set_part {cost.PART}",
        f"create_clock -period {1e9 / cost.CLK_HZ:g}", f'csim_design -argv "{root.as_posix()}"', "exit",
        ""]), encoding="utf-8")
    r = toolchain.run_vitis_hls(root / "model.tcl", work_dir=root, capture_output=True)
    log = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0 or "ARRAY_MODEL" not in log:
        raise RuntimeError(f"the model's C simulation failed:\n{log[-3000:]}")
    return compare(v, _read_out(root / "out.txt"))
