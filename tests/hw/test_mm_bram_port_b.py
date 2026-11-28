"""A kernel on port B of a BRAM window, in pysim: the binding and its checks
(``plans/bram_window_port_b.md``, Stage 1).

The window's port B is a :class:`~waveflow.hw.bram.BramIFSlave` (``MemSlaveBramWindow.b_port``) that a
kernel's :class:`~waveflow.hw.bram.BramIFMaster` binds through a :class:`~waveflow.hw.bram.BramIF`, as
it binds a ``T2pBram``'s port: what the kernel writes through it is what the bus reads on port A, and
the reverse; the two ends are checked against each other when bound (the element, so the width; the
depth; the access).  In a device, ``mm_views``' ``BramWindow(..., port=...)`` makes the bind.  The same
kernel bound to ``T2pBram`` banks and to windows is ``tests/examples/test_aoa_capture.py``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

import numpy as np
import pytest

from waveflow.hw.bram import BramIF, BramIFMaster, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import FloatField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import StreamIFSlave
from waveflow.hw.mm_bram import MemSlaveBramWindow
from waveflow.hw.mm_device import BramWindow, QueueIn, build_mm_device
from waveflow.simulation.simulation import Simulation

CLK = Clock(freq=250e6)


def _window(sim, dw=128, nelem=64, **kw):
    return MemSlaveBramWindow(name="win", sim=sim, mem_dwidth=dw, nelem=nelem,
                              window=max(4096, nelem * dw // 8), clk=CLK, **kw)


def _bind(sim, win, *, element=None, nelem=None, access=None):
    port = BramIFMaster(name="k_ring", sim=sim,
                        element_type=element or word_element(int(win.mem_dwidth)),
                        nelem=int(win.nelem) if nelem is None else nelem,
                        access=access or win.port_b_access)
    bi = BramIF(name="k_ring_if", sim=sim, clk=CLK)
    bi.bind(ep_name="master", endpoint=port)
    bi.bind(ep_name="slave", endpoint=win.b_port)
    return port


def _word(dw: int, i: int) -> int:
    """A distinct *dw*-bit word for address *i*, every chunk different."""
    return sum(((0x1000 * (i + 1) + j) & ((1 << 64) - 1)) << (64 * j) for j in range(max(1, dw // 64))
               ) & ((1 << dw) - 1)


def _int(row) -> int:
    row = np.asarray(row, dtype=np.uint64).reshape(-1)
    return sum(int(c) << (64 * j) for j, c in enumerate(row))


@pytest.mark.parametrize("dw", [32, 64, 128, 512])
def test_what_the_kernel_writes_on_port_b_the_bus_reads_on_port_a(dw):
    sim = Simulation()
    win = _window(sim, dw, port_b_access="readwrite")
    port = _bind(sim, win)
    assert win.bound_kernel_port() is port
    assert port.read_latency == 1                       # bram_t2p.v's READ_LATENCY, through the bind
    for i in (0, 1, 17, 63):
        port.write(i, _word(dw, i))
    for i in (0, 1, 17, 63):
        got = win.s_mem.peek_read(1, i * dw // 8)
        assert _int(got[0]) == _word(dw, i), f"word {i}"
    # ...and the reverse: a bus write, read through the port
    k = max(1, dw // 64)
    bus = np.array([[(0xA0 + j) for j in range(k)]], dtype=np.uint64) if dw > 64 else \
        np.array([0xA5], dtype=np.uint64 if dw > 32 else np.uint32)
    list(win._on_write(bus, 5 * dw // 8))                # untimed (no record): the generator's body
    got = port.read(5)
    assert _int(got) == _int(bus[0] if dw > 64 else bus), "a bus write read through port B"
    with pytest.raises(IndexError, match="outside"):
        port.write(64, 1)                                # refused, not wrapped (the RTL would alias)


def test_a_block_written_through_port_b_is_one_row_a_word():
    """``write_pipelined`` of a wide block: ``(count, k)`` rows, the ``Words`` layout, as the bus side
    and ``T2pBram`` hold them; read back over the bus and through the port."""
    sim = Simulation()
    win = _window(sim, 128, port_b_access="readwrite")
    port = _bind(sim, win)
    rows = np.array([[3 * i, 3 * i + 1] for i in range(16)], dtype=np.uint64)

    def proc():
        yield from port.write_pipelined(rows, 8)
        got, _t = yield from port.read_pipelined(port.element_type, 16, 8)
        assert np.array_equal(got, rows)
        # 16 words at one a cycle, then the read: the fill and 16 more
        assert round(sim.env.now * CLK.freq) == 16 + 1 + 16

    sim.env.process(proc())
    sim.env.run()
    assert np.array_equal(win.s_mem.peek_read(16, 8 * 16), rows)


def test_the_bind_refuses_a_width_a_depth_or_an_access_that_disagrees():
    """Refused when bound -- at construction, never at RTL."""
    with pytest.raises(ValueError, match="element"):
        _bind(Simulation(), _window(Simulation(), 128), element=word_element(64))
    with pytest.raises(ValueError, match="32x128"):
        _bind(Simulation(), _window(Simulation(), 128, nelem=64), nelem=32)
    with pytest.raises(ValueError, match="access"):
        _bind(Simulation(), _window(Simulation(), 128, port_b_access="read"), access="write")


def test_the_window_refuses_a_port_b_it_cannot_be():
    sim = Simulation()
    with pytest.raises(ValueError, match="one width"):
        _window(sim, 128, element_type=word_element(64))
    with pytest.raises(ValueError, match="raw bus words"):
        _window(sim, 32, element_type=FloatField.specialize(bitwidth=32))
    with pytest.raises(ValueError, match="access must be one of"):
        _window(sim, 128, port_b_access="rw")


def test_port_b_methods_still_work_and_an_unbound_port_is_idle():
    """``port_b_read`` / ``port_b_write`` (the methods existing models use) are unchanged: untimed, the
    address wrapped modulo the depth as the RTL's ``mem[addr[AW-1:0]]`` does."""
    sim = Simulation()
    win = _window(sim, 128, nelem=8)
    assert win.bound_kernel_port() is None
    win.port_b_write(9, (5 << 64) | 7)                   # 9 mod 8 = 1
    assert win.port_b_read(1) == (5 << 64) | 7
    assert list(win.s_mem.peek_read(1, 16)[0]) == [7, 5]


