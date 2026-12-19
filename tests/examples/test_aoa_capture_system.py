"""The front-end device in its gate systems, in pysim and as a generated top (``plans/aoa_capture_rtl.md``,
Stage 2).

The device -- the capture kernel (a composite of its sample and decide stages) with its ring windows,
header window and register bank in one adaptor -- on a crossbar with the threshold writer and the
read-back reader (``examples/aoa_detect/capture_system.py``).  In pysim each system's notifications
equal the reactive ``CaptureBench``'s word for word (the golden's decisions in ``golden``), and the
reader's words -- the ring's last blocks, their headers, the counters -- equal the samples and the
bench's.  Without tools, each system's top generates.  The RTL gate is
``archive/tests/examples/test_aoa_capture_xsi.py``.
"""
from __future__ import annotations

import pytest

from examples.aoa_detect.capture_system import capture_system
from examples.aoa_detect.capture_system_build import RUNS, top
from waveflow.build.system_top import SystemTopSpec


def _id(run):
    return top(*run)


@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_system_in_pysim_equals_the_bench(run):
    variant, scenario = run
    sysm = capture_system(variant, scenario)
    sysm.run()                                             # check(): notifications and read-back
    p = sysm.plan
    assert sysm.kernel.block == len(p.sc.blocks)           # every block's end reached
    assert len(p.sent) >= 1
    if scenario == "golden":
        assert len(p.sent) == 46 and sysm.kernel.counts["dropped"] == 0
    if scenario == "nocredit":
        assert len(p.sent) == 1 and sysm.kernel.counts["dropped"] == 10


def test_catch_up_on_and_off_differ_as_in_pysim():
    on = capture_system((1, True, 16), "catchup").plan.sent
    off = capture_system((1, False, 16), "catchup").plan.sent
    assert [(int(m.block), int(m.kind)) for m in on] == [(1, 0), (3, 1), (4, 0), (6, 1)]
    assert len(off) == 3 and [(int(m.block), int(m.kind)) for m in off][:2] == [(1, 0), (3, 1)]


@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_top_generates(run):
    variant, scenario = run
    nb = variant[0]
    sysm = capture_system(variant, scenario)
    spec = SystemTopSpec.from_system(sysm, top=top(*run))
    v = spec.render_verilog()
    assert spec.dw == 512 // nb
    nets = {n.name: n for n in spec.nets}
    assert nets["samp_if"].width == 512 and nets["samp_if"].ext == "in"
    assert [b.view for b in spec.bram_b] == [f"cap_ring{b}" for b in range(nb)] + ["cap_hdr"]
    assert spec.modules[0] == sysm.kernel.cpp_kernel_name
    assert "mm_regbank #(" in v and "mm_bram_port_pipe #(" in v
    (front,) = [i for i in spec.instances() if i.module == "axi_slave_front"]
    assert front.params["LAW"] == 21                       # the device's span: 2 MB at 1 and 4 banks


def test_the_device_places_its_windows_by_size():
    """One 1 MB bank (16,384 words of 512 bits), then the header window and the register bank, 4 KB
    each, in a 2 MB span; at four banks, four 256 KB banks first."""
    one = capture_system((1, True, 16), "endcost").device.layout
    assert (one["ring0"].base, one["ring0"].window) == (0, 1 << 20)
    assert {n: one[n].base for n in ("hdr", "regs")} == {"hdr": 1 << 20, "regs": (1 << 20) + 4096}
    assert one.span == 2 << 20
    four = capture_system((4, True, 16), "golden").device.layout
    assert [four[f"ring{b}"].base for b in range(4)] == [b << 18 for b in range(4)]
    assert four["hdr"].base == 1 << 20 and four.span == 2 << 20
