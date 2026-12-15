"""StreamPass (``waveflow/streams/passthru.py``): one stream in, the same out, a word a cycle -- the block a
calibration shell puts on every port of the module it calibrates (``waveflow.hw.shell``).

pysim against the golden, framed and as a plain word stream; the body's two signatures and its step; the
generated top; and, at RTL (``-m xsi``), its harness's recording equal to pysim's, for each kind.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from tests.streams.test_arbiter_demux import ROOT
from waveflow.build.build import BuildConfig
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.streams import StreamPass, StreamPassStep, rtl
from waveflow.toolchain.toolchain import find_vitis_path, find_vivado_path


def _golden_matches(sysm):
    gold = sysm.golden_outputs()
    assert gold
    for port, want in gold.items():
        got = [np.asarray(b, dtype=np.uint64) for b in sysm.stand_ins[port].words]
        assert len(got) == len(want), port
        for g, w in zip(got, want):
            np.testing.assert_array_equal(g.reshape(-1), np.asarray(w, dtype=np.uint64).reshape(-1))


@pytest.mark.parametrize("framed", [True, False], ids=["framed", "raw"])
@pytest.mark.parametrize("kind", ["test", "long"])
def test_the_pass_matches_the_golden(framed, kind):
    mod = StreamPass(name="stream_pass", sim=Simulation(), bitwidth=64, framed=framed)
    sysm = harness(mod, workload=kind)
    sysm.run()
    _golden_matches(sysm)


def test_its_bodies_and_step():
    framed = StreamPass(name="p", sim=Simulation(), bitwidth=128).kernel_task()
    assert framed.task_fn == "stream_pass_task" and framed.framed == ("s_in", "m_out")
    assert framed.template_args == (128, 0)
    raw = StreamPass(name="p", sim=Simulation(), bitwidth=184, framed=False).kernel_task()
    assert raw.task_fn == "stream_pass_raw_task" and not raw.framed and raw.template_args == (184, 0)
    assert StreamPass.drains_inputs and StreamPass.hls_stateless
    s = StreamPassStep(output_dir="include")
    body = s.generate(s.KEY, BuildConfig(root_dir=".", params={}))
    assert "stream_pass_task" in body and "stream_pass_raw_task" in body


@pytest.mark.parametrize("kind, expect", [("pass", "stream_pass_task<32, 0, streamutils::axi4s_word<32>"), ("pass_raw", "stream_pass_raw_task<32, 0>")])
def test_the_generated_top(tmp_path, kind, expect):
    mod, _top = rtl.make(kind, 1, 32)
    rtl.generate_for(tmp_path, mod)
    (top,) = (tmp_path / "gen").glob("*.cpp")
    assert expect in top.read_text()


@pytest.mark.xsi
@pytest.mark.parametrize("kind", ["pass", "pass_raw"])
def test_rtl_output_matches_pysim(kind):
    """THE gate: the output's recording at RTL equal to pysim's, burst for burst, not empty."""
    if not (find_vivado_path() and find_vitis_path()):
        pytest.skip("XSI gate prerequisite missing: Vitis HLS + Vivado")
    root = ROOT / kind
    root.mkdir(parents=True, exist_ok=True)
    dag, top = rtl.build_block_dag(root / "xw", kind, 1, 32)
    res = dag.run(BuildConfig(root_dir=root, params={"synth": "build"}), through="compare")
    bad = {k: r.message for k, r in res.items() if not r.success}
    assert not bad, bad
    work = root / "xw" / top
    assert (work / "traces" / "m_out" / "words.bin").stat().st_size > 0
    assert json.loads((work / "compare.json").read_text(encoding="utf-8"))["trace_mismatches"] == []
