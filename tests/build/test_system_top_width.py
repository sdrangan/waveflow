"""A stream net as wide as its link (``plans/stream_width_and_views.md``, Part A), without tools.

A net's width is the larger of the bus width and its link's (the pysim ``StreamIF.bitwidth``, rounded
up to bytes).  The device is ``examples/bram_ring/wide_ring.py``'s: a 512-bit sample input from the
testbench on a 128-bit bus.  A FIFO on a wide link needs two kernels, so a pair of pass-through kernels
is built here.  That every link at or below the bus width keeps its net -- every existing top
byte-identical -- is ``tests/build/test_system_top_unchanged.py``; the RTL gate is
``tests/examples/test_wide_ring_xsi.py``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import SimpleNamespace
from typing import ClassVar

import pytest

from examples.bram_ring.wide_ring import wide_ring_system
from waveflow.build.composite_gen import ExtPort
from waveflow.build.hwcodegen import LoweringError
from waveflow.build.system_top import (
    KernelRtl,
    SystemTopSpec,
    _check_net_width,
    net_width,
    render_system_tb,
    system_tb_spec,
    system_top_spec,
)
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import StreamIF, StreamIFMaster, StreamIFSlave
from waveflow.hw.mem_stream import KernelTask


def _module(text: str, name: str) -> str:
    return re.search(rf"^module {name} \((.*?)\);\n(.*?)^endmodule", text, re.M | re.S).group(0)


def test_the_rule():
    assert [net_width(b, 128) for b in (None, 16, 128, 129, 512)] == [128, 128, 128, 136, 512]
    assert net_width(32, 184) == 184 and net_width(512, 64) == 512


def test_a_link_wider_than_the_bus_gets_a_net_of_its_width():
    """The sample input is 512 bits on a 128-bit bus: its net, the top's port, the device sub-top's
    port and the kernel's pins at 512 (no slice), TKEEP / TSTRB a bit a byte; every other net 128."""
    spec = SystemTopSpec.from_system(wide_ring_system())
    assert spec.dw == 128
    widths = {n.name: n.width for n in spec.nets}
    assert widths.pop("data_if") == 512 and set(widths.values()) == {128}, widths
    v = spec.render_verilog()
    top, sub = _module(v, spec.top), _module(v, "wide_ring_256_wr")
    for text in (top, sub):
        assert "input  wire [511:0] data_if_TDATA" in text
        assert "input  wire [63:0] data_if_TKEEP" in text and "input  wire [63:0] data_if_TSTRB" in text
        assert "input  wire [127:0] cmd_if_TDATA" in text
    assert ".s_data_TDATA(data_if_TDATA)," in sub          # the whole net: the port is 512 too
    assert "data_if_TDATA[" not in v                       # never sliced, never padded
    k = next(k for k in spec.kernels if k.inst == "u_wr")
    assert {p.name: p.width for p in k.ports if p.kind.startswith("axis")} == {
        "s_cmd": 128, "s_data": 512, "m_resp": 128, "m_rd": 128, "s_cfg": 128, "m_status": 128}


def test_the_testbench_drives_it_at_its_width():
    """The XSI harness: the sample driver's ``AxisMaster`` takes 8 chunks a beat, the 128-bit
    models 2 -- from each participant's own width, beside the bus's."""
    sysm = wide_ring_system()
    spec = SystemTopSpec.from_system(sysm)
    _main, files = render_system_tb(spec, system_tb_spec(spec, sysm.xbar, [], graph=sysm))
    h = files[f"{spec.top}_tb_harness.h"]
    assert f"data_if(sim.dut(), {spec.top}_ports::data_if, {{}}, 8)" in h
    assert f"cmd_if(sim.dut(), {spec.top}_ports::cmd_if, {{}}, 2)" in h
    assert f"out_if(sim.dut(), {spec.top}_ports::out_if, 2)" in h


# --- a wide link between two kernels: its FIFO -----------------------------------------------------

@dataclass
class _Pass(FreeRunMod):
    """A pass-through kernel whose ports are its endpoints' width (a top of its own is never built:
    only its spec)."""

    cpp_kernel_name: ClassVar[str | None] = "wide_pass"
    endpoint_port_widths: ClassVar[bool] = True
    bits: HwParam[int] = 512

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=int(self.bits))
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=int(self.bits))
        self.add_endpoint(self.s_in)
        self.add_endpoint(self.m_out)

    def kernel_task(self) -> KernelTask:
        return KernelTask(task_fn="wide_pass_task", header="wide_pass_task.h",
                          signature=("s_in", "m_out"))

    def run_iter(self):
        w = yield from self.s_in.get()
        yield from self.m_out.write(w)


