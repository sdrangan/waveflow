"""passthru.py -- ``StreamPass``: one stream in, the same stream out, a word a cycle.

The block changes nothing: every word read is written, TLAST included (a framed stream), or a plain word
stream framed by count copied as it comes.  It exists for what it puts **between** two things: a FIFO.
Its use is a calibration shell (:mod:`waveflow.hw.shell`), which puts one on every port of the module it
calibrates, so that the module's ports are internal FIFOs -- as they are inside the composite the module
is used in -- and not the top-level AXI-Stream ports of a build of its own.  A stage's own spans are not
the same on the two (``plans/ssr_fft_platform_ledger.md``, Stage 4: post's loops a cycle shorter inside
the filter bank than at its own ports).

Build parameters: ``bitwidth`` and ``framed`` (``True``: framed ports, a ``FramedStreamIF`` on each
side; ``False``: plain word streams, with or without a TLAST pin at a top's port -- ``has_tlast``).

The HLS bodies (``src/stream_pass_task.h``) are templated on the width, a copy ``K`` and, framed, on each
port's word type, supplied by the generator where the block sits (``KernelTask.framed``).  The body keeps
no state, so ``K`` is for naming alone: two passes of one width and framing in a top take two copies, and
are two RTL instances the trace manifest names (:class:`~waveflow.build.hls_copies.HlsCopy`; the shell
numbers them).  :class:`StreamPassStep`
copies them into a build.  ``docs/guide/streams/pass.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from waveflow.build.hls_copies import HlsCopy
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import (
    FramedStreamIFMaster,
    FramedStreamIFSlave,
    StreamIFMaster,
    StreamIFSlave,
)
from waveflow.streams.arbiter import copy_burst
from waveflow.streams.body_step import StreamBodyStep
from waveflow.utils.burst_io import StreamBurst

__all__ = ["StreamPass", "StreamPassStep"]


@dataclass
class StreamPass(HlsCopy, FreeRunMod):
    """``s_in`` to ``m_out``, every word unchanged, a word a cycle.

    Build parameters: ``bitwidth``, ``framed`` (framed ports, or plain word streams) and ``has_tlast``
    (a plain stream's TLAST pin at a top's port: carried, never used)."""

    cpp_kernel_name: ClassVar[str | None] = "stream_pass"
    #: Its body keeps no state across firings (no function statics), so several in one top may share
    #: the one C++ function (``waveflow.build.hls_copies``).
    hls_stateless: ClassVar[bool] = True
    #: A word in, the same word out: it reads whenever its output has room.
    drains_inputs: ClassVar[bool] = True

    bitwidth: HwParam[int] = 32
    framed: HwParam[bool] = True
    has_tlast: HwParam[bool] = False
    clk: Clock = field(default_factory=lambda: Clock(freq=100e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        w = int(self.bitwidth)
        if self.framed:
            self.s_in = FramedStreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=w)
            self.m_out = FramedStreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=w)
        else:
            t = bool(self.has_tlast)
            self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=w, has_tlast=t)
            self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=w, has_tlast=t)
        self.add_endpoint(self.s_in)
        self.add_endpoint(self.m_out)

    def kernel_task(self):
        """The framework body: framed ports take their word types from the generator; plain streams
        are ``ap_uint<W>`` on both sides."""
        from waveflow.hw.mem_stream import KernelTask

        # The copy is always explicit: in the framed body the port types follow it, so a pass without it
        # would put a type in K's place.  The shell numbers passes that would collide.
        targs = (int(self.bitwidth), int(self.hls_instance))
        if self.framed:
            return KernelTask("stream_pass_task", "stream_pass_task.h", ("s_in", "m_out"),
                              template_args=targs, framed=("s_in", "m_out"))
        return KernelTask("stream_pass_raw_task", "stream_pass_task.h", ("s_in", "m_out"),
                          template_args=targs)

    def run_iter(self):
        """One burst, copied as it arrives (the body's word-a-firing loop, a burst at a time)."""
        yield from copy_burst(self.s_in, self.m_out)

    def workload(self, kind: str = "test") -> dict:
        """The block's own scenario: bursts of 1 to 17 words, from a fixed seed."""
        rng = np.random.default_rng(5)
        top = 1 << min(int(self.bitwidth), 63)
        lengths = (1, 3, 8, 1, 17, 2) if kind == "test" else (64,) * 8
        return {"s_in": [StreamBurst(rng.integers(0, top, n, dtype=np.uint64), bool(self.framed))
                         for n in lengths]}

    def golden(self, kind: str = "test") -> dict:
        """The same bursts, unchanged."""
        return {"m_out": [np.asarray(b.words, dtype=np.uint64) for b in self.workload(kind)["s_in"]]}


class StreamPassStep(StreamBodyStep):
    """Copy ``stream_pass_task.h`` into a build (``output_dir`` relative to the build root)."""

    KEY = "stream_pass_task"
