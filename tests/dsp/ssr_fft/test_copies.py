"""Two identical blocks in one top keep their state apart (``plans/ssr_fft_as_block.md`` Stages 1-2).

A block's HLS body keeps its state in function statics, so two leaves that resolve to one C++ function
share it: csynth refuses, or passes and the RTL deadlocks.  The build numbers such blocks into copies
(:mod:`waveflow.build.hls_copies`), each its own function; a designer writes nothing for it.  And the
FFT's sources for several FFTs are written together, so a format two of them share keeps every width.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

import pytest

from waveflow.build.composite_gen import LoweringError, composite_top_spec
from waveflow.build.elaborate import structure_signature
from waveflow.build.hls_copies import assign_hls_copies
from waveflow.dsp.ssr_fft import hls
from waveflow.dsp.ssr_fft import model as m
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import StreamIFMaster, StreamIFSlave
from waveflow.hw.mem_stream import KernelTask
from waveflow.simulation.simulation import Simulation
from waveflow.streams import StreamArbiter


@dataclass
class TwoFfts(FreeRunMod):
    """Two FFTs side by side, nothing between them: the smallest top holding two of one configuration."""

    cpp_kernel_name: ClassVar[str | None] = "two_ffts"
    endpoint_port_widths: ClassVar[bool] = True
    L: int = 64
    inverse_b: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        self.fa = SsrFft(name=f"{self.name}_fa", sim=self.sim, L=self.L, reorder="pingpong")
        self.fb = SsrFft(name=f"{self.name}_fb", sim=self.sim, L=self.L, reorder="pingpong",
                         inverse=self.inverse_b)
        for c in (self.fa, self.fb):
            self.add_comp(c)
        self.s_a, self.m_a = self.fa.s_in, self.fa.m_out
        self.s_b, self.m_b = self.fb.s_in, self.fb.m_out
        self.boundary = ["s_a", "s_b", "m_a", "m_b"]


def _task_fns(spec) -> list[str]:
    return [t.task_fn for t in spec.tasks]


def test_two_identical_ffts_get_two_sets_of_functions():
    """Each FFT is one block call in the top (``plans/ssr_fft_as_block.md`` Stage 4); the two blocks, and
    every task inside each, are functions of their own."""
    top = TwoFfts(name="t", sim=Simulation())
    ns0, ns1 = hls.config_namespace(top.fa.geo), hls.config_namespace(top.fa.geo, 1)
    assert _task_fns(composite_top_spec(top)) == [f"{ns0}_block", f"{ns1}_block"]
    assert (top.fa.hls_instance, top.fb.hls_instance) == (0, 1)
    inner = [set(re.findall(r"hls::task t\d+\((\w+)", hls.render_block(f))) for f in (top.fa, top.fb)]
    assert len(inner[0]) == len(top.fa.tasks) and len(inner[1]) == len(top.fb.tasks)
    assert not inner[0] & inner[1]
    assert all(f.startswith(ns1 + "_") for f in inner[1])
    assert not any(f.startswith(ns1 + "_") for f in inner[0])      # copy 0's namespace prefixes copy 1's


def test_the_numbering_is_the_same_on_every_fresh_copy_and_idempotent():
    a, b = TwoFfts(name="t", sim=Simulation()), TwoFfts(name="u", sim=Simulation())
    assign_hls_copies(a)
    assign_hls_copies(a)                               # a second call finds nothing to do
    assert _task_fns(composite_top_spec(a)) == _task_fns(composite_top_spec(b))


def test_a_copy_is_the_same_hardware_to_the_structure_signature():
    """A calibration key is a digest of the signature: numbering must not move it."""
    plain = SsrFft(name="f", sim=Simulation(), L=64, reorder="pingpong")
    copy = SsrFft(name="f", sim=Simulation(), L=64, reorder="pingpong")
    copy.set_hls_copy(1)
    assert structure_signature(plain) == structure_signature(copy)


def test_a_single_fft_keeps_todays_names():
    fft = SsrFft(name="f", sim=Simulation(), L=64, reorder="pingpong")
    assert hls.config_key(fft.geo) == "L64_16_2_18_2"
    assert fft.tasks[0].kernel_task().task_fn == "ssr_fft_L64_16_2_18_2_in_reg"
    assert hls.render_wrappers(fft.geo, reorder="pingpong") == \
        hls.render_wrappers(fft.geo, reorder="pingpong", copy=0)


def test_different_configurations_are_left_alone():
    top = TwoFfts(name="t", sim=Simulation(), inverse_b=True)
    fns = _task_fns(composite_top_spec(top))
    assert len(set(fns)) == len(fns)
    assert (top.fa.hls_instance, top.fb.hls_instance) == (0, 0)


@dataclass
class TwoArbiters(FreeRunMod):
    cpp_kernel_name: ClassVar[str | None] = "two_arbs"

    def __post_init__(self) -> None:
        super().__post_init__()
        self.a = StreamArbiter(name=f"{self.name}_a", sim=self.sim, n_in=2, bitwidth=32)
        self.b = StreamArbiter(name=f"{self.name}_b", sim=self.sim, n_in=2, bitwidth=32)
        for c in (self.a, self.b):
            self.add_comp(c)


def test_two_identical_arbiters_are_numbered_too():
    top = TwoArbiters(name="t", sim=Simulation())
    assign_hls_copies(top)
    assert (top.a.hls_instance, top.b.hls_instance) == (0, 1)
    assert top.b.kernel_task().task_fn == "stream_arbiter_task_id"


@dataclass
class _Leaf(FreeRunMod):
    """A leaf with a hand-written body and no copies."""

    cpp_kernel_name: ClassVar[str | None] = "leaf"

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=32)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=32)
        self.add_endpoint(self.s_in)
        self.add_endpoint(self.m_out)

    def kernel_task(self) -> KernelTask:
        return KernelTask("leaf_task", "leaf_task.h", ("s_in", "m_out"))


@dataclass
class _StatelessLeaf(_Leaf):
    hls_stateless: ClassVar[bool] = True


@dataclass
class TwoLeaves(FreeRunMod):
    leaf_cls: type = _Leaf

    def __post_init__(self) -> None:
        super().__post_init__()
        for n in ("a", "b"):
            self.add_comp(self.leaf_cls(name=f"{self.name}_{n}", sim=self.sim))


def test_a_stateful_duplicate_with_no_copies_is_refused():
    with pytest.raises(LoweringError, match="share its static state"):
        assign_hls_copies(TwoLeaves(name="t", sim=Simulation()))


def test_a_stateless_duplicate_is_allowed():
    assign_hls_copies(TwoLeaves(name="t", sim=Simulation(), leaf_cls=_StatelessLeaf))


# -- Stage 2: the sources of several FFTs, written together ---------------------------------------------

def _widths(header) -> set[int]:
    return {int(w) for w in re.findall(r"read_array_elem_impl<(\d+)>", header.read_text())}


def test_a_shared_format_keeps_every_fft_s_widths(tmp_path):
    """The forward and inverse FFT at L = 1024 share ap_fixed<27,13>: the forward needs it at 216 and
    54 bits (its output word and lane), the inverse at 216 only.  Written one FFT at a time, the second
    call left the header without 54 -- csynth's ``unsupported_word_bw<54>``."""
    fwd, inv = m.Geometry(1024), m.Geometry(1024, inverse=True)
    inc = hls.write_builds([hls.FftBuild(fwd, reorder="pingpong"), hls.FftBuild(inv, reorder="pingpong")],
                           tmp_path, "include")
    assert _widths(inc / "complex__fixed27_13_array_utils.h") == {54, 216}


def test_write_sources_for_a_design_writes_each_copy(tmp_path):
    top = TwoFfts(name="t", sim=Simulation())
    inc = hls.write_sources_for(top, tmp_path, "include")
    geo = top.fa.geo
    for k in (0, 1):
        assert (inc / hls.config_header(geo, k)).is_file()
        wrappers = (inc / hls.wrappers_header(geo, k)).read_text()
        assert f"static void {hls.config_namespace(geo, k)}_in_reg(" in wrappers
    assert not (inc / hls.config_header(geo, 2)).exists()


def test_extra_widths_join_the_ffts_own(tmp_path):
    geo = m.Geometry(64)
    elem = next(e.elem for e in hls.lane_edges(geo) if e.name == "lane_in")
    inc = hls.write_sources(geo, tmp_path, "include", reorder="pingpong", extra_widths={elem: {256}})
    assert _widths(inc / "complex__fixed16_2_array_utils.h") == {32, 128, 256}
