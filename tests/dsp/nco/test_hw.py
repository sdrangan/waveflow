"""The NCO blocks in pysim, against the bit-exact model; and their code generation.

Each block in its harness is compared with its golden by count and by value: every output's bursts,
the statuses and their tx_ids, and nothing after a fatal error.
"""
from __future__ import annotations

import re

import numpy as np
import pytest

from waveflow.dsp.nco import hw
from waveflow.dsp.nco.hw import Nco, NcoCode, NcoStatus, SinCos
from waveflow.dsp.nco.rtl import build_dag, generate_for, make
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation


def _run(cls, kind="test", **kw):
    sysm = harness(cls(name=cls.cpp_kernel_name, sim=Simulation(), **kw), workload=kind)
    sysm.run()
    got = {p: [np.asarray(b, dtype=np.uint64) for b in sysm.stand_ins[p].words]
           for p in sysm.stand_ins if p.startswith("m_")}
    return sysm, got


def _same(got, want):
    assert set(want) <= set(got)
    for p, bursts in want.items():
        assert len(got[p]) == len(bursts), f"{p}: {len(got[p])} bursts, want {len(bursts)}"
        for i, (a, b) in enumerate(zip(got[p], bursts)):
            assert np.array_equal(a, b), f"{p} burst {i} differs"


def _codes(bursts):
    out = []
    for b in bursts:
        st = NcoStatus()
        st.deserialize(np.asarray(b), word_bw=hw.CMD_W)
        out.append((int(st.tx_id), NcoCode(int(st.code))))
    return out


# ------------------------------------------------------------------------------------ SinCos
@pytest.mark.parametrize("s", [1, 4])
@pytest.mark.parametrize("impl", ["cordic", "lut"])
def test_sincos_matches_golden(s, impl):
    sysm, got = _run(SinCos, s=s, impl=impl)
    want = sysm.dut().golden("test")
    _same(got, want)
    assert len(want["m_out"]) == len(sysm.dut().angles("test"))


def test_sincos_ports_follow_s():
    blk = SinCos(name="x", sim=Simulation(), s=4, wa=18, out_w=16)
    assert blk.word_widths() == {"s_in": 4 * 18, "m_out": 4 * 2 * 16}


# ------------------------------------------------------------------------------------ Nco
MIXERS = [{"s": s, "impl": i, "datapath": d} for s in (1, 4) for i in ("cordic", "lut")
          for d in ("cordic", "multiply")]


@pytest.mark.parametrize("kw", MIXERS, ids=lambda k: f"s{k['s']}_{k['impl']}_{k['datapath']}")
def test_mixer_matches_golden(kw):
    sysm, got = _run(Nco, **kw)
    want = sysm.dut().golden("test")
    _same(got, want)
    # Four answered commands, then the short burst: fatal, and command 6 never answered.
    assert _codes(got["m_status"]) == [(1, NcoCode.OK), (2, NcoCode.OK), (3, NcoCode.OK),
                                       (4, NcoCode.OK), (5, NcoCode.TLAST_EARLY)]
    assert len(got["m_out"]) == 2 * 5                      # a Resp and its results per command


@pytest.mark.parametrize("s", [1, 4])
@pytest.mark.parametrize("impl", ["cordic", "lut"])
def test_source_matches_golden(s, impl):
    sysm, got = _run(Nco, source=1, s=s, impl=impl)
    _same(got, sysm.dut().golden("test"))
    # A bad n is fatal before any result: no Resp for it, nothing after it.
    assert _codes(got["m_status"])[-1] == (5, NcoCode.BAD_N)
    assert len(got["m_status"]) == 5
    assert len(got["m_out"]) == 2 * 4


def test_continue_phase_follows_previous_command():
    """Command 3 continues command 2's phase: its tone equals command 2's tone extended."""
    blk = Nco(name="nco", sim=Simulation(), source=1)
    jobs = blk.jobs("test")
    j2, j3 = jobs[1], jobs[2]
    assert j3.cont and not j2.cont
    from waveflow.dsp.nco import model as m

    both, _ = m.tone(j2.phase0, j2.dphase, j2.n + j3.n, blk.cfg)
    y2, nxt = m.tone(j2.phase0, j2.dphase, j2.n, blk.cfg)
    y3, _ = m.tone(nxt, j2.dphase, j3.n, blk.cfg)
    assert np.array_equal(np.concatenate([y2, y3]), both)


def test_nco_refuses_wide_phase():
    with pytest.raises(ValueError):
        Nco(name="nco", sim=Simulation(), wp=40)


def test_mixer_calibration_workload_holds_out():
    sysm = harness(Nco(name="nco", sim=Simulation()), workload="test")
    cw = sysm.calibration_workload()
    assert cw is not None
    assert dict(cw.holdout) == {"nwords": (48, 200)}


@pytest.mark.parametrize("kw", [{}, {"s": 4, "impl": "lut", "datapath": "multiply"}])
def test_mixer_calib_workload_runs(kw):
    sysm, got = _run(Nco, kind="calib", **kw)
    _same(got, sysm.dut().golden("calib"))
    assert all(c == NcoCode.OK for _, c in _codes(got["m_status"]))
    assert len(got["m_status"]) == 12                     # nine back to back, three with late data
    # Each of the first sample's two bounds binds somewhere: the command on the back-to-back
    # commands (the data already in), the data's latency on the three late ones.
    recs = sysm.dut().samp_phase.records
    held = {sp: [not r.stalled for r in recs if r.span == sp] for sp in ("start", "latency")}
    assert held["latency"][-3:] == [True] * 3 and not any(held["start"][-3:])
    assert any(held["start"][:9])


# ------------------------------------------------------------------------------------ codegen
@pytest.mark.parametrize("kind,kw,task,targs", [
    ("sincos", {"s": 4}, "nco_sincos_task", "nco_sincos_cfg, 72, 128"),
    ("nco", {"s": 4}, "nco_task", "nco_cfg, 128, 128"),
    ("nco", {"s": 1, "datapath": "multiply", "impl": "lut"}, "nco_task", "nco_cfg, 32, 32"),
    ("nco_src", {"s": 1}, "nco_src_task", "nco_cfg, 32"),
])
def test_codegen_top(tmp_path, kind, kw, task, targs):
    blk, _top = make(kind, **kw)
    top = generate_for(tmp_path, blk)
    src = (tmp_path / "gen" / f"{top}.cpp").read_text()
    assert re.search(rf"hls::task t0\({task}<{targs},", src), src
    assert f'#include "{blk.cfg_struct}.h"' in src
    inc = tmp_path / "include"
    for h in ("wf_nco.h", "nco_task.h", "nco_sincos_task.h", f"{blk.cfg_struct}.h", "streamutils_hls.h"):
        assert (inc / h).exists(), h
    if kind != "sincos":
        for h in ("nco_cmd.h", "nco_resp.h", "nco_status.h"):
            assert (inc / h).exists(), h
    assert any(tmp_path.rglob(f"{top}.tcl"))


def test_build_dag_has_system_steps():
    dag, top = build_dag("work", "nco", s=4)
    names = {s.name for s in dag.steps()}
    assert {"codegen", "csynth", "pysim", "golden", "compare"} <= names
    assert top == "nco_mix_cordic_cordic_s4"
