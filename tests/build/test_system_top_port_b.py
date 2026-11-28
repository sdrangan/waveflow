"""``system_top`` wires a kernel's ``bram`` port to port B of a BRAM window of its device
(``plans/bram_window_port_b.md``, Stage 2), without tools.

The device is ``examples/bram_ring``'s: a ring writer with ``n_banks`` windows in one adaptor, each
window's port B its ``ring_b<b>`` port, a ``MemRStream`` reading the windows over the crossbar.  What is
checked here is the generated text and the spec it comes from; the RTL gate -- port B written, port A
read, every word -- is ``tests/examples/test_bram_ring_xsi.py``.
"""
from __future__ import annotations

import re

import pytest

from examples.bram_ring.bram_ring import ring_system, ring_writer
from waveflow.build.hwcodegen import LoweringError
from waveflow.build.system_top import SystemTopSpec, _view_of

LEAVES = ("mm_bram_port", "mm_bram_port_pipe")


def _spec(n_banks, leaf="mm_bram_port_pipe", scenario="blocks"):
    return SystemTopSpec.from_system(ring_system(n_banks, leaf, scenario))


def _declared(text: str) -> set[str]:
    """Every net a Verilog text declares: wires, and ports."""
    names = set()
    for m in re.finditer(r"\b(?:wire|reg|input wire|output wire|input|output)\s+(?:\[[^\]]+\]\s*)?"
                         r"([\w\s,]+?)(?:=|;|,\s*$|\)|$)", text, re.MULTILINE):
        names.update(n.strip() for n in m.group(1).split(",") if n.strip())
    return names


@pytest.mark.parametrize("leaf", LEAVES)
@pytest.mark.parametrize("n_banks", [1, 4])
def test_each_bank_is_wired_to_the_kernels_port(n_banks, leaf):
    spec = _spec(n_banks, leaf)
    w = 512 // n_banks
    assert [(b.inst, b.port, b.view) for b in spec.bram_b] == [
        ("u_wr", f"ring_b{b}", f"wr_ring{b}") for b in range(n_banks)]
    assert all((b.width, b.access, b.group) == (w, "write", "wr") for b in spec.bram_b)
    assert spec.idle_memory_ports == ()
    sub = spec.render_sub_verilog("wr")
    shift = {128: 4, 512: 6}[w]
    for b in range(n_banks):
        k = f"wr_ring{b}_b"
        # the kernel's A half on the port-B nets; its byte address and byte enables adapted
        assert f".ring_b{b}_Addr_A({k}_baddr)" in sub and f".ring_b{b}_WEN_A({k}_wen)" in sub
        assert f".ring_b{b}_Din_A({k}_din)" in sub and f".ring_b{b}_Dout_A({k}_dout)" in sub
        assert f"assign {k}_addr = {k}_baddr >> {shift};" in sub
        assert f"assign {k}_we = {{2{{|{k}_wen}}}};" in sub
        assert f"wire [{w // 8 - 1}:0] {k}_wen;" in sub
        # write-only: ram_1wnr declares a B half, which is left open, its Dout driven 0
        assert f".ring_b{b}_Dout_B({w}'d0)" in sub and f".ring_b{b}_Addr_B()" in sub
        # the memory's port B on those nets, port A on the leaf
        assert f".b_addr({k}_addr), .b_en({k}_en), .b_din({k}_din), .b_we({k}_we), .b_dout({k}_dout)" in sub
        assert f"{leaf} #(" in sub
    # the memories are not tied: another configuration than an idle port B
    mems = [i for i in spec.instances() if i.module == "bram_t2p"]
    assert len(mems) == n_banks and all(i.ties == () for i in mems)


