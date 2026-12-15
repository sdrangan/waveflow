"""``SsrFft`` -- the full-rate SSR FFT as a Waveflow composite (F3 of ``plans/ssr_fft.md``).

One child per ``hls::task``, in the order :func:`.hls.task_instances` lists them::

    lanes_in -> tp0 .. tp{S-2} -> st0 -> cm0 -> ... -> st{S-1} -> rc -> rw =SOB=> rr -> lanes_out

Every arrow but one is a ``StreamIF`` carrying one ``RadixWord`` per beat (``R`` complex samples);
the one between ``rw`` and ``rr`` is a ``StreamOfBlocksIF`` (the reorder's frame buffer).  The
boundary is ``VitisFft``'s port group -- ``R`` input lanes, ``R`` output lanes, one sample a word --
so the two modules are interchangeable in a design, and share a testbench and a golden.

**The pysim is per frame, per child.**  Each child reads a frame, transforms it with the model's own
function for that block (:mod:`.model`), and writes it *cut-through*: the output starts ``lat``
cycles after the frame's **first** word arrived (``write_pipelined``), not after its last, because
the hardware streams -- a store-and-forward pysim would charge every child the frame transfer and
put ``3S`` frames of latency on a chain that has a handful.  ``lat`` is analytic here
(:func:`latency_cycles`); F5 calibrates it.

The C++ of each child is a wrapper over the generic body (:mod:`.hls`), so ``kernel_task`` names the
wrapper and the build writes it.  No arithmetic lives in this file.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import numpy as np
import simpy

from waveflow.build.hls_copies import HlsCopy
from waveflow.hw.arrayutils import read_array, write_array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataArray, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import (SobIFMaster, SobIFSlave, StreamIF, StreamIFMaster, StreamIFSlave,
                                   StreamOfBlocksIF)
from waveflow.hw.mem_stream import KernelTask
from waveflow.utils import complexutils as cx

from . import hls
from . import model as m
from .chain import Chain, chain_for, modelled
from .types import EdgeType, edge_types

#: In-flight frames a child may hold: read, transformed, not yet written.  Two is enough for the
#: largest latency here to overlap the next frame's intake (lat < L/R for every block but none).
MAX_INFLIGHT = 4

#: The lengths whose interval after a gap (:class:`GapRhythm`) was measured at RTL -- exact on every frame,
#: constant and random gaps (Vitis / xsim 2025.1, ``plans/osfb_pysim_fidelity.md`` Section 6).  Any other
#: length the rule reaches gets it by structure, unmeasured; ``L = 16`` does not (see :class:`GapRhythm`).
GAP_RULE_MEASURED = (64, 256, 1024, 4096)


class GapRhythm:
    """The interval after an input gap, set by the transposer's last commutator ``tp{S-2}``.

    Measured at RTL (``L = 64, 256, 1024, 4096``; Vitis / xsim 2025.1): frames back to back leave every
    ``L/R`` cycles, but a frame that follows its predecessor after **any** idle cycle starts no earlier
    than ``max(2L/R, L/R + g)`` after it -- every frame of a run of constant gaps and of random ones,
    exactly.  ``tp{S-2}`` (block size ``L/16``) is the task: its input stream fills and stretches, its
    output carries each frame as ``L/R`` consecutive words, ``2L/R`` apart.  Not at ``L = 16`` (there
    the transposer has one commutator, block size 1): each frame's latency moves by up to 3 cycles with
    the gaps before and after it, an arrival-phase effect as ``VitisFft``'s
    (``docs/guide/vitis_l1/fft/timing.md``), with no frame-time lost.  So ``L = 16`` keeps ``L/R + g``:
    within 3 cycles of the RTL's interval frame by frame, the same total on random gaps, and up to 13
    cycles behind over 11 frames at a constant 1-cycle gap (where the RTL alternates 8 and 4).

    **Counted from the arrivals** (the user's decision, ``plans/osfb_pysim_fidelity.md`` Section 8): a gap
    is taken between the frames as they arrive (the first word of one less a frame after the first word of
    the other), and a frame starts no earlier than its arrival, nor than ``prev_start + 2L/R`` after a gap
    (``prev_start + L/R`` back to back).  That is the FFT's behaviour at its input, and lands a design whose
    kernels feed the FFT when their data is ready on its RTL (``examples/os_filterbank``).  **Its limit:** at
    RTL a source the FFT stalls offers its next frame only its own gap after the FFT took its last word, and
    pysim's links move a burst at a time, so they do not stall a source word by word (not modelled:
    word-by-word back-pressure was rejected as too slow for pysim, 2026-11-22, the user;
    ``plans/osfb_pysim_fidelity.md`` Section 7).  A testbench driver that waits its gap after a stalled frame
    is therefore early in pysim: on random gaps up to ``2L/R`` its run is 6-8% short of the RTL's
    (``tests/dsp/ssr_fft/test_hw.py``); constant gaps and back-to-back frames stay exact."""

    def __init__(self, n_words: int, period: float) -> None:
        self.n, self.per = int(n_words), float(period)
        self.prev_arrival: float | None = None
        self.prev_start = 0.0

    def start(self, arrival: float, earliest: float) -> float:
        """The frame's start: *arrival* is its first word's arrival, *earliest* the soonest the reader
        can start it (its first word as read)."""
        frame = self.n * self.per
        if self.prev_arrival is None:
            s = earliest
        else:
            gap = arrival - (self.prev_arrival + frame)
            s = max(earliest, self.prev_start + (frame if gap < 0.5 * self.per else 2 * frame))
        self.prev_arrival, self.prev_start = arrival, s
        return s


def gap_rhythm(geo: m.Geometry, period: float) -> GapRhythm | None:
    """The :class:`GapRhythm` for a geometry, or ``None`` at ``L = 16`` (the transposer's last commutator
    of block size 1, where the RTL keeps ``L/R + g`` in total)."""
    return GapRhythm(geo.n_words, period) if geo.L >= 64 else None


def block_type(geo: m.Geometry) -> type[DataArray]:
    """The reorder's block: one frame of raw ``rc`` words (``hls::stream_of_blocks<ap_uint<W>[L/R]>``)."""
    rc = {e.name: e for e in edge_types(geo)}["rc"]
    return DataArray.specialize(IntField.specialize(bitwidth=rc.bitwidth, signed=False),
                                max_shape=(geo.n_words,))


