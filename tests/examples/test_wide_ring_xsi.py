"""The RTL gate of a stream wider than the bus and of views larger than 4 KB
(``plans/stream_width_and_views.md``, Stage 3).

``examples/bram_ring/wide_ring.py`` through the system flow, at RTL: the wide ring's writer (csynth'd by
Vitis HLS 2025.1 for ``xczu48dr`` at 4 ns) takes a **512-bit** sample stream from the testbench on a
**128-bit** system -- its net, its top port and its pins 512 bits wide (Part A) -- and writes each word
across four 128-bit BRAM windows' port B; a ``MemRStream`` reads the windows back over AMD's
``axi_crossbar`` through port A.  The four windows and a 4 KB register view share one adaptor, each
view at its own size (Part B): 4 KB banks (every view 4 KB, the decoder as it always was), 64 KB and
256 KB (the emitter example's), the last with both leaves on port A.

* every word read back equals what was written, at RTL (the scenario's own words) and in pysim
  (``compare``: the RTL's recordings equal pysim's); the responses, a refusal among them; the last
  word's cycle pinned (xsim 2025.1);
* the edges of the layout answer as placed: each bank's last word, the register view's status at its
  offset, and the hole's first and last words as zeros (SLVERR, data 0), the run not hung;
* the csynth'd writer's ``s_data`` is 512 bits, and so is the top's port; its write loop is II=1; Vitis
  scales its ``bram`` addresses by the shift the system top undoes.

Run: ``pytest tests/examples/test_wide_ring_xsi.py -m xsi`` (Vivado's xsim, and Vitis HLS for the
writers' and the reader's csynth the first time).
"""
from __future__ import annotations

import json
import re

import numpy as np
import pytest

from examples.bram_ring.wide_ring import (
    BUS_CHUNKS,
    N_BANKS,
    WideStat,
    check_outputs,
    edges_scenario,
    lane,
    payload,
    wide_ring_writer,
)
from examples.bram_ring.wide_ring_build import ROOT, RUNS, build_dag, top, work_of
from waveflow.build.build import BuildConfig

DEPTHS = tuple(sorted({b for b, _ in RUNS}))
SLOT = 32

#: The cycle the reader's last word reached its sink, xsim 2025.1 (Vitis HLS 2025.1, ``xczu48dr`` at
#: 4 ns), recorded 2026-11-28.  Exact, not a bound: a cycle count that moves is a behaviour change -- a
#: regression or an improvement worth re-recording.  The first word reaches the sink at cycle 62 in
#: every run; with the full-rate leaf the last at the same cycle whatever the banks' size (the
#: decoder's compare against a constant per view costs no cycle over the 4 KB index), with
#: ``mm_bram_port`` (two cycles a word within a burst) later.
WANT_LAST_CYCLE: dict[tuple[int, str], int] = {
    (256, "mm_bram_port_pipe"): 522, (4096, "mm_bram_port_pipe"): 522,
    (16384, "mm_bram_port"): 761, (16384, "mm_bram_port_pipe"): 522,
}


@pytest.fixture(scope="module")
def runs():
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    dag, prefixes = build_dag()
    out = {}
    for run, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=ROOT, params={}), through=f"{p}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
        out[run] = work_of(*run)
    return out


def _bundle(work, name: str) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / name)
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, BUS_CHUNKS) for b in bursts])
            if bursts else np.zeros((0, BUS_CHUNKS), dtype=np.uint64))


