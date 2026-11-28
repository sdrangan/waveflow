"""The capture kernel's HLS body (``plans/aoa_capture_rtl.md``, Stage 1).

Without tools: the kernel type of the front-end device (``capture.capture_kernel``) -- its views, its top's
name and ports -- and the csim cases' inputs.  With Vitis HLS (``-m vitis``, 2025.1): the body under C
simulation, every variant on its cases, against the pysim ``CaptureBench`` word for word (every
notification, every counter, the whole ring and its headers); and its csynth for ``xczu48dr`` at 4 ns,
the sample loop at II=1.  The RTL gates are ``tests/examples/test_aoa_capture_xsi.py``.
"""
from __future__ import annotations

import pytest

from examples.aoa_detect import capture_build as cb
from examples.aoa_detect.capture import capture_kernel, kernel_top_spec
from waveflow.simulation.simulation import Simulation

#: Each variant, ``(n_banks, catch_up, n_cred)``, on the cases that gate it.  ``every`` sees every
#: energy (each absent channel notified each block); ``golden`` is 24 blocks with the golden's
#: thresholds and answers; ``catchup`` answers a block late (catch-up on and off differ there);
#: ``nocredit`` never answers (one credit: the drops).
CSIM_RUNS = [(v, c) for v in cb.VARIANTS
             for c in (("nocredit",) if v[2] == 1 else ("every", "golden", "catchup", "nocredit"))]


def _id(run):
    (nb, cu, nc), c = run
    return f"{nb}b{'_cu' if cu else ''}{'' if nc == 16 else f'_c{nc}'}-{c}"


def test_the_device_type_names_its_views_and_top():
    cls = capture_kernel()
    assert (cls.n_banks, cls.catch_up, cls.n_cred) == (1, True, 16)        # the design to build
    assert cls.cpp_kernel_name == "aoa_capture_1b_cu"
    assert [v.name for v in cls.mm_views] == ["ring0", "hdr", "regs"]
    assert capture_kernel(4, False).cpp_kernel_name == "aoa_capture_4b"
    assert [v.port for v in capture_kernel(4).mm_views[:5]] == [f"ring_b{b}" for b in range(4)] + ["ring_hdr"]
    assert capture_kernel(1, True, 1).cpp_kernel_name == "aoa_capture_1b_cu_c1"
    with pytest.raises(ValueError, match="this instance has"):
        cls(name="cap", sim=Simulation(), n_cred=4)                     # the top's name says 16


@pytest.mark.parametrize("n_banks", [1, 4])
def test_the_top_carries_each_port_at_its_width(n_banks):
    """The samples 512 bits, the register bank's streams a bus word, the controller's 128; each ring
    port the window's depth, write-only, its latency the window memory's."""
    spec = kernel_top_spec(n_banks)
    bw = 512 // n_banks
    widths = {p.name: p.width for p in spec.ports if p.kind.startswith("axis")}
    assert widths == {"s_samp": 512, "s_cfg": bw, "s_state": 128, "m_notif": 128, "m_count": bw}
    rams = {p.name: p for p in spec.ports if p.kind == "bram"}
    assert list(rams) == ["ring_hdr", *(f"ring_b{b}" for b in range(n_banks))]
    assert all("storage_type=ram_1wnr latency=1" in p.pragmas[0] for p in rams.values())


def test_the_csim_inputs_are_the_pysim_benchs():
    """What the testbench plays is what pysim played: the samples a block, the thresholds, and an
    answer for every notification the golden answers."""
    from examples.aoa_detect.capture_csim import case, reference

    c = case("golden")
    b, sent, answers = reference((1, True, 16), c)
    assert b.k.block == 24 and len(sent) > 5
    assert set(answers) == {int(m.tx_id) for m in sent}                   # the golden answers all


@pytest.mark.vitis
@pytest.mark.parametrize("run", CSIM_RUNS, ids=_id)
def test_the_body_under_csim_equals_pysim(run):
    from examples.aoa_detect.capture_csim import run as csim
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    variant, name = run
    r = csim(variant, name)
    assert "CSim done with 0 errors" in r["log"], r["log"][-3000:]
    assert not r["errors"], r["errors"]
    assert r["notifications"] > 0 and r["counters"] > 0


@pytest.fixture(scope="module")
def synthesized():
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    out = {}
    for v in cb.VARIANTS:
        rpt = cb.report_dir(*v) / f"{cb.top_of(*v)}_csynth.rpt"
        if not rpt.exists():
            cb.csynth(*v)
        out[v] = cb.report_dir(*v)
    return out


@pytest.mark.vitis
@pytest.mark.parametrize("variant", cb.VARIANTS, ids=lambda v: _id((v, "csynth")))
def test_csynth_closes_and_the_sample_loop_is_a_word_a_cycle(synthesized, variant):
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops, synth_target

    rdir = synthesized[variant]
    t = synth_target(rdir)
    assert t["part"] == cb.PART and t["target_period_ns"] == cb.PERIOD_NS
    assert t["estimated_period_ns"] < cb.PERIOD_NS, t
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_csynth.xml")]
    holders = [m for m in mods if "samples" in module_loops(rdir, m)]
    assert len(holders) == 1, holders                  # samples_<n>b: the loop is its module's own
    assert loop_pipeline_ii(rdir, holders[0], "samples") == 1
