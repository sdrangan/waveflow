"""fft_corr.py -- circular cross-correlation by FFT: a pipeline of three library FFTs and three small stages.

For frames ``x``, ``y`` of ``L`` complex samples, ``z = IFFT(FFT(x) * conj(FFT(y)))``.  A command asks for
``n`` frame pairs; the kernel answers with ``n`` frames of ``z``.  It is the curated example of using
``SsrFft`` as a block inside your own design (``plans/ssr_fft_as_block.md``)::

                +--> x --> fft_x --xhat--+
    s_in --> rx +                        +--> mult --zhat--> ifft --zo--> tx --> m_out     Resp | z
                +--> y --> fft_y --yhat--+                                  +--> m_status  Status
                +------------------------ tag (one a frame) ----------------^

* **the link sets the architecture**: a correlation is three transforms of ``L`` samples, and one FFT takes
  ``R = 4`` samples a cycle.  The input word carries ``R`` samples of ``x`` *and* the ``R`` samples of ``y``
  at the same index (256 bits), so both forward FFTs run every cycle and so does the inverse: a frame pair
  every ``L/R`` cycles.  (On a 128-bit link -- ``x`` then ``y`` -- one forward FFT would be enough.)
* **two identical FFTs, nothing written for it**: ``fft_x`` and ``fft_y`` are one configuration; the build
  gives the second its own copy of the generated functions, so each keeps its own state
  (``waveflow.build.hls_copies``).
* **command-response, in-band**: ``s_in`` is ``CorrCmd(tx_id, n)``, then one burst of ``n * L/R`` words;
  ``m_out`` mirrors it with ``Resp(tx_id, n)`` and one burst of ``n * L/R`` words of ``z``; ``m_status`` has
  one ``Status`` a command.
* **the command beside the datapath**: the FFTs frame by count and carry nothing through, so ``rx`` sends
  one ``Tag`` a frame to ``tx``, after the frame (so it can say the frame ended early).
* **errors are fatal**: ``n = 0`` (``BAD_N``) is answered with ``Resp(tx_id, 0)`` and the status; a data
  burst that ends early (``TLAST_EARLY``) has its frame padded with zeros and answered, the output burst
  closed there, and the status.  Both then stop.

The arithmetic is bit-exact end to end: :func:`frame_golden` is the FFT's own model forward twice,
:func:`conj_mult` (full precision, then one quantization), and the model inverse.  :func:`float_check`
shows it is the correlation it claims to be.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import ClassVar

import numpy as np
import simpy

from waveflow.dsp.ssr_fft import model as fft_model
from waveflow.dsp.ssr_fft.hls import DEFAULT_COMMUTATOR
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.dsp.ssr_fft.types import EdgeType
from waveflow.hw.arrayutils import read_array, write_array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, EnumField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import (FramedStreamIFMaster, FramedStreamIFSlave, StreamIF, StreamIFMaster,
                                   StreamIFSlave)
from waveflow.hw.mem_stream import KernelTask
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp
from waveflow.utils.burst_io import StreamBurst

HERE = Path(__file__).resolve().parent
INCLUDE_DIR = "include"

# ---------------------------------------------------------------------------
# 0. The numbers
# ---------------------------------------------------------------------------

#: The FFT: length, samples a word, words a frame.
L, R = 1024, 4
NW = L // R
#: The forward and the inverse FFT, as every stage sees them.
GEO = fft_model.Geometry(L)
GEO_INV = fft_model.Geometry(L, inverse=True)
#: The words: the input (R samples of x, then the R of y), each FFT's input, the spectra, z.
E_XY = EdgeType("xy", GEO.in_fmt, 2 * R)            # 256 bits
E_IN = EdgeType("in", GEO.in_fmt, R)                # 128 bits: into fft_x, fft_y and the inverse
E_SPEC = EdgeType("spec", GEO.out_fmt, R)           # 216 bits: ap_fixed<27,13>, out of a forward FFT
E_Z = EdgeType("z", GEO_INV.out_fmt, R)             # 216 bits: ap_fixed<27,3>, out of the inverse
#: The stream widths.
W_IN = E_XY.bitwidth
W_OUT = E_Z.bitwidth
W_TAG = 64
W_ST = 32

#: The multiply's scale: ``xhat * conj(yhat)`` is divided by ``2^SH`` to fit the inverse's input format,
#: ``ap_fixed<16,2>`` (range +-2).  Chosen for inputs up to 0.25 a component (:func:`signal`): the largest
#: product is then a few hundred, so ``2^9`` leaves it under 1 with the product's step at ``2^-5``.  A
#: louder input saturates (the ``loud`` command shows it).  ``z`` is the correlation divided by ``2^SH``.
SH = 9
#: The product's format: ``cmult(xhat, conj(yhat))`` at full precision (``complexutils``'s growth).
F_PROD = cx.cmult_format(GEO.out_fmt, cx.conj_format(GEO.out_fmt))
#: Where the scaled product lands: the inverse's input format, truncated and saturated rather than wrapped.
F_MULT_OUT = fp.Format(GEO_INV.in_fmt.W, GEO_INV.in_fmt.int_bits, signed=True,
                       q_mode=fp.QMode.AP_TRN, o_mode=fp.OMode.AP_SAT)

# ---------------------------------------------------------------------------
# 1. Schemas
# ---------------------------------------------------------------------------

U16 = IntField.specialize(bitwidth=16, signed=False, include_dir=INCLUDE_DIR)


class StatusCode(IntEnum):
    OK = 0
    BAD_N = 1             # n = 0: a command with no frames (no data burst can carry nothing): fatal
    TLAST_EARLY = 2       # the data burst ended before n * L/R words: fatal


StatusCodeField = EnumField.specialize(enum_type=StatusCode)


class CorrCmd(DataList):
    """A command on ``s_in``; one burst of ``n * L/R`` words follows, each ``R`` samples of ``x`` then the
    ``R`` samples of ``y`` at the same index."""
    elements = {
        "tx_id": {"schema": U16, "description": "the sender's id, echoed in Resp and Status"},
        "n":     {"schema": U16, "description": "frame pairs, 1 to 65535"},
    }


class Tag(DataList):
    """``rx`` -> ``tx``, beside the FFTs: one a frame, written after the frame's last word."""
    elements = {
        "tx_id": {"schema": U16, "description": "the command"},
        "n":     {"schema": U16, "description": "frames in the command"},
        "frame": {"schema": U16, "description": "this frame, 0 to n-1"},
        "err":   {"schema": StatusCodeField, "description": "OK, or why this is the command's last frame"},
    }