def latency_cycles(t: hls.TaskInstance) -> int:
    """First word in -> first word out, per task -- analytic, trimmed once against RTL (F5).

    The fixed terms were first csynth's pipeline depths (commutator +5, stage 5, lanes 2), which
    put the first frame ~1.9 cycles per task late against XSI at L = 16, 64, 1024 -- the pysim's own
    channel hop already charges some of it.  Trimmed by 2 each; the interval was exact before and
    after.

    A commutator delays every sample ``(R-1)*D`` ticks (its definition), plus its pipeline; a stage
    and a lane adaptor are their pipeline depth (csynth: 3-5); the SOB reader starts a frame a few
    cycles after the writer commits it, which is what ``reorder_write``'s ``n_words`` charges.
    """
    if t.kind == "commutator":
        return 3 * t.d + 3
    if t.kind == "commutator_buf":
        # A whole group (R*D words) in before its first word leaves, plus its pipeline.  Traced at RTL
        # (Vitis / xsim 2025.1, L = 64, 256, 1024; plans/ssr_fft_gap_throughput.md Stage 2), channel write
        # to channel write: 4D + 2 where the banks are registers (D <= 4, depth 2), 4D + 3 where csynth put
        # them in BRAM (D >= 16, depth 3).  Less 1, as for the delay line (3D + 4 there): the pysim hop.
        return 4 * t.d + (2 if t.d >= 16 else 1)
    if t.kind == "reorder_pingpong":
        return t.d + 1                       # a whole frame in before its first word can leave
    if t.kind in ("pass", "dir_in"):
        return 0
    # reorder_read: the SOB reader re-enters (and re-acquires its lock) once a frame; 5 is what XSI
    # measures on the RadixWord boundary -- an interval of L/R + 5 (L/R + 4 with lanes=True).
    return {"stage": 3, "lanes_in": 0, "lanes_out": 0, "reorder_write": 0, "reorder_read": 5}[t.kind]


