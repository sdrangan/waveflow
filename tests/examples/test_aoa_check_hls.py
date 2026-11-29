"""The vector unit's HLS body and its device's top (``plans/aoa_devices_rtl.md``, Part B).

Without tools: the device's top (its name, ports, the two tasks, the address map baked in), the
steering table the build generates (the golden's), and the csim case.  With Vitis HLS (``-m vitis``,
2025.1): the body under C simulation at both bus widths -- 20 blocks of seed 11, every channel, three
directions each, three late jobs and two that saturate -- every result equal to the golden's ``depart_stat`` and every read
at the address the ring's layout gives; and the device's csynth for ``xczu48dr`` at 4 ns, the data
loop at II=1.  The RTL gates are ``tests/examples/test_aoa_check_xsi.py``.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect import check_build as kb
from examples.aoa_detect.units import check_device, check_top_spec
from waveflow.simulation.simulation import Simulation


@pytest.mark.parametrize("n_banks", [1, 4])
def test_the_device_top_is_the_unit_and_its_reader(n_banks):
    spec = check_top_spec(n_banks)
    bw = 512 // n_banks
    assert spec.top_name == f"aoa_check_{n_banks}b"
    assert [(p.name, p.kind, p.width) for p in spec.ports] == [
        ("s_job", "axis_in", 128), ("m_res", "axis_out", 128), ("m_mem", "maxi_read", bw)]
    from waveflow.build.composite_gen import render_top

    top = render_top(spec)
    assert top.count("hls_thread_local hls::task ") == 2 and f"mem_r_stream_task<{bw}>" in top
    dev = check_device(n_banks)(name="d", sim=Simulation())
    lay = dev.layout
    base, stride, hdr = dev.unit.address_map()
    assert (base, stride, hdr) == (0, lay.bank_words if n_banks > 1 else 0,
                                   n_banks * lay.bank_bytes // lay.word_bytes)


def test_another_layout_or_golden_is_refused():
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.ring import RingLayout

    with pytest.raises(ValueError, match="built for"):
        check_device(1)(name="d", sim=Simulation(), layout=RingLayout(n_banks=4))
    d = check_device(1)(name="d", sim=Simulation(), golden=AoaGolden(GoldenConfig(y_headroom=6)))
    with pytest.raises(ValueError, match="steering table"):
        d.unit.kernel_task()


def test_the_table_is_the_goldens():
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    g = AoaGolden(GoldenConfig())
    text = kb.steer_table(g)
    rows = [ln.strip().strip("{},") for ln in text.splitlines() if ln.strip().startswith("{")]
    L = g.Ur.shape[0]
    assert len(rows) == 2 * L
    got = np.array([[int(v) for v in r.split(",")] for r in rows])
    assert np.array_equal(got[:L], g.Ur) and np.array_equal(got[L:], g.Ui)


def test_the_csim_case():
    from examples.aoa_detect.check_csim import case, expected_reads

    c = case(1)
    assert len(c.jobs) == 20 * 8 * 3 + 3 + 2
    assert sum(1 for s, _ in c.want if int(s) != 0) == 3
    assert len({int(j.ell) for j in c.jobs}) > 100              # the directions differ
    assert len({pb for _, pb in c.want}) > 250                  # so do the values
    assert [pb for _, pb in c.want[-2:]] == [2 ** 23 - 1] * 2    # and the last two saturate
    r = expected_reads(1, c)
    assert r[0] == (int(c.jobs[0].slot) * 2048 + int(c.jobs[0].channel) * 256, 256)
    assert r[1] == (16384 + int(c.jobs[0].slot), 1)


@pytest.mark.vitis
@pytest.mark.parametrize("n_banks", [1, 4])
def test_the_body_under_csim_equals_the_golden(n_banks):
    from examples.aoa_detect.check_csim import run
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    out = run(n_banks)
    assert out["jobs"] == 485 and out["late"] == 3
    assert any("CSIM jobs 485 data left 0" in ln for ln in out["log"])


@pytest.fixture(scope="module")
def synthesized():
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    out = {}
    for nb in (1, 4):
        rpt = kb.report_dir(nb) / f"{kb.top_of(nb)}_csynth.rpt"
        if not rpt.exists():
            r = kb.csynth(nb)
            assert r.returncode == 0, (r.stdout or "")[-2000:]
        out[nb] = kb.report_dir(nb)
    return out


#: The device's csynth estimates (Vitis HLS 2025.1, ``xczu48dr-ffvg1517-2-e`` at 4 ns), the whole top:
#: the unit, its reader and the links.  Exact, not bounds: a change is a different design.
WANT_RESOURCES = {1: {"BRAM_18K": 88, "DSP": 62, "FF": 6201, "LUT": 4406},
                  4: {"BRAM_18K": 46, "DSP": 18, "FF": 3149, "LUT": 2981}}


@pytest.mark.vitis
@pytest.mark.parametrize("n_banks", [1, 4])
def test_csynth_closes_and_the_data_loop_is_a_word_a_cycle(synthesized, n_banks):
    import re

    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops, synth_target

    rdir = synthesized[n_banks]
    t = synth_target(rdir)
    assert t["part"] == kb.PART and t["target_period_ns"] == kb.PERIOD_NS
    assert t["estimated_period_ns"] < kb.PERIOD_NS, t
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_csynth.xml")]
    holders = [m for m in mods if "DATA" in module_loops(rdir, m)]
    assert len(holders) == 1, holders
    assert loop_pipeline_ii(rdir, holders[0], "DATA") == 1
    xml = (rdir / f"{kb.top_of(n_banks)}_csynth.xml").read_text(encoding="utf-8")
    area = re.search(r"<AreaEstimates>.*?<Resources>(.*?)</Resources>", xml, re.S).group(1)
    got = {k: int(v) for k, v in re.findall(r"<(\w+)>(\d+)</\1>", area) if k in WANT_RESOURCES[1]}
    assert got == WANT_RESOURCES[n_banks]
