"""The ``rtl_module`` wrapper's stream joins and ``m_axi`` pass-through (``plans/systolic_core_v2.md``), checked
without a toolchain: a kernel joined to hand-written RTL by **streams** -- the systolic engine at ``Pmax`` 1,
whose array is ``waveflow/build/rtl/systolic_array.v`` -- and a wrapped kernel with an ``m_axi`` port (the
emitter search's unit, ``examples/aoa_detect/search_unit.py``).  The designs these wrap are gated at RTL
elsewhere (``tests/examples/test_systolic_scale.py``, ``test_systolic_fed.py``, ``test_aoa_search_unit.py``);
every design without a stream join is byte-identical (``tests/build/test_system_top_unchanged.py``).

* a stream endpoint (no TLAST) has a Verilog port mapping (``tdata`` / ``tvalid`` / ``tready``); a framed one
  does not; an RTL module may name an active-low reset;
* a joined port is a port of the kernel and not a pin of the design (``TopSpec.joined``, ``pin_ports``);
* the wrapper joins it on three wires named for the kernel's port, the RTL module at either end, and ties
  the module's reset; its own ports are the kernel's pins only;
* an ``m_axi`` port passes through the wrapper, every pin at Vitis 2025.1's width;
* the harness gives a joined port no stand-in, the system's data width ignores it, the testbench spec
  binds no model to it;
* a traced run reads a stream-wrapped kernel inside its wrapper (``<scope>.kernel``); a BRAM-wrapped one at
  the wrapper's scope, as before; the BRAM hazard manifest has no entry for a stream wire.
"""
from __future__ import annotations

import pytest

from waveflow.build.composite_gen import composite_top_spec
from waveflow.build.hwcodegen import LoweringError
from waveflow.build.rtl_gen import STREAM_ROLES, resolve_rtl_module, rtl_port_mapping
from waveflow.build.system_top import VITIS_MAXI_PINS
from waveflow.build.wrapper_gen import (
    bram_hazard_manifest,
    render_wrapper,
    wrapper_spec,
)
from waveflow.hw.interface import FramedStreamIFSlave, StreamIF, StreamIFMaster, StreamIFSlave
from waveflow.linalg.systolic_engine import SystolicEngine
from waveflow.simulation.simulation import Simulation
from waveflow.utils.fixputils import Format, OMode, QMode


def _reg(W, I):
    return Format(W, I, True, QMode.AP_RND, OMode.AP_SAT)


def _engine(sim=None):
    return SystolicEngine(name="systolic_engine", sim=sim or Simulation(), Mmax=16, Kmax=256, Nmax=256, Pmax=1,
                          R=4, C=4, L=4, word_bits=128, a=_reg(12, 4), b=_reg(12, 4), c=_reg(12, 5))


def _spec():
    e = _engine()
    return e, composite_top_spec(e, width=128)


def test_a_stream_endpoint_maps_to_verilog_and_a_framed_one_does_not():
    sim = Simulation()
    for cls in (StreamIFMaster, StreamIFSlave):
        ep = cls(name="x", sim=sim, bitwidth=64, has_tlast=False)
        assert rtl_port_mapping(ep).roles == STREAM_ROLES == ("tdata", "tvalid", "tready")
    with pytest.raises(LoweringError, match="no Verilog port mapping"):
        rtl_port_mapping(FramedStreamIFSlave(name="f", sim=sim, bitwidth=64, has_tlast=True))


def test_the_array_names_its_clock_and_reset():
    rtl = resolve_rtl_module(_engine().array)
    assert (rtl.module, rtl.clock, rtl.reset) == ("systolic_array", "ap_clk", "ap_rst_n")


def test_a_joined_port_is_a_kernel_port_and_not_a_pin():
    e, spec = _spec()
    kinds = {p.name: (p.kind, p.width) for p in spec.ports}
    shape = e.array_shape
    assert kinds["feed"] == ("axis_out", shape.EW) and kinds["sums"] == ("axis_in", shape.OW)
    assert spec.joined == ("feed", "sums")
    assert [p.name for p in spec.pin_ports] == ["s_in", "s_out", "m_status"]
    assert spec.rtl_top == "systolic_engine_top"


def test_the_wrapper_joins_a_stream_on_three_wires_the_module_at_either_end():
    e, spec = _spec()
    ws = wrapper_spec(e, spec)
    wires = dict(ws.wires)
    shape = e.array_shape
    assert wires == {"feed_TDATA": shape.EW, "feed_TVALID": 1, "feed_TREADY": 1,
                     "sums_TDATA": shape.OW, "sums_TVALID": 1, "sums_TREADY": 1}
    kc = dict(ws.kernel_conns)
    assert all(kc[w] == w for w in wires)                     # the kernel's pins on their own wires
    (mem,) = ws.mems
    mc = dict(mem.conns)
    # the array is the slave of feed (its s_in) and the master of sums (its m_out)
    assert mc == {"s_in_TDATA": "feed_TDATA", "s_in_TVALID": "feed_TVALID", "s_in_TREADY": "feed_TREADY",
                  "m_out_TDATA": "sums_TDATA", "m_out_TVALID": "sums_TVALID", "m_out_TREADY": "sums_TREADY"}
    assert mem.reset == "ap_rst_n" and mem.module == "systolic_array"
    ports = [p for p, _d, _w in ws.ports]
    assert not any(p.startswith(("feed_", "sums_")) for p in ports)
    text = render_wrapper(ws)
    assert "systolic_array #(" in text and ".ap_rst_n(ap_rst_n)" in text
    assert f"wire [{shape.EW - 1}:0] feed_TDATA;" in text