@dataclass
class SsrTask(FreeRunMod):
    """One task of an :class:`SsrFft`: its ports, its wrapper, and its frame-level pysim."""

    cpp_kernel_name: ClassVar[str | None] = None

    geo: m.Geometry = None
    task: hls.TaskInstance = None
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    timed: bool = True
    #: Which of this task's ports are the FFT's boundary: those carry frames as TLAST-delimited
    #: bursts in pysim, as the testbench's drivers and sinks do.
    boundary_ports: tuple[str, ...] = ()
    #: Run no process: the parent's flat pysim (``SsrFft(pysim="flat")``) does this task's work.
    #: The task still exists -- its ports, its wrapper, its place in the generated top.
    passive: bool = False
    #: Which copy of its FFT's generated functions this task is (:meth:`SsrFft.set_hls_copy` sets it).
    hls_instance: ClassVar[int] = 0

    def run_proc(self):
        return None if self.passive else super().run_proc()

    def __post_init__(self) -> None:
        super().__post_init__()
        self._edges = {e.name: e for e in edge_types(self.geo) + hls.lane_edges(self.geo)}
        self._slots = simpy.Container(self.sim.env, init=MAX_INFLIGHT, capacity=MAX_INFLIGHT)
        self._wlock = simpy.Resource(self.sim.env, capacity=1)
        self.lat = latency_cycles(self.task)
        #: The transposer's last commutator sets the interval after a gap (:class:`GapRhythm`) -- the
        #: delay-line commutator's; the buffered one keeps ``L/R + g``, so it has none.
        self._rhythm = (gap_rhythm(self.geo, self.clk.period)
                        if self.timed and self.task.kind == "commutator"
                        and self.task.inst == f"tp{self.geo.S - 2}" else None)
        for name, ty in self.task.params:
            ep = self._make_endpoint(name, ty)
            setattr(self, name, ep)
            self.add_endpoint(ep)

    # -- structure ----------------------------------------------------------------------------
    def _edge_of(self, ty: str) -> EdgeType:
        return self._edges[ty.split("::e_")[1].split("::")[0]]

    def _make_endpoint(self, name: str, ty: str):
        if "stream_of_blocks" in ty:
            cls = SobIFMaster if name.startswith("m_") else SobIFSlave
            return cls(name=f"{self.name}_{name}", sim=self.sim, element_type=block_type(self.geo))
        cls = StreamIFMaster if name.startswith("m_") else StreamIFSlave
        bw = hls.DIR_W if ty == hls.DIR_STREAM else self._edge_of(ty).bitwidth
        return cls(name=f"{self.name}_{name}", sim=self.sim, bitwidth=bw,
                   has_tlast=name in self.boundary_ports)

    def _read_dir(self):
        """A runtime build's frame direction (one word on ``s_dir``): the geometry to compute with."""
        d = np.asarray((yield from self.s_dir.get(nwords_max=1)))
        if d.shape[0] != 1:
            raise RuntimeError(f"{self.name}: a direction is one word a frame, got {d.shape[0]}")
        return self.geo.direction(bool(int(d.reshape(-1)[0]) & 1))

    def kernel_task(self) -> KernelTask:
        k = int(self.hls_instance)
        return KernelTask(f"{hls.config_namespace(self.geo, k)}_{self.task.inst}",
                          hls.wrappers_header(self.geo, k),
                          tuple(name for name, _ in self.task.params))

    # -- pysim helpers ------------------------------------------------------------------------
    def _get_words(self, ep, n: int):
        """Exactly *n* words from *ep* (``get`` may deliver them in pieces), and when the first
        arrived: the anchor a cut-through write is timed from."""
        parts, have, t_first = [], 0, None
        while have < n:
            got = np.asarray((yield from ep.get(nwords_max=n - have)))
            if got.shape[0] == 0:
                raise RuntimeError(f"{self.name}: {ep.name} stopped mid-frame")
            if t_first is None:
                t_first = self.now - (got.shape[0] - 1) * self.clk.period
            parts.append(got)
            have += got.shape[0]
        return np.concatenate(parts, axis=0), t_first

    def _unpack(self, words, e: EdgeType) -> tuple[np.ndarray, np.ndarray]:
        v = read_array(words, elem_type=e.elem, word_bw=e.bitwidth, shape=words.shape[0] * e.R).val
        return (np.asarray(v["re"], dtype=np.int64).reshape(-1, e.R),
                np.asarray(v["im"], dtype=np.int64).reshape(-1, e.R))

    def _pack(self, re: np.ndarray, im: np.ndarray, e: EdgeType):
        return write_array(cx.make_complex(re.reshape(-1), im.reshape(-1), e.fmt),
                           elem_type=e.elem, word_bw=e.bitwidth)

    @staticmethod
    def _store(ep, words, start: float, lock: simpy.Resource):
        """The deferred write: a pure function of its arguments, as ``call_after`` requires."""
        with lock.request() as req:
            yield req
            yield from ep.write_pipelined(words, start)

    def _emit(self, ep, words, t_first: float):
        start = t_first + self.lat * self.clk.period if self.timed else self.now
        self.call_after(0, self._store, ep, words, start, self._wlock, slot=self._slots)


@dataclass
class SsrStream(SsrTask):
    """A word-in, word-out child: a commutator, a stage, or the ping-pong reorder."""

    def run_iter(self):
        n = self.geo.n_words
        yield self._slots.get(1)
        e_in = self._edge_of(dict(self.task.params)["s_in"])
        e_out = self._edge_of(dict(self.task.params)["m_out"])
        geo = self.geo
        if self.task.kind == "dir_in":           # the frame's direction, a copy to every stage
            d = np.asarray((yield from self.s_dir.get(nwords_max=1)))
            for s in range(self.geo.S):
                yield from getattr(self, f"m_dir_{s}").write(d)
        elif self.task.kind == "stage" and self.geo.runtime:
            geo = yield from self._read_dir()
        words, t0 = yield from self._get_words(self.s_in, n)
        if self._rhythm is not None:
            t0 = self._rhythm.start(self.s_in.last_stamp.first, t0)
        if self.task.kind in ("pass", "dir_in"):
            self._emit(self.m_out, words, t0)
            return
        if self.task.kind == "reorder_pingpong":
            out = np.empty_like(words)
            out[m.reorder_word_perm(self.geo)] = words      # whole words: no unpacking needed
            self._emit(self.m_out, out, t0)
            return
        re, im = self._unpack(words, e_in)
        if self.task.kind == "stage":
            re, im = m.stage(geo, self.task.s, re, im)
        else:
            re, im = m.commute(re, self.task.d), m.commute(im, self.task.d)
        self._emit(self.m_out, self._pack(re, im, e_out), t0)