@pytest.mark.parametrize("n_banks", [1, 4])
def test_the_hazard_manifest_names_nets_the_device_declares(n_banks):
    """One manifest for the device, one memory a bank: the kernel's port B the write side, the bus's
    port A the read side, every net a wire of the sub-top the trace dumps."""
    spec = _spec(n_banks)
    (man,) = spec.hazard_manifests()
    sub = next(s for s in spec.subs if s.name == "wr")
    assert man["scope"] == f"{spec.top}.{sub.inst}" and man["top"] == sub.module
    assert [m["inst"] for m in man["memories"]] == [f"u_wr_ring{b}_mem" for b in range(n_banks)]
    declared = _declared(spec.render_sub_verilog("wr"))
    for m in man["memories"]:
        assert m["write"]["en"].endswith("_b_en") and m["read"]["en"].endswith("_a_en")
        for side in ("write", "read"):
            for role in ("en", "we", "addr", "dout"):
                assert m[side][role] in declared, (side, role, m[side][role])
            assert m[side]["addr_shift"] == 0               # both are word addresses already
    # the trace dumps the device whole (its wires), the reader's kernel on its own
    assert spec.trace_scopes() == [f"{spec.top}.{sub.inst}", f"{spec.top}.u_rd_sub.u_rd"]


def test_the_kernels_top_takes_its_latency_from_the_window():
    """The kernel's ``bram`` ports in its csynth top: sized arrays, ``ram_1wnr`` (write-only), and the
    latency ``bram_t2p.v`` publishes -- from the window the port reaches (a twin of it, bound to the
    fresh copy the top is elaborated from)."""
    from waveflow.build.composite_gen import render_top

    spec = _spec(4)
    k = next(k for k in spec.kernels if k.inst == "u_wr")
    ports = {p.name: p for p in k.ports}
    assert [p for p in ports if p.startswith("ring_b")] == [f"ring_b{b}" for b in range(4)]
    assert ports["ring_b0"].kind == "bram" and ports["ring_b0"].width == 128
    assert ports["ring_b0"].pragmas == (
        "#pragma HLS INTERFACE mode=bram port=ring_b0 storage_type=ram_1wnr latency=1",)
    from examples.bram_ring.bram_ring import kernel_top_spec

    text = render_top(kernel_top_spec(4))
    assert "ap_uint<128> ring_b3[256]" in text
    assert "mode=bram port=ring_b3 storage_type=ram_1wnr latency=1" in text
    assert "bram_ring_4b_task<128, 256, 0, 256>" in text


def test_a_window_with_no_kernel_on_port_b_keeps_it_idle():
    """The plan's other case: a window in the same adaptor that no kernel holds (``spare``) -- its
    port B tied as an on-chip memory's is, the tie in its identity, no hazard entry for it."""
    spec = SystemTopSpec.from_system(ring_system(1, spare=1))
    assert [b.view for b in spec.bram_b] == ["wr_ring0"]
    assert spec.idle_memory_ports == ("wr_spare0_b",)
    sub = spec.render_sub_verilog("wr")
    assert "wire [31:0] wr_spare0_b_addr = 0; wire wr_spare0_b_en = 1'b0;" in sub
    ties = {i.inst: dict(i.ties) for i in spec.instances() if i.module == "bram_t2p"}
    assert ties["u_wr_spare0_mem"]["b_en"] == "0" and ties["u_wr_ring0_mem"] == {}
    (man,) = spec.hazard_manifests()
    assert [m["inst"] for m in man["memories"]] == ["u_wr_ring0_mem"]


def test_a_bram_port_on_no_window_is_refused():
    """A kernel ``bram`` port that reaches no window of its device would dangle: refused, by name."""
    sysm = ring_system(1)
    sysm.device.views["ring0"].b_port.interface = None      # port B no longer the kernel's
    spec = SystemTopSpec.from_system(sysm)
    with pytest.raises(LoweringError, match="ring_b0' is wired to no BRAM window"):
        spec.render_verilog()


def test_a_window_not_the_bus_width_is_refused():
    sysm = ring_system(4)
    with pytest.raises(LoweringError, match="bus is 64"):
        _view_of(sysm.device.views["ring0"], {}, 12, 64)


def test_the_type_names_its_banks_and_leaf():
    assert ring_writer(4, "mm_bram_port").bram_leaf == "mm_bram_port"
    assert ring_writer(4) is ring_writer(4, "mm_bram_port_pipe")
    assert [v.port for v in ring_writer(4).mm_views] == [f"ring_b{b}" for b in range(4)]
    assert ring_writer(1).nelem == 64 and ring_writer(4).nelem == 256      # a 4 KB view each