class Resp(DataList):
    """Heads the answer on ``m_out``: one burst of ``n * L/R`` words of ``z`` follows (fewer if the input
    ended early; none for ``n = 0``)."""
    elements = {
        "tx_id": {"schema": U16, "description": "echo of the command's tx_id"},
        "n":     {"schema": U16, "description": "frames announced: the command's n (0 for BAD_N)"},
    }


class Status(DataList):
    """One a command on ``m_status``, after its results."""
    elements = {
        "tx_id":  {"schema": U16, "description": "the command it reports on"},
        "status": {"schema": StatusCodeField, "description": "OK, BAD_N or TLAST_EARLY (both fatal)"},
    }


#: In dependency order, each with the word widths it travels at.
SCHEMAS = [(StatusCodeField, [W_ST, W_TAG]), (CorrCmd, [W_IN]), (Tag, [W_TAG]), (Resp, [W_OUT]),
           (Status, [W_ST])]

# ---------------------------------------------------------------------------
# 2. Packing (the schema's, never by hand), the golden and the scenarios
# ---------------------------------------------------------------------------


def _chunks(bw: int) -> int:
    return -(-bw // 64)


def pack(re: np.ndarray, im: np.ndarray, e: EdgeType) -> np.ndarray:
    """``(n, e.R)`` stored samples -> ``n`` words of edge *e* (``k`` 64-bit chunks each)."""
    words = write_array(cx.make_complex(np.asarray(re).reshape(-1), np.asarray(im).reshape(-1), e.fmt),
                        elem_type=e.elem, word_bw=e.bitwidth)
    return np.asarray(words, dtype=np.uint64).reshape(-1, _chunks(e.bitwidth))


def unpack(words: np.ndarray, e: EdgeType) -> tuple[np.ndarray, np.ndarray]:
    """``n`` words of edge *e* -> ``(n, e.R)`` stored samples, re and im."""
    words = np.asarray(words, dtype=np.uint64).reshape(-1, _chunks(e.bitwidth))
    v = read_array(words, elem_type=e.elem, word_bw=e.bitwidth, shape=words.shape[0] * e.R).val
    return (np.asarray(v["re"], dtype=np.int64).reshape(-1, e.R),
            np.asarray(v["im"], dtype=np.int64).reshape(-1, e.R))


def hdr(m, bw: int) -> np.ndarray:
    """A message as one *bw*-bit word."""
    return np.asarray(m.serialize(word_bw=bw), dtype=np.uint64).reshape(-1, _chunks(bw))


def conj_mult(xr, xi, yr, yi) -> tuple[np.ndarray, np.ndarray]:
    """``xhat * conj(yhat) / 2^SH`` as ``mult`` computes it, from the complex toolkit: ``conj`` and
    ``cmult`` at full precision (nothing rounded), ``cshift`` by ``-SH`` (a move of the binary point,
    free), then the one quantization -- truncated, saturated -- into the inverse's input format.  Stored
    integers in, stored integers out; the HLS body calls the same functions of ``complex_utils.hpp``."""
    f = GEO.out_fmt
    yc, fc = cx.conj(cx.make_complex(yr, yi, f), f)
    p, fpr = cx.cmult(cx.make_complex(xr, xi, f), f, yc, fc)
    assert fpr == F_PROD, fpr
    s, fs = cx.cshift(p, fpr, -SH)
    return fp.quantize(cx.re_of(s), fs, F_MULT_OUT), fp.quantize(cx.im_of(s), fs, F_MULT_OUT)


def frame_golden(xr, xi, yr, yi) -> tuple[np.ndarray, np.ndarray]:
    """One frame pair, ``(NW, R)`` stored samples each -> ``(NW, R)`` stored ``z`` (``E_Z``'s format), as the
    hardware computes it: the FFT's model forward on both, the multiply, the model inverse."""
    ar, ai = fft_model.pipeline(GEO, xr, xi)
    br, bi = fft_model.pipeline(GEO, yr, yi)
    pr, pi = conj_mult(ar, ai, br, bi)
    return fft_model.pipeline(GEO_INV, pr, pi)


def z_value(zr, zi) -> np.ndarray:
    """``z``'s stored integers as the correlation's values: ``E_Z``'s format, times ``2^SH``."""
    scale = float(2 ** SH) / float(1 << E_Z.fmt.frac_bits)
    return (np.asarray(zr).reshape(-1) + 1j * np.asarray(zi).reshape(-1)) * scale


def float_check(x: np.ndarray, y: np.ndarray) -> float:
    """The worst error of one frame's ``z``, relative to its peak, against ``ifft(fft(x) conj(fft(y)))`` in
    floating point: how close the bit-exact chain is to the correlation it implements."""
    s = float(1 << GEO.in_fmt.frac_bits)
    z = z_value(*frame_golden(*_split(x), *_split(y)))
    ref = np.fft.ifft(np.fft.fft(x / s) * np.conj(np.fft.fft(y / s)))
    return float(np.max(np.abs(z - ref)) / np.max(np.abs(ref)))


def _split(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.real(v).astype(np.int64).reshape(NW, R), np.imag(v).astype(np.int64).reshape(NW, R)


@dataclass
class Cmd:
    """One command of a scenario: its id, its frame pairs (stored complex samples, ``L`` each), and how
    many data words it actually sends (fewer than ``n * NW``: the burst ends early)."""
    tx_id: int
    x: list = field(default_factory=list)
    y: list = field(default_factory=list)
    n_sent: int | None = None

    @property
    def n(self) -> int:
        return len(self.x)


def signal(rng, amp: float = 0.25) -> np.ndarray:
    """``L`` stored complex samples, each component uniform in ``+-amp``."""
    lim = int(amp * (1 << GEO.in_fmt.frac_bits))
    return rng.integers(-lim, lim + 1, L) + 1j * rng.integers(-lim, lim + 1, L)


#: The ``long`` scenario's frames in one command: more than the chain holds, so the tag link reaches its
#: steady state.
LONG_N = 12

#: The ``stream`` scenario's commands, one frame pair each, back to back: what a command costs when the
#: chain is never idle (``plans/ssr_fft_gap_throughput.md`` Stage 3).
STREAM_N = 8

#: The lag the ``lag`` frames put between ``x`` and ``y``: the correlation's peak must land on it.
LAG = 37


def scenario(kind: str = "test") -> list[Cmd]:
    """The commands of a scenario.  ``test``: a lagged copy (one pair), independent noise (two pairs), a
    loud pair that saturates the multiply, and a three-pair command.  ``long``: twelve pairs in one command,
then one.  ``stream``: eight one-pair commands back to back.  ``bad_n`` and ``early``: two good
    commands with the error between them -- the one after it must never be answered."""
    rng = np.random.default_rng({"test": 1, "bad_n": 2, "early": 3, "long": 4, "stream": 5}[kind])

    def lagged():
        x = signal(rng)
        return x, np.roll(x, LAG)

    def noise():
        return signal(rng), signal(rng)

    def cmd(tx, pairs, n_sent=None):
        return Cmd(tx, [p[0] for p in pairs], [p[1] for p in pairs], n_sent)

    if kind == "test":
        return [cmd(1, [lagged()]), cmd(2, [noise(), noise()]),
                cmd(3, [(signal(rng, 1.9), signal(rng, 1.9))]), cmd(4, [noise(), lagged(), noise()])]
    if kind == "bad_n":
        return [cmd(1, [lagged()]), cmd(2, []), cmd(3, [noise()])]
    if kind == "long":
        return [cmd(1, [noise() for _ in range(LONG_N)]), cmd(2, [lagged()])]
    if kind == "stream":
        return [cmd(k + 1, [lagged() if k % 2 else noise()]) for k in range(STREAM_N)]
    if kind == "early":
        return [cmd(1, [noise()]), cmd(2, [noise(), lagged()], n_sent=NW + NW // 2), cmd(3, [noise()])]
    raise ValueError(f"no scenario {kind!r}")


def _data_words(c: Cmd) -> np.ndarray:
    """The command's data burst: ``n * NW`` words of ``E_XY``, cut to ``n_sent`` if it ends early."""
    re = np.concatenate([np.concatenate([np.real(x).reshape(NW, R), np.real(y).reshape(NW, R)], axis=1)
                         for x, y in zip(c.x, c.y)]).astype(np.int64)
    im = np.concatenate([np.concatenate([np.imag(x).reshape(NW, R), np.imag(y).reshape(NW, R)], axis=1)
                         for x, y in zip(c.x, c.y)]).astype(np.int64)
    words = pack(re, im, E_XY)
    return words if c.n_sent is None else words[:c.n_sent]


def stimulus(cmds: list[Cmd]) -> list[StreamBurst]:
    out = []
    for c in cmds:
        out.append(StreamBurst(hdr(CorrCmd(tx_id=c.tx_id, n=c.n), W_IN), True))
        if c.n:
            out.append(StreamBurst(_data_words(c), True))
    return out


def received(cmds: list[Cmd]):
    """The frames the receiver passes on for *cmds*, as ``(cmd, frame, x, y, err)``: a frame cut short
    is padded with zeros and carries ``TLAST_EARLY``; a command with ``n = 0`` yields one entry with no
    data (``x``, ``y`` None) and ``BAD_N``.  It stops at the first error, which is fatal."""
    for c in cmds:
        if c.n == 0:
            yield c, 0, None, None, StatusCode.BAD_N
            return
        sent = c.n * NW if c.n_sent is None else c.n_sent
        for f in range(-(-sent // NW)):
            x, y = np.array(c.x[f]), np.array(c.y[f])
            k = sent - f * NW                                  # words of this frame that arrived
            if k < NW:
                x[k * R:], y[k * R:] = 0, 0
            yield c, f, x, y, StatusCode.TLAST_EARLY if k < NW else StatusCode.OK
        if sent < c.n * NW:
            return


def expected(cmds: list[Cmd]) -> dict[str, list[np.ndarray]]:
    """What ``m_out`` and ``m_status`` record for *cmds*: up to and including the first error, which is
    fatal, so no command after it is answered."""
    out, st, frames = [], [], []
    for c, f, x, y, err in received(cmds):
        if f == 0:
            out.append(hdr(Resp(tx_id=c.tx_id, n=c.n), W_OUT))
        if x is not None:
            frames.append(pack(*frame_golden(*_split(x), *_split(y)), E_Z))
        if x is None or f == c.n - 1 or err != StatusCode.OK:   # the command's last frame: answer it
            if frames:
                out.append(np.concatenate(frames))
            st.append(hdr(Status(tx_id=c.tx_id, status=err), W_ST))
            frames = []
    return {"m_out": out, "m_status": st}


# ---------------------------------------------------------------------------
# 3. The stages
# ---------------------------------------------------------------------------


def _ep(cls, owner, name: str, bw: int):
    ep = cls(name=f"{owner.name}_{name}", sim=owner.sim, bitwidth=bw)
    setattr(owner, name, ep)
    owner.add_endpoint(ep)
    return ep


#: The cycles the stages' HLS bodies spend beyond a word a cycle, which their pysim charges here
#: (``docs/guide/timing_model/composites.md``, item 1).  Each read off traced runs at RTL (``test``,
#: ``long``, ``bad_n``: ``fidelity.run_rtl``; Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz), each the RTL's count
#: less the one cycle pysim's link already charges (``plans/ssr_fft_platform_ledger.md`` Stage 1).
STAGE_CYC = {
    "rx_start": 3,      # rx: its first command after reset (s_in's first beat at cycle 2 at RTL, x's at 8; pysim's
                        # driver offers it at 0)
    "rx_words": 5,      # rx: the CorrCmd read -> the WORDS loop's first x / y word (6 at RTL from its beat)
    "mult_lat": 5,      # mult: a word of each spectrum -> its word of z (the element loop's depth: 6 at RTL)
    "tx_resp": 1,       # tx: the frame-0 tag read -> the Resp (2 at RTL)
    "tx_data": 4,       # tx: the Resp -> the frame's first word of z read (5 at RTL)
    "tx_bad": 2,        # tx: a BAD_N command's Resp -> its Status, no data (3 at RTL, traced bad_n)
    "tx_next": 1,      # tx: its Status -> the next command's Resp (3 at RTL; 2 from a fresh tag)
}


def _cycles(mod, key: str):
    """Wait ``STAGE_CYC[key]`` of *mod*'s cycles."""
    if STAGE_CYC[key] > 0:
        yield mod.env.timeout(STAGE_CYC[key] * mod.clk.period)


def _store(ep, words, start: float, lock: simpy.Resource):
    """A deferred write (``call_after``): a pure function of its arguments, the writes kept in order."""
    with lock.request() as req:
        yield req
        yield from ep.write_pipelined(words, start)


def _until(mod, t: float):
    if t > mod.env.now:
        yield mod.env.timeout(t - mod.env.now)


def _frame_rest(ep, bw: int, have: int):
    """The rest of an ``NW``-word frame past the *have* words already read."""
    parts = []
    while have < NW:
        got = np.asarray((yield from ep.get(nwords_max=NW - have)), dtype=np.uint64).reshape(-1, _chunks(bw))
        if got.shape[0] == 0:
            raise RuntimeError(f"{ep.name}: the link stopped mid-frame")
        parts.append(got)
        have += got.shape[0]
    return np.concatenate(parts) if parts else np.zeros((0, _chunks(bw)), dtype=np.uint64)


@dataclass
class CorrRx(FreeRunMod):
    """The front: one firing a command.  ``CorrCmd``; then per frame, ``NW`` words, each split into ``R``
    samples of ``x`` (to ``fft_x``) and ``R`` of ``y`` (to ``fft_y``), then the frame's ``Tag`` to ``tx``.
    ``n = 0``: a ``BAD_N`` tag and no data.  A burst that ends early: the frame padded with zeros and tagged
    ``TLAST_EARLY``.  Either error stops it."""

    cpp_kernel_name: ClassVar[str | None] = "corr_rx"
    endpoint_port_widths: ClassVar[bool] = True
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_in", W_IN)
        _ep(StreamIFMaster, self, "m_x", E_IN.bitwidth)
        _ep(StreamIFMaster, self, "m_y", E_IN.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_tag", W_TAG)
        self.halted = False

    def kernel_task(self) -> KernelTask:
        return KernelTask("corr_rx_task", "corr_rx_task.h", ("s_in", "m_x", "m_y", "m_tag"),
                          framed=("s_in", "m_tag"))

    def _stop(self):
        self.halted = True
        yield self.event()           # fatal: never triggered, as only a reset brings the RTL back

    def run_iter(self):
        if self.halted:
            yield from self._stop()
        cmd = yield from self.s_in.get_schema(CorrCmd)
        n = int(cmd.n)
        if n == 0:
            yield from self.m_tag.write(Tag(tx_id=cmd.tx_id, n=0, frame=0, err=StatusCode.BAD_N))
            yield from self._stop()
        # Cut-through, as the body's WORDS loop: the command's burst taken at its first word, the loop
        # entered (rx_words), each frame's x and y started as its first word arrives (word f * NW of the
        # burst), and its tag written with its last word -- the frames back to back.
        t_cmd = max(self.env.now, STAGE_CYC["rx_start"] * self.clk.period)
        xin = yield from self.s_in.begin_read(pending_ok=True)
        data = np.asarray(xin.data, dtype=np.uint64).reshape(-1, _chunks(W_IN))
        sent = data.shape[0]
        per = self.clk.period
        t0 = max(xin.first, t_cmd + STAGE_CYC["rx_words"] * per)
        for f in range(-(-sent // NW)):
            seg = data[f * NW:(f + 1) * NW]
            if seg.shape[0] < NW:                              # the burst ended inside this frame
                seg = np.concatenate([seg, np.zeros((NW - seg.shape[0], seg.shape[1]), dtype=np.uint64)])
            re, im = unpack(seg, E_XY)
            t_f = t0 + f * NW * per
            yield from _until(self, t_f)
            wx = yield from self.m_x.begin(pack(re[:, :R], im[:, :R], E_IN))
            wy = yield from self.m_y.begin(pack(re[:, R:], im[:, R:], E_IN))
            early = sent < n * NW and (f + 1) * NW >= sent
            yield from _until(self, t_f + (NW - 1) * per)
            wt = yield from self.m_tag.begin(Tag(tx_id=cmd.tx_id, n=n, frame=f,
                                                 err=StatusCode.TLAST_EARLY if early else StatusCode.OK))
            yield from self.m_x.end(wx)
            yield from self.m_y.end(wy)
            yield from self.m_tag.end(wt)
            if early:
                yield from self.s_in.end_read(xin, charge_beats=True)
                yield from self._stop()
        yield from self.s_in.end_read(xin, charge_beats=True)

    def workload(self, kind: str = "test") -> dict:
        return {"s_in": stimulus(scenario(kind))}

    def golden(self, kind: str = "test") -> dict:
        xs, ys, tags = [], [], []
        for c, f, x, y, err in received(scenario(kind)):
            if x is not None:
                xs.append(pack(*_split(x), E_IN))
                ys.append(pack(*_split(y), E_IN))
            tags.append(hdr(Tag(tx_id=c.tx_id, n=c.n, frame=f, err=err), W_TAG))
        return {"m_x": xs, "m_y": ys, "m_tag": tags}


@dataclass
class ConjMult(FreeRunMod):
    """The multiply: per frame, ``NW`` words of each spectrum in, ``NW`` words of
    ``xhat * conj(yhat) / 2^SH`` out (:func:`conj_mult`).  No state: one frame a firing, each word on its own."""

    cpp_kernel_name: ClassVar[str | None] = "conj_mult"
    #: The body keeps no state between firings.
    hls_stateless: ClassVar[bool] = True
    endpoint_port_widths: ClassVar[bool] = True
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(StreamIFSlave, self, "s_x", E_SPEC.bitwidth)
        _ep(StreamIFSlave, self, "s_y", E_SPEC.bitwidth)
        _ep(StreamIFMaster, self, "m_z", E_IN.bitwidth)
        #: A frame being written while the next is read: two in flight, the writes in order.
        self._slots = simpy.Container(self.sim.env, init=2, capacity=2)
        self._wlock = simpy.Resource(self.sim.env, capacity=1)

    def kernel_task(self) -> KernelTask:
        return KernelTask("conj_mult_task", "conj_mult_task.h", ("s_x", "s_y", "m_z"))

    def run_iter(self):
        """As the body, a free-running element loop: a word of each spectrum in, a word of ``z`` out, so the
        frame of ``z`` starts once both inputs' first words are in -- both taken at their first word, not
        one whole frame after the other.  A frame that comes in pieces is read whole first."""
        yield self._slots.get(1)
        xa = yield from self.s_x.begin_read(pending_ok=True)
        xb = yield from self.s_y.begin_read(pending_ok=True)
        if xa.nwords == NW and xb.nwords == NW:
            a = np.asarray(xa.data, dtype=np.uint64).reshape(-1, _chunks(E_SPEC.bitwidth))
            b = np.asarray(xb.data, dtype=np.uint64).reshape(-1, _chunks(E_SPEC.bitwidth))
            # The pipeline's depth is a latency, not a cost per frame: the write is deferred (as
            # SsrFft's tasks do), so the next frame is read while this one's z leaves.
            start = max(xa.first, xb.first) + STAGE_CYC["mult_lat"] * self.clk.period
            yield from self.s_x.end_read(xa, charge_beats=True)
            yield from self.s_y.end_read(xb, charge_beats=True)
            z = pack(*conj_mult(*unpack(a, E_SPEC), *unpack(b, E_SPEC)), E_IN)
            self.call_after(0, _store, self.m_z, z, start, self._wlock, slot=self._slots)
            return
        self._slots.put(1)
        yield from self.s_x.end_read(xa)
        yield from self.s_y.end_read(xb)
        a = np.concatenate([np.asarray(xa.data, dtype=np.uint64).reshape(-1, _chunks(E_SPEC.bitwidth)),
                            (yield from _frame_rest(self.s_x, E_SPEC.bitwidth, xa.nwords))])
        b = np.concatenate([np.asarray(xb.data, dtype=np.uint64).reshape(-1, _chunks(E_SPEC.bitwidth)),
                            (yield from _frame_rest(self.s_y, E_SPEC.bitwidth, xb.nwords))])
        yield from self.m_z.write(pack(*conj_mult(*unpack(a, E_SPEC), *unpack(b, E_SPEC)), E_IN))

    def workload(self, kind: str = "test") -> dict:
        xs, ys = [], []
        for c in scenario(kind):
            for x, y in zip(c.x, c.y):
                xs.append(StreamBurst(pack(*fft_model.pipeline(GEO, *_split(x)), E_SPEC), False))
                ys.append(StreamBurst(pack(*fft_model.pipeline(GEO, *_split(y)), E_SPEC), False))
        return {"s_x": xs, "s_y": ys}

    def golden(self, kind: str = "test") -> dict:
        zs = []
        for c in scenario(kind):
            for x, y in zip(c.x, c.y):
                a, b = fft_model.pipeline(GEO, *_split(x)), fft_model.pipeline(GEO, *_split(y))
                zs.append(pack(*conj_mult(*a, *b), E_IN))
        return {"m_z": zs}


@dataclass
class CorrTx(FreeRunMod):
    """The back: one firing a frame's tag.  On the first frame, ``Resp``; then the frame's ``NW`` words of
    ``z``, into the command's one output burst (closed after its last frame, or after a frame tagged with
    an error); after the last, the ``Status``.  ``BAD_N``: ``Resp(tx_id, 0)``, the status, no data.  An
    error stops it."""

    cpp_kernel_name: ClassVar[str | None] = "corr_tx"
    endpoint_port_widths: ClassVar[bool] = True
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_tag", W_TAG)
        _ep(StreamIFSlave, self, "s_z", E_Z.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_out", W_OUT)
        _ep(FramedStreamIFMaster, self, "m_status", W_ST)
        self.halted = False
        self.burst: list[np.ndarray] = []

    def kernel_task(self) -> KernelTask:
        return KernelTask("corr_tx_task", "corr_tx_task.h", ("s_tag", "s_z", "m_out", "m_status"),
                          framed=("s_tag", "m_out", "m_status"))

    def run_iter(self):
        if self.halted:
            yield self.event()
        tag = yield from self.s_tag.get_schema(Tag)
        err = StatusCode(int(tag.err))
        if int(tag.frame) == 0:
            yield from _cycles(self, "tx_resp")
            yield from self.m_out.write(Resp(tx_id=tag.tx_id, n=0 if err == StatusCode.BAD_N else tag.n))
            yield from _cycles(self, "tx_data" if err != StatusCode.BAD_N else "tx_bad")
        if err != StatusCode.BAD_N:
            # The HLS body forwards each word as it comes; pysim's unit is the burst, so the command's
            # frames are gathered and written as the one burst the RTL's TLAST closes -- started when the
            # first frame's first word came (write_pipelined), so it ends with the last frame, not a
            # burst's length after it.
            x = yield from self.s_z.begin_read(pending_ok=True)
            if int(tag.frame) == 0:
                self.t0 = x.first
            yield from self.s_z.end_read(x, charge_beats=True)
            z = np.asarray(x.data, dtype=np.uint64).reshape(-1, _chunks(E_Z.bitwidth))
            if z.shape[0] < NW:
                z = np.concatenate([z, (yield from _frame_rest(self.s_z, E_Z.bitwidth, z.shape[0]))])
            self.burst.append(z)
            if int(tag.frame) < int(tag.n) - 1 and err == StatusCode.OK:
                return
            yield from self.m_out.write_pipelined(np.concatenate(self.burst), self.t0)
            self.burst = []
        yield from self.m_status.write(Status(tx_id=tag.tx_id, status=err))
        if err != StatusCode.OK:
            self.halted = True
            yield self.event()
        yield from _cycles(self, "tx_next")

    def workload(self, kind: str = "test") -> dict:
        tags, zs = [], []
        for c, f, x, y, err in received(scenario(kind)):
            tags.append(StreamBurst(hdr(Tag(tx_id=c.tx_id, n=c.n, frame=f, err=err), W_TAG), True))
            if x is not None:
                zs.append(StreamBurst(pack(*frame_golden(*_split(x), *_split(y)), E_Z), False))
        return {"s_tag": tags, "s_z": zs}

    def golden(self, kind: str = "test") -> dict:
        return expected(scenario(kind))


# ---------------------------------------------------------------------------
# 4. The composite
# ---------------------------------------------------------------------------

#: Link depths, in words.
DEPTH = {
    # rx writes a word to each FFT in the same iteration, and each FFT takes a word a cycle: nothing
    # piles up, so a few words of slack.
    "x": 4, "y": 4,
    # The two forward FFTs are one configuration fed in lockstep, so their outputs are aligned to the
    # cycle: the multiply reads a word of each per iteration, and the lead between them is ~0.
    "xhat": 4, "yhat": 4,
    "zhat": 4, "zo": 4,
    # One tag a frame, written after the frame enters the FFTs and read as its z leaves the inverse: it
    # must hold the frames between rx and tx or rx waits.  At RTL (Vitis 2025.1) the chain's latency is
    # ~2,050 cycles, 8 frames, so 6-7 tags are in flight at full rate: 8 holds them (the ``long``
    # scenario's twelve frames stream without a gap, measured; 16 times the same and moves the FIFO into
    # BRAM, +4 BRAM_18K).  A wait costs throughput, never a deadlock: the link is beside the datapath,
    # not on a cycle.
    "tag": 8,
}


def _fft_platform():
    """The packaged platform the FFTs' timing was measured on (xczu48dr at 250 MHz, Vitis 2025.1)."""
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.streams.timing import PLATFORM

    return packaged_platforms_dir() / PLATFORM


@dataclass
class FftCorr(FreeRunMod):
    """The correlator: ``rx``, two forward ``SsrFft``, ``mult``, the inverse ``SsrFft``, ``tx``; boundary
    ``s_in``, ``m_out``, ``m_status``."""

    cpp_kernel_name: ClassVar[str | None] = "fft_corr"
    #: Each boundary port at its own width (256-bit input words, 216-bit answers, 32-bit statuses).
    endpoint_port_widths: ClassVar[bool] = True
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: The FFTs' pysim: ``"flat"`` (one process an FFT) is the fast default; ``"tasks"`` models every task.
    fft_pysim: str = "flat"
    #: The FFTs' commutators (``SsrFft.commutator``): the buffered default, or ``"delay"`` -- kept to measure
    #: what the buffered ones bought (``fft_corr_delay.py``).
    fft_commutator: str = DEFAULT_COMMUTATOR

    #: The harness's copy keeps the FFTs' commutator form.
    build_fields: ClassVar[tuple[str, ...]] = ("fft_commutator",)

    def __post_init__(self) -> None:
        super().__post_init__()
        n = self.name
        # The FFTs' task latencies as measured on the platform (SsrFft.platform_dir): the library's own
        # calibration, looked up, not this example's.
        fft = dict(sim=self.sim, clk=self.clk, L=L, reorder="pingpong", pysim=self.fft_pysim,
                   commutator=self.fft_commutator, platform_dir=_fft_platform())
        self.rx = CorrRx(name=f"{n}_rx", sim=self.sim, clk=self.clk)
        self.fft_x = SsrFft(name=f"{n}_fft_x", **fft)
        self.fft_y = SsrFft(name=f"{n}_fft_y", **fft)          # the same configuration: nothing more to say
        self.mult = ConjMult(name=f"{n}_mult", sim=self.sim, clk=self.clk)
        self.ifft = SsrFft(name=f"{n}_ifft", inverse=True, **fft)
        self.tx = CorrTx(name=f"{n}_tx", sim=self.sim, clk=self.clk)
        for c in (self.rx, self.fft_x, self.fft_y, self.mult, self.ifft, self.tx):
            self.add_comp(c)

        def link(name, master, slave, bw, framed=False):
            iface = StreamIF(name=f"{n}_{name}_if", sim=self.sim, clk=self.clk, bitwidth=bw, framed=framed,
                             depth=DEPTH[name])
            iface.bind("master", master)
            iface.bind("slave", slave)
            self.add_if(iface)

        link("x", self.rx.m_x, self.fft_x.s_in, E_IN.bitwidth)
        link("y", self.rx.m_y, self.fft_y.s_in, E_IN.bitwidth)
        link("xhat", self.fft_x.m_out, self.mult.s_x, E_SPEC.bitwidth)
        link("yhat", self.fft_y.m_out, self.mult.s_y, E_SPEC.bitwidth)
        link("zhat", self.mult.m_z, self.ifft.s_in, E_IN.bitwidth)
        link("zo", self.ifft.m_out, self.tx.s_z, E_Z.bitwidth)
        link("tag", self.rx.m_tag, self.tx.s_tag, W_TAG, framed=True)

        self.s_in = self.rx.s_in
        self.m_out = self.tx.m_out
        self.m_status = self.tx.m_status
        self.boundary = ["s_in", "m_out", "m_status"]

    def workload(self, kind: str = "test") -> dict:
        return {"s_in": stimulus(scenario(kind))}

    def golden(self, kind: str = "test") -> dict:
        return expected(scenario(kind))