@dataclass
class SsrLanes(SsrTask):
    """The boundary: ``R`` sample lanes joined into words (``lanes_in``), or split (``lanes_out``)."""

    def run_iter(self):
        n = self.geo.n_words
        yield self._slots.get(1)
        if self.task.kind == "lanes_in":
            re, im, t0 = yield from self._read_lanes()
            self._emit(self.m_out, self._pack(re, im, self._edges["in"]), t0)
        else:
            e_in = self._edge_of(dict(self.task.params)["s_in"])
            words, t0 = yield from self._get_words(self.s_in, n)
            re, im = self._unpack(words, e_in)
            start = t0 + self.lat * self.clk.period if self.timed else self.now
            self.call_after(0, self._store_lanes, self._lane_ports(), self._lane_words(re, im),
                            start, self._wlock, slot=self._slots)

    def _read_lanes(self):
        """``lanes_in``: one frame off each of the ``R`` lanes, joined -- ``(re, im, t0)``, ``t0``
        the earliest lane's first word."""
        from waveflow.vitis_l1.hw import _unpack_complex
        n, R = self.geo.n_words, self.geo.R
        got: dict = {}

        def lane(j):
            got[j] = yield from self._get_words(getattr(self, f"s_in_{j}"), n)

        yield self.env.all_of([self.env.process(lane(j)) for j in range(R)])
        t0 = min(got[j][1] for j in range(R))
        re = np.zeros((n, R), dtype=np.int64)
        im = np.zeros((n, R), dtype=np.int64)
        for j in range(R):
            re[:, j], im[:, j] = _unpack_complex(got[j][0], self.geo.in_w)
        return re, im, t0

    def _lane_ports(self) -> list:
        return [getattr(self, f"m_out_{j}") for j in range(self.geo.R)]

    def _lane_words(self, re: np.ndarray, im: np.ndarray) -> list:
        """``lanes_out``: a frame split into one word stream per lane, at the output width."""
        from waveflow.vitis_l1.hw import _pack_complex
        w = self.geo.out_fmt.W
        return [_pack_complex(re[:, j], im[:, j], w) for j in range(self.geo.R)]

    @staticmethod
    def _store_lanes(eps, lanes, start: float, lock: simpy.Resource):
        """All ``R`` lanes at once: they are parallel ports, and one after another would cost ``R``
        frame transfers instead of one."""
        with lock.request() as req:
            yield req
            env = eps[0].env

            def one(ep, w):
                yield from ep.write_pipelined(w, start)

            yield env.all_of([env.process(one(ep, w)) for ep, w in zip(eps, lanes)])


@dataclass
class SsrReorder(SsrTask):
    """The reorder's frame buffer: the writer fills a block at the natural word addresses, the
    reader streams it out in order (``hls::stream_of_blocks``, depth 2)."""

    def run_iter(self):
        n = self.geo.n_words
        if self.task.kind == "reorder_write":
            block = yield from self.m_blk.acquire_write()        # the C++ locks before it reads
            words, _ = yield from self._get_words(self.s_in, n)
            buf = np.empty_like(words)
            buf[m.reorder_word_perm(self.geo)] = words
            block.val = buf
            yield from self.m_blk.commit_write(block)
        else:
            block = yield from self.s_blk.acquire_read()
            start = self.now + (self.lat * self.clk.period if self.timed else 0)
            yield from self.m_out.write_pipelined(np.asarray(block.val), start)
            yield from self.s_blk.release_read()


_KIND_CLASS = {"commutator": SsrStream, "commutator_buf": SsrStream, "stage": SsrStream, "lanes_in": SsrLanes,
               "lanes_out": SsrLanes, "reorder_write": SsrReorder, "reorder_read": SsrReorder,
               "reorder_pingpong": SsrStream, "pass": SsrStream, "dir_in": SsrStream}

DIRECTIONS = ("fixed", "runtime")
PYSIMS = ("tasks", "flat", "words")
#: ``SsrFft.pysim``'s default, resolved when the FFT is built: ``"words"`` where the word chain models the
#: build and the platform holds its measured depths, ``"tasks"`` otherwise
#: (``plans/ssr_fft_platform_ledger.md`` Stage 7).
AUTO = "auto"


