"""The whole DUT's system and its systolic stand-in, in pysim (``plans/aoa_devices_rtl.md``, Part E).

The system the RTL gate runs (``dut_system``) is the study's model: in pysim it gives ``AoaSystem``'s
decisions at ``AoaSystem``'s cycles; the stand-in's table is the golden's search; its top is the unit's
task and its reader's.  The RTL gates are ``archive/tests/examples/test_aoa_dut_xsi.py``.
"""
from __future__ import annotations

import numpy as np

from examples.aoa_detect.dut_system import SAMPLES_START, decisions, dut_system, model, results_of, scenario


def test_the_system_is_the_study_model():
    s = dut_system("scripted")
    s.run()
    msgs = results_of([np.asarray(w, dtype=np.uint64).reshape(-1, 2) for w in s.res.words])
    m = model("scripted")
    assert sorted(decisions(msgs)) == sorted(m.decisions()) and len(msgs) > 30
    nw = s.kernel.C * s.kernel.B
    hw = sorted(round(a * 250e6) - (SAMPLES_START + int(r.block) * s.sc.block_cycles + nw)
                for r, (a, _n) in zip(msgs, s.res.arrivals))
    assert hw == sorted(round(float(x)) for x in m.decision_times())


def test_the_standins_table_is_the_goldens_search():
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.search_standin import table_header, table_of

    blocks = scenario("scripted").blocks[:3]
    ell, p = table_of(blocks)
    g = AoaGolden(GoldenConfig())
    n, re, im = blocks[2]
    pw = g.search(re[5], im[5])
    e = int(np.argmax(pw / g.p_scale))
    assert (ell[2, 5], p[2, 5]) == (e, int(pw[e]))
    text = table_header({"t": (ell, p)})
    assert "struct t {" in text and f"static const int BLOCKS = 3;" in text


def test_the_standins_top_is_the_unit_and_its_reader():
    from examples.aoa_detect.dut_build import standin_top_spec
    from examples.aoa_detect.search_standin import STANDIN_OVERHEAD
    from examples.aoa_detect.units import systolic_cycles
    from waveflow.build.composite_gen import render_top

    spec = standin_top_spec("aoa_tab_scripted")
    assert spec.top_name == "aoa_srch_aoa_tab_scripted"
    assert [(p.name, p.width) for p in spec.ports] == [("s_job", 128), ("m_res", 128), ("m_mem", 512)]
    top = render_top(spec)
    assert top.count("hls_thread_local hls::task ") == 2
    assert f", {systolic_cycles(16, 256, 256, 16, 16) - STANDIN_OVERHEAD}, aoa_tab_scripted," in top