# --- in a device: mm_views binds port B --------------------------------------------------------------

def ring_writer(n_banks: int, *, nelem: int = 64, dw: int = 128, access: str = "write",
                spec_nelem: int | None = None, spec_access: str | None = None,
                leaf: str = "mm_bram_port", ring_dw: int | None = None):
    """A kernel type with ``n_banks`` ring ports and a queue in, declaring a window per bank."""

    @dataclass
    class RingWriter(FreeRunMod):
        mm_views: ClassVar[tuple] = (
            QueueIn("qin", port="s_in", depth=16),
            *(BramWindow(f"ring{b}", nelem=spec_nelem or nelem, port=f"ring_b{b}",
                         access=spec_access or access, bram_leaf=leaf) for b in range(n_banks)),
        )

        def __post_init__(self) -> None:
            super().__post_init__()
            self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=dw)
            self.add_endpoint(self.s_in)
            for b in range(n_banks):
                ep = BramIFMaster(name=f"{self.name}_ring_b{b}", sim=self.sim,
                                  element_type=word_element(ring_dw or dw), nelem=nelem,
                                  access=access)
                setattr(self, f"ring_b{b}", ep)
                self.add_endpoint(ep)

    return RingWriter


@pytest.mark.parametrize("n_banks", [1, 4])
@pytest.mark.parametrize("leaf", ["mm_bram_port", "mm_bram_port_pipe"])
def test_build_mm_device_binds_each_bank_to_the_kernel(n_banks, leaf):
    sim = Simulation()
    k = ring_writer(n_banks, leaf=leaf)(name="cap", sim=sim)
    dev = build_mm_device(k, sim=sim, clk=CLK, mem_dwidth=128)
    assert sorted(dev.rtl_ifs) == sorted(f"k_ring{b}" for b in range(n_banks))
    for b in range(n_banks):
        win = dev.views[f"ring{b}"]
        assert win.bound_kernel_port() is getattr(k, f"ring_b{b}")
        assert (win.bram_leaf, win.port_b_access, int(win.nelem)) == (leaf, "write", 64)
        assert dev.rtl_ifs[f"k_ring{b}"].endpoints["slave"] is win.b_port
        # what the kernel writes in bank b, the bus reads at view b's window
        getattr(k, f"ring_b{b}").write(3, _word(128, 100 + b))
        assert _int(win.s_mem.peek_read(1, 3 * 16)[0]) == _word(128, 100 + b)
    assert dev.adaptor is not None and len(dev.adaptor.views) == n_banks + 1


def test_build_mm_device_refuses_a_window_that_disagrees_with_its_port():
    sim = Simulation()
    with pytest.raises(ValueError, match="32x128"):
        build_mm_device(ring_writer(1, spec_nelem=32)(name="a", sim=sim), sim=sim, clk=CLK,
                        mem_dwidth=128)
    with pytest.raises(ValueError, match="access"):
        build_mm_device(ring_writer(1, spec_access="read")(name="b", sim=sim), sim=sim,
                        clk=CLK, mem_dwidth=128)
    with pytest.raises(ValueError, match="one width"):              # a 128-bit port, a 64-bit bus
        build_mm_device(ring_writer(1, dw=64, ring_dw=128)(name="c", sim=sim), sim=sim, clk=CLK,
                        mem_dwidth=64)

    @dataclass
    class Wrong(FreeRunMod):
        mm_views: ClassVar[tuple] = (BramWindow("ring", nelem=64, port="s_in"),)

        def __post_init__(self) -> None:
            super().__post_init__()
            self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=128)
            self.add_endpoint(self.s_in)

    with pytest.raises(TypeError, match="BramIFMaster"):
        build_mm_device(Wrong(name="d", sim=sim), sim=sim, clk=CLK, mem_dwidth=128)