@dataclass
class SsrFft(HlsCopy, FreeRunMod):
    """A full-rate SSR FFT: ``R`` samples a cycle in and out, a new frame every ``L/R`` cycles.

    Bit-exact with ``VitisFft`` (and so with AMD's library) for the same parameters; ``inverse=True``
    is the library's inverse arithmetic with an exact ``1/L`` (see ``model.py``).  Its ports are
    one ``RadixWord`` stream each way -- ``s_in`` and ``m_out``, ``R`` complex samples a beat, the
    unit every internal edge carries -- or, with ``lanes=True``, ``VitisFft``'s ``R``-lane port group
    (``s_in_0 .. s_in_{R-1}``, ``m_out_0 ..``, one sample a word, as lists ``s_in`` / ``m_out``).

    Two FFTs of one configuration in one design need nothing more: the build gives the second its own
    copy of the generated functions (:mod:`waveflow.build.hls_copies`), so each keeps its own state.
    """

    cpp_kernel_name: ClassVar[str | None] = "ssr_fft"
    #: It reads its input whenever its output has room (a streaming pipeline, II = 1), so a link into
    #: it cannot close a deadlock on a cycle by itself (``waveflow.hw.loop_check``).
    drains_inputs: ClassVar[bool] = True
    cpp_namespace: ClassVar[str | None] = "ssr_fft_impl"
    #: Each boundary port of its csynth top is its own edge's width (``rtl.generate`` passes them): the
    #: output grows with ``log2 L``, and a lanes build's ports are one sample, narrower than the bus.
    endpoint_port_widths: ClassVar[bool] = True

    L: HwParam[int] = 64
    in_w: HwParam[int] = 16
    in_i: HwParam[int] = 2
    tw_w: HwParam[int] = 18
    tw_i: HwParam[int] = 2
    #: The reorder's frame buffer: ``"sob"`` -- a ``stream_of_blocks`` between a writer and a reader
    #: task -- or ``"pingpong"``, both halves inside one task.
    reorder: str = "sob"
    #: ``False`` (default): one ``RadixWord`` port each way.  ``True``: ``VitisFft``'s ``R``-lane port
    #: group, joined and split by two adaptor tasks -- a drop-in for ``VitisFft``.
    lanes: bool = False
    #: The inverse transform: conjugated twiddle ROMs, and ``1/L`` as a move of the output's binary
    #: point (the output words carry the same bits, read as ``geo.out_fmt``).
    inverse: bool = False
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    timed: bool = True
    #: The pysim's granularity.  ``"auto"`` (default): ``"words"`` where the build is modelled by the word
    #: chain (the buffered commutators, either reorder, either boundary), ``timed``, and measured on the platform
    #: (``platform_dir``, else the packaged one); ``"tasks"`` otherwise.  Resolved when the FFT is built:
    #: ``pysim`` then names the one that runs.  An explicit value keeps its meaning.
    #: ``"tasks"``: one process per ``hls::task``, every
    #: internal edge a timed stream -- the hardware's structure, each child's timing visible.
    #: ``"flat"``: one process for the whole FFT -- read a frame at the boundary, run every block's
    #: model function in order, write it at the boundary -- the children built but passive.  Its
    #: frame timing is the per-task chain's exactly when the chain never stalls: the ping-pong
    #: reorder (a new frame every ``L/R`` cycles) with an output that is not back-pressured, since
    #: the chain buffers more frames than one process does.  Not offered for ``"sob"``, whose reader
    #: is slower than its input (``L/R + 5``), so its frames queue and that queue is the timing.
    #: ``"words"``: one process steps the task chain a word a cycle (:mod:`.chain`, measured at RTL beat for
    #: beat) while the FFT holds data -- exact under input gaps and under back-pressure, which ``"tasks"`` is
    #: not (each of its children may hold ``MAX_INFLIGHT`` frames; the RTL holds a few words).  Coupled at
    #: the boundary a frame at a time: an input frame is released when the chain has taken its last word,
    #: an output frame written as one burst once its consumer has room for it.  Only for a build whose chain
    #: was measured: its depths come from the configuration's timing record (``calib.chain_depths``) on
    #: ``platform_dir``, or on the packaged platform when that is ``None``.
    pysim: str = AUTO
    #: ``"fixed"`` (default): the direction is ``inverse``, fixed at build time.  ``"runtime"``: chosen
    #: per frame on a third boundary port ``s_dir``, one word a frame before or with its first sample
    #: word (bit 0 set = inverse).  Each frame is the fixed build's of that direction bit for bit --
    #: the forward ROMs, with butterfly outputs 1 and 3 swapped and the twiddles conjugated for an
    #: inverse frame (``model.py``).  The output edge carries the forward format; an inverse frame's
    #: bits read as :attr:`inv_out_fmt` (the inverse build's ``out_fmt``: the ``1/L``).  RadixWord
    #: boundary only (``lanes=False``).
    direction: str = "fixed"
    #: Every commutator's form.  ``"buffer"`` (default): a ping-pong buffer of one group, read when complete
    #: -- the interval is ``L/R + g`` at every gap ``g``, and the latency one value whatever the gaps; it
    #: costs about ``D`` more latency per commutator (221 cycles at ``L = 1024``).  ``"delay"``: delay lines,
    #: latency ``(R-1)*D`` each; a frame that follows an idle cycle waits for a group boundary, so after any
    #: gap the interval is ``max(2L/R, L/R + g)`` at ``L >= 64`` (:class:`GapRhythm`).  Measured at RTL in
    #: ``plans/ssr_fft_gap_throughput.md`` (``examples/ssr_fft/gaps.json``).
    commutator: str = hls.DEFAULT_COMMUTATOR

    #: The harness's and the system top's fresh copy keep these (``hw_module.build_params``).
    build_fields: ClassVar[tuple[str, ...]] = ("reorder", "lanes", "inverse", "direction", "commutator")
    #: A calibration platform holding this configuration's measured task latencies
    #: (:mod:`~waveflow.dsp.ssr_fft.calib`): each task's pysim latency is then the one traced at RTL,
    #: not :func:`latency_cycles`' analytic one, and a configuration it has not measured is refused.
    #: ``None``: the analytic latencies.  Changes no hardware (not a build field).
    platform_dir: "str | Path | None" = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.pysim not in (AUTO, *PYSIMS):
            raise ValueError(f"SsrFft.pysim must be one of {(AUTO, *PYSIMS)}, got {self.pysim!r}")
        if self.direction not in DIRECTIONS:
            raise ValueError(f"SsrFft.direction must be one of {DIRECTIONS}, got {self.direction!r}")
        if self.commutator not in hls.COMMUTATORS:
            raise ValueError(f"SsrFft.commutator must be one of {hls.COMMUTATORS}, got {self.commutator!r}")
        runtime = self.direction == "runtime"
        if runtime and (self.inverse or self.lanes):
            raise ValueError("SsrFft(direction='runtime') takes the direction per frame on s_dir: "
                             "leave inverse=False, and lanes=False (the RadixWord boundary only).")
        if self.pysim == "flat" and self.reorder != "pingpong":
            raise ValueError(
                f"SsrFft(pysim='flat') models the ping-pong reorder only, not {self.reorder!r}: the "
                f"stream-of-blocks reader takes L/R + 5 cycles a frame against L/R in, so frames "
                f"queue inside the chain and the flat model would not reproduce that queue.  Use "
                f"pysim='tasks'.")
        self.geo = m.Geometry(int(self.L), int(self.in_w), int(self.in_i), int(self.tw_w),
                              int(self.tw_i), inverse=bool(self.inverse), runtime=runtime)
        self.R = self.geo.R
        self.out_fmt = self.geo.out_fmt
        self.inv_out_fmt = self.geo.inv_out_fmt
        # (No attribute is added for a build that does not run the chain: every attribute is structure to the
        # module key, so a "tasks" build keys as it always has.)
        if self.pysim == AUTO:
            self.pysim = self._default_pysim()
        self.tasks: list[SsrTask] = []
        tis = hls.task_instances(self.geo, reorder=self.reorder, lanes=self.lanes,
                                 commutator=self.commutator)
        for k, t in enumerate(tis):
            ports = tuple(n for n, _ in t.params
                          if (k == 0 and (n.startswith("s_in") or n == "s_dir")) or
                          (k == len(tis) - 1 and n.startswith("m_out")))
            c = _KIND_CLASS[t.kind](name=f"{self.name}_{t.inst}", sim=self.sim, geo=self.geo, task=t,
                                    clk=self.clk, timed=self.timed, boundary_ports=ports,
                                    passive=self.pysim != "tasks")
            self.tasks.append(c)
            self.add_comp(c)
        self._wire()
        if self.lanes:
            self.s_in = [getattr(self.tasks[0], f"s_in_{j}") for j in range(self.R)]
            self.m_out = [getattr(self.tasks[-1], f"m_out_{j}") for j in range(self.R)]
            for j in range(self.R):
                setattr(self, f"s_in_{j}", self.s_in[j])
                setattr(self, f"m_out_{j}", self.m_out[j])
            self.boundary = ([f"s_in_{j}" for j in range(self.R)]
                             + [f"m_out_{j}" for j in range(self.R)])
        else:
            self.s_in = self.tasks[0].s_in
            self.m_out = self.tasks[-1].m_out
            self.boundary = ["s_in", "m_out"]
            if runtime:
                self.s_dir = self.tasks[0].s_dir
                self.boundary = ["s_in", "s_dir", "m_out"]
        self.extra_includes = ("hls_streamofblocks.h",)
        if self.platform_dir is not None:
            # The measured latencies (calib.py): refused when the platform has not measured this build.
            from .calib import task_latency

            for t in self.tasks:
                t.lat = task_latency(self, self.platform_dir).get(t.task.inst, t.lat)
        if self.pysim == "flat":
            # First word in -> start of the output write, as the per-task chain composes it: each
            # hop's writer starts `lat` after its frame's first word, and the next task sees that
            # frame's first word one cycle after the start (the burst completes `n` cycles after
            # it, and the reader back-dates its first word `n - 1` cycles).  So every task but the
            # last adds `lat + 1`, the last adds `lat`.
            self._flat_lat = (sum(t.lat + 1 for t in self.tasks[:-1]) + self.tasks[-1].lat) \
                * self.clk.period
            # As many frames in flight as the chain could hold, so intake never throttles first.
            cap = MAX_INFLIGHT * len(self.tasks)
            self._flat_slots = simpy.Container(self.sim.env, init=cap, capacity=cap)
            self._flat_wlock = simpy.Resource(self.sim.env, capacity=1)
            # The interval after a gap, applied at the boundary: the chain's tp{S-2} sees each frame a
            # fixed number of cycles later, so the same rule on the boundary times is the chain's.
            self._flat_rhythm = (gap_rhythm(self.geo, self.clk.period)
                                 if self.timed and self.commutator == "delay" else None)
        if self.pysim == "words":
            if getattr(self, "_chain", None) is None:
                self._chain = self._words_chain()
            if not self.timed:
                raise ValueError("SsrFft(pysim='words') is a timing model: it needs timed=True.")

    def _words_chain(self) -> Chain:
        """The word chain of this build, each task's depth from the configuration's record (its traced hops)
        on ``platform_dir``, else the packaged platform -- the chain has no analytic fallback.  An unmeasured
        build, or one the chain does not model, is refused (``ValueError``)."""
        from .calib import chain_depths, default_platform

        try:
            depths = chain_depths(self, self.platform_dir or default_platform())
        except LookupError as e:
            raise ValueError(f"SsrFft(pysim='words') needs this build's measured chain: {e}") from None
        return chain_for(self.geo, depths, reorder=self.reorder, commutator=self.commutator, lanes=self.lanes)

    def _default_pysim(self) -> str:
        """``pysim="auto"``: ``"words"`` where the word chain models this build and the platform holds its
        measured depths (the chain is then built here), ``"tasks"`` otherwise -- an untimed FFT, a structure the
        chain does not model (none of the block's today), or a configuration not measured."""
        if not self.timed or not modelled(reorder=self.reorder, commutator=self.commutator, lanes=self.lanes):
            return "tasks"
        try:
            self._chain = self._words_chain()
        except ValueError:
            return "tasks"
        return "words"

    def kernel_block(self) -> KernelTask:
        """The FFT as ONE function in a top that holds it (``composite_gen.hls_block``):
        ``ssr_fft_<config>[_c<k>]_block(s_in, [s_dir,] m_out)``, its channels and tasks inside, written by
        :func:`~waveflow.dsp.ssr_fft.hls.write_sources_for`.  As the top itself the FFT is still its tasks."""
        k = int(self.hls_instance)
        return KernelTask(f"{hls.config_namespace(self.geo, k)}_block", hls.block_header(self.geo, k),
                          tuple(name for name, _ in self.boundary))

    def set_hls_copy(self, k: int) -> None:
        """Become copy *k*: every task's function is then ``ssr_fft_<config>_c<k>_<task>``, with its
        own statics (``hls.config_key``).  The build's numbering calls this; a design does not."""
        super().set_hls_copy(k)
        for t in self.tasks:
            t.hls_instance = int(k)

    # -- the flat pysim (pysim="flat") ----------------------------------------------------------
    def run_proc(self):
        if self.pysim == "words":
            return self._words_forever()
        if self.pysim != "flat":
            return super().run_proc()
        return self._flat_forever()

    # -- the word-level pysim (pysim="words") ---------------------------------------------------
    def _words_forever(self):
        """The chain (:mod:`.chain`) a cycle at a time while it holds a word or one is offered; asleep
        otherwise.  Input frames come from :meth:`_words_reader`, directions from :meth:`_words_dirs`;
        each output frame is computed from its input frame and written as one burst at its first word."""
        env, per, n = self.env, self.clk.period, self.geo.n_words
        last = self.tasks[-1]
        ch = self._chain
        self._win: list = []                 # begun input frames: [xfer, words taken]
        self._wake = env.event()
        self._dirs: list[bool] = []          # each frame's direction bit, as they arrive
        self._frames_in: list = []           # each input frame's samples (re, im), for its output
        self._wlock = simpy.Resource(env, capacity=1)
        env.process(self._words_reader())
        if self.geo.runtime:
            env.process(self._words_dirs())
        # The consumer of each output port: one, or one a lane (the lanes leave together).
        outs = last._lane_ports() if self.lanes else [last.m_out]
        slaves = [ep.interface.endpoints["slave"] for ep in outs]
        while True:
            cur = self._win[0] if self._win else None
            due = None if cur is None else cur[0].first + cur[1] * per     # the next input word's arrival
            offered = due is not None and env.now >= due - 1e-6 * per
            j = ch.n_out                         # the next output word
            ready = j % n != 0 or all(self._room(s, n) for s in slaves)
            took, gave = ch.step(offered, ready, len(self._dirs))
            if took:
                cur[1] += 1
                if cur[1] == n:                  # the frame's last word is in: release it upstream
                    self._win.pop(0)
                    cur[2].succeed()
            if gave and j % n == 0:              # a frame's first word leaves: write the whole frame
                f = j // n
                geo = self.geo.direction(self._dirs[f]) if self.geo.runtime else self.geo
                re, im = self._frames_in[f]
                self._frames_in[f] = None
                re, im, edge = self._transform(geo, re, im)
                if self.lanes:
                    env.process(SsrLanes._store_lanes(outs, last._lane_words(re, im), env.now - per,
                                                      self._wlock))
                else:
                    env.process(self._words_store(last.m_out, last._pack(re, im, edge), env.now - per))
            if ch.moved:
                yield env.timeout(per)
            else:
                # Nothing moved: empty, or frozen behind its output, or waiting for a word or a direction.
                # Sleep until one of those changes -- never poll a consumer that may never read again.
                self._wake = env.event()
                waits = [self._wake]
                if due is not None and not offered:
                    waits.append(env.timeout(due - env.now))
                if ch.busy() and not ready:
                    waits.append(env.all_of([env.process(self._wait_room(s, n)) for s in slaves]))
                yield env.any_of(waits)
                yield from self._to_cycle()
            yield from self._last_at_instant()

    def _to_cycle(self):
        """On to the next cycle boundary (now, if on one)."""
        per = self.clk.period
        k = math.ceil(self.env.now / per - 1e-6)
        if k * per > self.env.now:
            yield self.env.timeout(k * per - self.env.now)

    def _last_at_instant(self, rounds: int = 8):
        """Step after the other events of this instant -- a frame begun, a direction arrived, room made --
        so what the chain sees this cycle does not depend on the order SimPy happened to queue them in.  An
        event within a millionth of a cycle is of this instant: a wait computed as a difference of times
        (``begin_read``'s) lands a hair past the cycle.  A few rounds at most: two FFTs doing this at one
        instant would otherwise wait for each other forever."""
        tol = 1e-6 * self.clk.period
        for _ in range(rounds):
            nxt = self.env.peek()
            if nxt > self.env.now + tol:
                return
            yield self.env.timeout(max(0.0, nxt - self.env.now))

    @staticmethod
    def _room(slave, n: int) -> bool:
        """Would the consumer's queue admit a frame now?  As a write's admission asks
        (``interface._admit_blocking``): room for ``min(n, capacity)`` words."""
        cap = slave.nrx.capacity
        return slave.nrx.level + min(n, cap) <= cap

    @staticmethod
    def _wait_room(slave, n: int):
        """Until the consumer's queue would admit a frame: reserve the room and give it straight back."""
        k = min(n, slave.nrx.capacity)
        yield slave.nrx.put(k)
        yield slave.nrx.get(k)

    def _words_reader(self):
        """Begin each input frame as it comes -- on a lanes build, its burst on every lane -- and release it
        when the chain has taken its last word.  The frame's words are due from its latest lane's first."""
        from waveflow.vitis_l1.hw import _unpack_complex

        first = self.tasks[0]
        eps = [getattr(first, f"s_in_{j}") for j in range(self.geo.R)] if self.lanes else [first.s_in]
        while True:
            xs = []
            for ep in eps:
                xs.append((yield from ep.begin_read(pending_ok=True)))
            if self.lanes:
                n = self.geo.n_words
                re = np.zeros((n, self.geo.R), dtype=np.int64)
                im = np.zeros((n, self.geo.R), dtype=np.int64)
                for j, x in enumerate(xs):
                    re[:, j], im[:, j] = _unpack_complex(np.asarray(x.data), self.geo.in_w)
            else:
                re, im = first._unpack(np.asarray(xs[0].data), first._edge_of(dict(first.task.params)["s_in"]))
            done = self.env.event()
            self._frames_in.append((re, im))
            self._win.append([max(xs, key=lambda x: x.first), 0, done])
            if not self._wake.triggered:
                self._wake.succeed()
            yield done
            for ep, x in zip(eps, xs):
                yield from ep.end_read(x)

    def _words_dirs(self):
        """Each frame's direction word, as it arrives (a runtime build)."""
        ep = self.tasks[0].s_dir
        while True:
            d = np.asarray((yield from ep.get(nwords_max=1)))
            self._dirs.append(bool(int(d.reshape(-1)[0]) & 1))
            if not self._wake.triggered:
                self._wake.succeed()

    def _words_store(self, ep, words, start: float):
        with self._wlock.request() as req:
            yield req
            yield from ep.write_pipelined(words, start)

    def _flat_forever(self):
        while True:
            yield from self._flat_frame()

    def _transform(self, geo: m.Geometry, re: np.ndarray, im: np.ndarray):
        """Every block's model function in task order: a frame's output ``(re, im)`` and the edge its words
        are packed at -- what the children compute, without the edges between them."""
        edge = None                              # the edge the last word-moving block packs at
        for t in self.tasks:
            kind = t.task.kind
            if kind == "stage":
                re, im = m.stage(geo, t.task.s, re, im)
            elif kind in ("commutator", "commutator_buf"):
                re, im = m.commute(re, t.task.d), m.commute(im, t.task.d)
            elif kind == "reorder_pingpong":     # whole words move: its input edge's packing stays
                perm = m.reorder_word_perm(self.geo)
                r2, i2 = np.empty_like(re), np.empty_like(im)
                r2[perm], i2[perm] = re, im
                re, im = r2, i2
                edge = t._edge_of(dict(t.task.params)["s_in"])
                continue
            if "m_out" in dict(t.task.params):
                edge = t._edge_of(dict(t.task.params)["m_out"])
        return re, im, edge

    def _flat_frame(self):
        """One frame: the boundary read, every block's model function in task order, the boundary
        write -- what the children do, without the internal edges between them."""
        first, last = self.tasks[0], self.tasks[-1]
        yield self._flat_slots.get(1)
        geo = (yield from first._read_dir()) if self.geo.runtime else self.geo
        if self.lanes:
            re, im, t0 = yield from first._read_lanes()
        else:
            words, t0 = yield from first._get_words(first.s_in, self.geo.n_words)
            re, im = first._unpack(words, first._edge_of(dict(first.task.params)["s_in"]))
        re, im, edge = self._transform(geo, re, im)
        if self._flat_rhythm is not None:
            t0 = self._flat_rhythm.start(t0, t0)
        start = t0 + self._flat_lat if self.timed else self.now
        if self.lanes:
            self.call_after(0, SsrLanes._store_lanes, last._lane_ports(), last._lane_words(re, im),
                            start, self._flat_wlock, slot=self._flat_slots)
        else:
            self.call_after(0, SsrTask._store, last.m_out, last._pack(re, im, edge), start,
                            self._flat_wlock, slot=self._flat_slots)

    def _wire(self) -> None:
        """One interface per edge: each child's master to the next child's slave."""
        for a, b in zip(self.tasks, self.tasks[1:]):
            if a.task.kind == "reorder_write":
                i = StreamOfBlocksIF(name=f"{self.name}_blk_if", sim=self.sim, clk=self.clk,
                                     element_type=block_type(self.geo))
                i.bind("master", a.m_blk)
                i.bind("slave", b.s_blk)
            else:
                out_ty = dict(a.task.params)["m_out"]
                e = a._edge_of(out_ty)
                i = StreamIF(name=f"{self.name}_{a.task.inst}_if", sim=self.sim, clk=self.clk,
                             bitwidth=e.bitwidth)
                i.bind("master", a.m_out)
                i.bind("slave", b.s_in)
            self.add_if(i)
        if self.geo.runtime:
            self._wire_dirs()

    def _wire_dirs(self) -> None:
        """A runtime build's direction FIFOs: the input register to each stage.  Each must hold a
        word for every frame between the two -- the register writes a frame's copy as its first
        word passes, the stage reads it as that word arrives -- so its depth is the frames the
        chain up to the stage spans (its tasks' latencies plus a hop each, in frames), plus two."""
        first = self.tasks[0]
        stages = {t.task.s: t for t in self.tasks if t.task.kind == "stage"}
        for s, st in stages.items():
            before = self.tasks[:self.tasks.index(st)]
            span = sum(t.lat + 3 for t in before)
            depth = -(-span // self.geo.n_words) + 2
            i = StreamIF(name=f"{self.name}_dir{s}_if", sim=self.sim, clk=self.clk,
                         bitwidth=hls.DIR_W, depth=depth)
            i.bind("master", getattr(first, f"m_dir_{s}"))
            i.bind("slave", st.s_dir)
            self.add_if(i)