@pytest.mark.xsi
@pytest.mark.parametrize("bank_words,leaf", RUNS)
def test_the_wide_input_reads_back_bit_exact(runs, bank_words, leaf):
    """Every word, at RTL against the scenario, and pysim's recordings against the RTL's."""
    work = runs[(bank_words, leaf)]
    sc = edges_scenario(bank_words, leaf)
    check_outputs(_bundle(work, "resp"), _bundle(work, "out"), sc, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    last = int(np.fromfile(work / "xsi_run" / "vectors" / "out" / "cycles.bin", dtype="<u8")[-1])
    print(f"{bank_words}-word banks, {leaf}: the last word read at cycle {last} (xsim 2025.1)")
    assert last == WANT_LAST_CYCLE[(bank_words, leaf)], (
        f"the last word read landed at cycle {last}, the gate expects "
        f"{WANT_LAST_CYCLE[(bank_words, leaf)]}: a behaviour change, a regression or an improvement")


@pytest.mark.xsi
@pytest.mark.parametrize("bank_words,leaf", RUNS)
def test_the_layouts_edges_answer_as_placed(runs, bank_words, leaf):
    """What the RTL decoder returned at the layout's edges, word by word: each bank's last word (lane
    *b* of the last sample word written), the register view's status (two blocks of :data:`SLOT`
    words), and the hole's first two and last words, zeros."""
    out = _bundle(runs[(bank_words, leaf)], "out")
    last = payload(1, SLOT)[-1:]
    for b in range(N_BANKS):                       # the second block's read: bank after bank
        i = N_BANKS * SLOT + b * SLOT + SLOT - 1
        assert out[i].tolist() == lane(last, b)[0].tolist(), f"bank {b}'s last word"
    nstat = WideStat.nwords_per_inst(128)
    stat = np.asarray(WideStat(words=2 * SLOT, mark=0).serialize(word_bw=128), dtype=np.uint64)
    at = 2 * N_BANKS * SLOT
    assert out[at:at + nstat].tolist() == stat.reshape(-1, BUS_CHUNKS).tolist(), "the status"
    assert len(out) == at + nstat + 3 and not out[at + nstat:].any(), "the hole: three zeros"
    lay = wide_ring_writer(bank_words, leaf).layout()
    assert lay.span > max(v.base + v.window for v in lay.views.values())     # there is a hole


@pytest.mark.xsi
@pytest.mark.parametrize("bank_words", DEPTHS)
def test_the_wide_port_is_512_bits_at_rtl(runs, bank_words):
    """The csynth'd writer's ``s_data`` is the link's 512 bits (``endpoint_port_widths``), and the
    system top's port that drives it too, beside 128-bit ports."""
    vdir = ROOT / f"wide_ring_{bank_words}_proj" / "solution1" / "syn" / "verilog"
    v = (vdir / f"wide_ring_{bank_words}.v").read_text(encoding="utf-8")
    assert re.search(r"input\s+\[511:0\]\s+s_data_TDATA;", v), "the writer's s_data is not 512 bits"
    assert re.search(r"input\s+\[127:0\]\s+s_cmd_TDATA;", v)
    run = next(r for r in RUNS if r[0] == bank_words)
    t = top(*run)
    sv = next(work_of(*run).rglob(f"{t}.v")).read_text(encoding="utf-8")
    head = re.search(rf"^module {t} \((.*?)\);", sv, re.M | re.S).group(1)
    assert "input  wire [511:0] data_if_TDATA" in head and "input  wire [127:0] cmd_if_TDATA" in head


@pytest.mark.xsi
@pytest.mark.parametrize("bank_words", DEPTHS)
def test_the_write_loop_runs_a_word_a_cycle(runs, bank_words):
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops

    rdir = ROOT / f"wide_ring_{bank_words}_proj" / "solution1" / "syn" / "report"
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_Pipeline_write_block_csynth.xml")]
    assert len(mods) == 1, mods
    assert module_loops(rdir, mods[0]) == ["write_block"]
    assert loop_pipeline_ii(rdir, mods[0], "write_block") == 1


@pytest.mark.xsi
@pytest.mark.parametrize("bank_words", DEPTHS)
def test_vitis_scales_the_bram_address_by_the_shift_the_top_undoes(runs, bank_words):
    from waveflow.build.wrapper_gen import _bram_addr_shift

    vdir = ROOT / f"wide_ring_{bank_words}_proj" / "solution1" / "syn" / "verilog"
    shifts = set()
    for p in vdir.glob("*.v"):
        shifts.update(int(m) for m in re.findall(r"Addr_A_local = \w+_Addr_A_orig << 32'd(\d+);",
                                                 p.read_text(encoding="utf-8")))
    assert shifts == {_bram_addr_shift(128)}, (vdir, shifts)