def test_a_joined_stream_can_name_its_ports_register_slice(monkeypatch):
    """``add_rtl_if(..., register_mode=)``: the engine's ``feed`` port as Vitis's default (no clause; ``"off"``
    measured worse at 8 x 8, ``FEED_REGISTER_MODE``), and with ``"off"`` that port alone takes the clause; a
    mode is ``both`` or ``off`` (Vitis 2025.1 deprecates the others) and only on a stream wire; a module that
    names none has no registry (its key unchanged)."""
    from waveflow.hw.bram import BramIF
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_module import HwModule
    from waveflow.linalg import systolic_engine as SE

    _e, spec = _spec()
    assert SE.FEED_REGISTER_MODE is None
    assert all("register_mode" not in p for port in spec.ports for p in port.pragmas)
    monkeypatch.setattr(SE, "FEED_REGISTER_MODE", "off")
    _e, spec = _spec()
    pragmas = {p.name: p.pragmas for p in spec.ports}
    assert pragmas["feed"] == ("#pragma HLS INTERFACE axis port=feed register_mode=off",)
    assert pragmas["sums"] == ("#pragma HLS INTERFACE axis port=sums",)
    assert all("register_mode" not in p for n, ps in pragmas.items() if n != "feed" for p in ps)
    assert {p.name: p.register_mode for p in spec.ports}["feed"] == "off"
    sim = Simulation()
    m = HwModule(name="m", sim=sim)
    s_if = StreamIF(name="s_if", sim=sim, clk=Clock(freq=250e6), bitwidth=8, has_tlast=False)
    for bad in ("skid", "forward", "reverse"):
        with pytest.raises(ValueError, match="not one of"):
            m.add_rtl_if(s_if, register_mode=bad)
    with pytest.raises(ValueError, match="for a stream wire"):
        m.add_rtl_if(BramIF(name="b_if", sim=sim), register_mode="off")
    m.add_rtl_if(s_if)
    assert "_rtl_if_modes" not in m.__dict__ and m.rtl_if_register_modes == {}


def test_an_maxi_port_passes_through_the_wrapper():
    from examples.aoa_detect.search_unit import search_device, unit_top

    dev = search_device(8, 8)(name=unit_top(8, 8), sim=Simulation())
    spec = composite_top_spec(dev, width=512)
    assert spec.joined == ("feed", "sums")
    (m,) = [p for p in spec.pin_ports if p.kind in ("maxi_read", "maxi_write")]
    ws = wrapper_spec(dev, spec)
    ports = {p: (d, w) for p, d, w in ws.ports}
    pins = {f"{m.xsi_prefix}_{s}" for s, _i in VITIS_MAXI_PINS}
    assert pins <= set(ports)
    assert ports[f"{m.xsi_prefix}_ARADDR"] == ("output", 64)
    assert ports[f"{m.xsi_prefix}_RDATA"] == ("input", int(m.width))
    assert ports[f"{m.xsi_prefix}_WSTRB"] == ("output", int(m.width) // 8)
    assert ports[f"{m.xsi_prefix}_ARLEN"] == ("output", 8)
    kc = dict(ws.kernel_conns)
    assert all(kc[p] == p for p in pins)                       # straight through


def _harness():
    from waveflow.hw.harness import harness

    return harness(_engine(), workload="fed", n_cycles=1000)


def test_the_harness_and_the_system_ignore_a_joined_port():
    sysm = _harness()
    names = {getattr(o, "name", "") for o in sysm.elements()}
    assert {"s_in_driver", "s_out_sink", "m_status_sink"} <= names
    assert not any(n.startswith(("feed", "sums")) for n in names)
    assert sysm.data_width == 128                              # the word, not the sums' width


def _system_spec(sysm):
    from waveflow.build.system_top import system_top_spec
    from waveflow.build.system_xsi import discover

    xbar, _host, cut = discover(sysm)
    return xbar, system_top_spec(xbar, cut, top="t", data_width=getattr(sysm, "data_width", None))


def test_the_testbench_binds_no_model_to_a_joined_port():
    from waveflow.build.system_top import system_tb_spec

    sysm = _harness()
    xbar, spec = _system_spec(sysm)
    tb = system_tb_spec(spec, xbar, [], graph=sysm)
    text = repr(tb.models)
    assert "s_in" in text and "s_out" in text and "m_status" in text
    assert "feed" not in text and "sums" not in text


def test_a_stream_wrapped_kernel_is_traced_inside_its_wrapper():
    _xbar, spec = _system_spec(_harness())
    (k,) = spec.kernels
    assert k.wrapper is not None and not k.hazards["memories"]
    assert spec.kernel_scope(k) == spec.scope_of(k) + ".kernel"
    assert spec.trace_scopes() == [spec.kernel_scope(k)]
    e, tspec = _spec()
    assert bram_hazard_manifest(e, tspec)["memories"] == []


def test_a_bram_wrapped_kernel_is_still_traced_at_its_wrappers_scope():
    from examples.bram_access.bram_access import bram_access_system

    _xbar, spec = _system_spec(bram_access_system())
    wrapped = [k for k in spec.kernels if k.wrapper is not None]
    assert wrapped and all(spec.kernel_scope(k) == spec.scope_of(k) for k in wrapped)
