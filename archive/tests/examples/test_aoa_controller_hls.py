"""The controller's HLS body and its device's top (``plans/aoa_devices_rtl.md``, Part C).

Without tools: the device's top (the controller's task, each pool's dispatcher and arbiter, the links,
the ports), the threshold tables the build generates (the golden's), the pending table's bound, and the
script (every kind of decision, the thresholds' edges, late reads).  With Vitis HLS (``-m vitis``,
2025.1): the body under C simulation on the pysim model's handled messages, in its order -- every state
message, job and result message equal to the model's, word for word -- and the device's csynth for
``xczu48dr`` at 4 ns.  The RTL gates are ``tests/examples/test_aoa_controller_xsi.py``.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect import ctl_build as cb
from examples.aoa_detect.controller import NPEND, controller_top_spec


def test_the_device_top_is_the_controller_and_its_pools():
    from waveflow.build.composite_gen import render_top

    spec = controller_top_spec(2, 2)
    assert spec.top_name == "aoa_ctl_2s2c"
    names = [p.name for p in spec.ports]
    assert names == ["s_notif", "m_state", "m_result", "m_ajob0", "m_ajob1", "s_ares0", "s_ares1",
                     "m_djob0", "m_djob1", "s_dres0", "s_dres1"]
    assert all(p.width == 128 for p in spec.ports)
    top = render_top(spec)
    assert top.count("hls_thread_local hls::task ") == 5
    assert top.count("stream_dispatch_task<") == top.count("stream_dispatch_task_id<1,") == 1
    assert top.count("stream_arbiter_task<") == top.count("stream_arbiter_task_id<1,") == 1   # own statics
    assert top.count("depth=64") == 6                     # the six links, as AoaSystem's


def test_the_tables_are_the_goldens():
    from examples.aoa_detect.controller import thresh_tables
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    tp, tpb = thresh_tables(AoaGolden(GoldenConfig()))
    text = cb.thresh_header()
    body = text.split("AOA_TAU_P[")[1].split("};")[0].split("{")[1]
    assert [int(v) for v in body.replace("\n", " ").split(",")] == tp.tolist()
    body = text.split("AOA_TAU_PB[")[1].split("};")[0].split("{")[1]
    assert [int(v) for v in body.replace("\n", " ").split(",")] == tpb.tolist()


def test_two_jobs_on_one_pending_entry_are_refused():
    from examples.aoa_detect.controller import Controller
    from examples.aoa_detect.schemas import Kind, Notification
    from waveflow.simulation.simulation import Simulation

    c = Controller(name="c", sim=Simulation())
    c.pend[5] = (0, 0, Kind.ARRIVAL)
    gen = c._notification(Notification(tx_id=5 + NPEND, block=1, channel=1, kind=Kind.ARRIVAL, slot=1,
                                       energy=0))
    with pytest.raises(RuntimeError, match="already pending"):
        next(gen)


def test_the_script_reaches_every_decision():
    from examples.aoa_detect.ctl_system import plan, script
    from examples.aoa_detect.schemas import Kind

    notes, states, results = script()
    assert len(notes) == 48 and len(states) == 48
    kinds = {r[2] for r in results}
    assert kinds == {int(Kind.ARRIVAL), int(Kind.DEPARTURE)}
    p = plan()
    assert sum(len(v) for v in p.jobs.values()) == 48            # every notification a job
    assert all(len(v) > 5 for v in p.jobs.values())              # every unit used


@pytest.mark.vitis
def test_the_body_under_csim_equals_pysim():
    from examples.aoa_detect.ctl_csim import run
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    out = run()
    assert out["handled"] == 96 and out["m_state"] == 48 and out["m_result"] == 27
    assert out["m_ajob"] + out["m_djob"] == 48
    assert any("CSIM messages 96 left 0 0 0" in ln for ln in out["log"])


@pytest.fixture(scope="module")
def synthesized():
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    rpt = cb.report_dir() / f"{cb.top_of()}_csynth.rpt"
    if not rpt.exists():
        r = cb.csynth()
        assert r.returncode == 0, (r.stdout or "")[-2000:]
    return cb.report_dir()


#: The device's csynth estimates (Vitis HLS 2025.1, ``xczu48dr-ffvg1517-2-e`` at 4 ns), the whole top.
WANT_RESOURCES = {"BRAM_18K": 50, "DSP": 0, "FF": 2888, "LUT": 2872}


@pytest.mark.vitis
def test_csynth_closes(synthesized):
    import re

    from waveflow.utils.csynthparse import synth_target

    t = synth_target(synthesized)
    assert t["part"] == cb.PART and t["target_period_ns"] == cb.PERIOD_NS
    assert t["estimated_period_ns"] < cb.PERIOD_NS, t
    xml = (synthesized / f"{cb.top_of()}_csynth.xml").read_text(encoding="utf-8")
    area = re.search(r"<AreaEstimates>.*?<Resources>(.*?)</Resources>", xml, re.S).group(1)
    got = {k: int(v) for k, v in re.findall(r"<(\w+)>(\d+)</\1>", area)
           if k in ("BRAM_18K", "DSP", "FF", "LUT")}
    assert got == WANT_RESOURCES, got