def _pair(bits: int = 512, depth: int = 64, bus: int = 128):
    from waveflow.hw.clock import Clock
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink

    sim, clk = Simulation(), Clock(freq=250e6)
    a, b = _Pass(name="a", sim=sim, bits=bits), _Pass(name="b", sim=sim, bits=bits)
    drv = StreamDriver(name="drv", sim=sim, bitwidth=bits, in_bundle="vectors/x", has_tlast=True)
    snk = StreamSink(name="snk", sim=sim, bitwidth=bits, out_bundle="vectors/y", has_tlast=True)

    def link(name, m, s, d=None):
        i = StreamIF(name=name, sim=sim, clk=clk, bitwidth=bits,
                     **({} if d is None else {"depth": d}))
        i.bind(ep_name="master", endpoint=m)
        i.bind(ep_name="slave", endpoint=s)

    link("x_if", drv.stream_ep, a.s_in)
    link("ab", a.m_out, b.s_in, depth)
    link("y_if", b.m_out, snk.stream_ep)
    return system_top_spec(None, [a, b], top="wide_pair", data_width=bus)


def test_a_wide_link_between_kernels_gets_a_fifo_of_its_width():
    """Kernel to kernel at 512 bits on a 128-bit system: the link (deeper than the default) is an
    ``mm_sync_fifo`` of ``W = 513`` -- TLAST beside 512 bits -- in the top, between the two sub-tops,
    each of whose ports is 512 bits; the inventory says the same parameters."""
    spec = _pair()
    assert {n.name: (n.width, n.fifo_depth) for n in spec.nets} == {
        "x_if": (512, 0), "ab": (512, 64), "y_if": (512, 0)}
    v = spec.render_verilog()
    top = _module(v, "wide_pair")
    assert "mm_sync_fifo #(.W(513), .DEPTH(64)) u_ab_ff (" in top
    assert "wire [512:0] ab_ff_dout;" in top and "assign ab_q_TDATA = ab_ff_dout[511:0];" in top
    assert "assign ab_q_TLAST = ab_ff_dout[512];" in top
    assert "wire [511:0] ab_TDATA;" in top and "wire [511:0] ab_q_TDATA;" in top
    assert "output wire [511:0] ab_TDATA" in _module(v, "wide_pair_a")
    assert "input  wire [511:0] ab_q_TDATA" in _module(v, "wide_pair_b")
    (ff,) = [i for i in spec.instances() if i.module == "mm_sync_fifo"]
    assert ff.params == {"W": 513, "DEPTH": 64}


def test_the_same_pair_at_the_bus_width_is_the_bus_width():
    """The control: the pair at 64 bits on a 128-bit system keeps 128-bit nets, the ports taking the
    low bits -- today's rule, unchanged."""
    spec = _pair(bits=64)
    assert {n.width for n in spec.nets} == {128}
    v = spec.render_verilog()
    assert "mm_sync_fifo #(.W(129), .DEPTH(64)) u_ab_ff (" in v
    assert ".m_out_TDATA(ab_TDATA[63:0])" in v and "assign ab_TDATA[127:64] = 64'd0;" in v


# --- what is refused, by the link's name -----------------------------------------------------------

def test_a_kernel_port_at_the_bus_width_on_a_wide_link_is_refused():
    """A kernel type without ``endpoint_port_widths``: its csynth top's ``s_data`` is the bus width,
    its link 512 -- the two ends of the link would be different widths at RTL."""
    sysm = wide_ring_system(port_widths=False)
    with pytest.raises(LoweringError, match=r"stream link 'data_if' \(512 bits.*u_wr\.s_data is 128 "
                                            r"bits.*endpoint_port_widths"):
        SystemTopSpec.from_system(sysm)


def _end(inst: str, name: str, width: int, kind: str = "axis_in"):
    return (KernelRtl(module="m", inst=inst, ports=()), ExtPort("", (), name, kind, None, width))


def test_a_kernel_port_wider_than_its_net_is_refused():
    """A port wider than its link's net would lose its high bits on it (never silently)."""
    with pytest.raises(LoweringError, match=r"stream link 'l'.*u_k\.s_in is 256 bits, wider than "
                                            r"the net"):
        _check_net_width(SimpleNamespace(name="l", bitwidth=128), 128, 128, None,
                         _end("u_k", "s_in", 256), "in")


def test_a_view_on_a_wide_link_is_refused():
    """A view's leaf is the bus width: a wide link must join kernels or leave the top."""
    iface = SimpleNamespace(name="l", bitwidth=512)
    with pytest.raises(LoweringError, match=r"stream link 'l'.*its producer is a memory-mapped view"):
        _check_net_width(iface, 512, 128, None, _end("u_k", "s_in", 512), "")
    _check_net_width(iface, 512, 128, None, _end("u_k", "s_in", 512), "in")     # the testbench: fine


def test_a_port_a_byte_narrower_than_a_non_byte_net_pads_only_tdata():
    """A 32-bit port on a 36-bit net (an S = 1 NCO with an 18-bit (I, Q) word, plans/nco_cordic.md
    6b): TDATA is narrower, but TKEEP / TSTRB have 4 bits either way -- no zero-width pad."""
    from waveflow.build.system_top import _narrow_bits

    port = SimpleNamespace(kind="axis_out", width=32)
    assert _narrow_bits(port, "TDATA", 36) == 32
    assert _narrow_bits(port, "TKEEP", 36) == 0 and _narrow_bits(port, "TSTRB", 36) == 0
    assert _narrow_bits(port, "TKEEP", 64) == 4                  # a whole-byte net still pads
