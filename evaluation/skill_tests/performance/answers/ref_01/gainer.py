"""A gain block as a pipeline of two kernels: ``Recip`` turns a target level into a gain, ``Apply`` scales
the samples by it.  Python only, with no timing model yet.

One job is a command on ``s_cmd`` and its samples on ``s_x``::

    s_cmd    : GainCmd(tx_id, n, target)             one word
    s_x      : x[0..n-1]                             int16, two a word
    m_y      : y[0..n-1]                             int16, two a word
    m_status : GainStatus(tx_id, n)                  one per job, after its samples

The composite::

    s_cmd --> [Recip] --GainTok--> [Apply] --> m_y, m_status
    s_x   ------------------------^

* **Recip** computes ``gain = 2**24 // target``.  Its HLS body is a restoring divider: one loop of 24
  iterations, not pipelined, so every job takes the same time whatever ``n`` is.  It sends one
  ``GainTok(tx_id, n, gain)`` per job.
* **Apply** reads the token, then the job's samples, and writes ``y = sat16((x * gain) >> 16)``.  Its
  HLS body is one loop over the words at ``PIPELINE II=1``, a word (two samples) a cycle, then the
  status.

**Timing** (the reference answer to ``SPEC.md``).  Each stage carries its own timed phases, fitted alone
in its own harness at RTL (``gainer_build.py``: ``recip_calib_phases``, ``apply_calib_phases``) and filed
under its identity in :data:`CALIB`.  Until then each predicts its *seed*, a placeholder from the body's
structure.  The composite has no phase and no constant of its own: its timing is its stages', and the
lead's RTL run (:data:`RTL_STATUS`) is the check on it (``test_gainer.py``), never a fit.

* ``Recip.div``: sequential (``timeout``): the last command word in to the token's first word out.  A
  divider that is not pipelined takes the same time on every job: a constant, no feature.
* ``Apply.loop``: pipelined (``pipeline``): ``lat`` the first sample word in to the first result out,
  ``fill`` the first result to the last, ``nwords - 1`` cycles at II=1.  Its calibration workload spans
  the production range, 1 to 2048 words (4096 samples), so no length is extrapolated past a measured one.
* ``Apply.status``: sequential: the last result to the status.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import numpy as np

from waveflow.hw.arrayutils import array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF
from waveflow.hw.timed_phase import TimedPhase
from waveflow.utils.burst_io import StreamBurst

W = 32
NMAX = 4096
TOK_DEPTH = 4
HERE = Path(__file__).resolve().parent
#: Each stage's fitted timing, filed under the stage's identity by its calibration.
CALIB = HERE / "calib"
#: The lead's RTL run of the whole block on ``scenario("test")`` (Vitis HLS 2025.1, xczu48dr, 250 MHz): the
#: cycle each job's status left.  A check on the composed pysim, never fitted to.
RTL_STATUS = {0: 113, 1: 235, 2: 429}
#: The calibration lengths, in samples: 1 to 4096 (the production range), two of them held out.
CALIB_N = (2, 8, 30, 64, 96, 200, 512, 1000, 2048, 4096)

U16 = IntField.specialize(bitwidth=16, signed=False)
U32 = IntField.specialize(bitwidth=32, signed=False)
I16 = IntField.specialize(bitwidth=16, signed=True)


class GainCmd(DataList):
    elements = {"tx_id": {"schema": U16}, "n": {"schema": U16},
                "target": {"schema": U16, "description": "the level a full-scale sample is scaled to"}}


class GainTok(DataList):
    """Recip -> Apply, one per job."""
    elements = {"tx_id": {"schema": U16}, "n": {"schema": U16}, "gain": {"schema": U32}}


class GainStatus(DataList):
    elements = {"tx_id": {"schema": U16}, "n": {"schema": U16}}


# --- the golden ---------------------------------------------------------------------------------

def gain_of(target: int) -> int:
    return (1 << 24) // int(target)


def scale(x: np.ndarray, gain: int) -> np.ndarray:
    y = (x.astype(np.int64) * int(gain)) >> 16
    return np.clip(y, -32768, 32767).astype(np.int16)


# --- the stages ---------------------------------------------------------------------------------

@dataclass
class Recip(FreeRunMod):
    cpp_kernel_name: ClassVar[str | None] = "gain_recip"
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_cmd = FramedStreamIFSlave(name=f"{self.name}_s_cmd", sim=self.sim, bitwidth=W)
        self.m_tok = FramedStreamIFMaster(name=f"{self.name}_m_tok", sim=self.sim, bitwidth=W)
        for ep in (self.s_cmd, self.m_tok):
            self.add_endpoint(ep)
        #: Seed: 24 divider iterations at about three cycles each, plus the read and the write.
        self.div_phase = TimedPhase("div", spans={"div": (self.s_cmd.last, self.m_tok.first)},
                                    seed={"div": {"intercept": 76.0}}, calib_dir=CALIB)
        self.add_timing_phase(self.div_phase)

    #: ``div`` is a constant (no feature): nothing to hold out.
    calib_holdout: ClassVar[dict] = {}

    def run_iter(self):
        cmd = yield from self.s_cmd.get_schema(GainCmd)
        yield self.div_phase.timeout()
        yield from self.m_tok.write(GainTok(tx_id=cmd.tx_id, n=cmd.n, gain=gain_of(cmd.target)))

    def workload(self, kind: str = "test") -> dict:
        # "calib": commands spaced so the divider is idle when each arrives (the span is the body's own).
        jobs = scenario(kind)
        gap = 200 if kind == "calib" else 0
        return {"s_cmd": [StreamBurst(_words(c), gap_before=gap) for c in commands(jobs)]}

    def golden(self, kind: str = "test") -> dict:
        return {"m_tok": [_words(t) for t in tokens(scenario(kind))]}


@dataclass
class Apply(FreeRunMod):
    cpp_kernel_name: ClassVar[str | None] = "gain_apply"
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_tok = FramedStreamIFSlave(name=f"{self.name}_s_tok", sim=self.sim, bitwidth=W)
        self.s_x = FramedStreamIFSlave(name=f"{self.name}_s_x", sim=self.sim, bitwidth=W)
        self.m_y = FramedStreamIFMaster(name=f"{self.name}_m_y", sim=self.sim, bitwidth=W)
        self.m_status = FramedStreamIFMaster(name=f"{self.name}_m_status", sim=self.sim, bitwidth=W)
        for ep in (self.s_tok, self.s_x, self.m_y, self.m_status):
            self.add_endpoint(ep)
        #: Seeds: a short pipeline (latency 6), II=1 over the words.
        self.loop_phase = TimedPhase(
            "loop", spans={"lat": (self.s_x.first, self.m_y.first), "fill": (self.m_y.first, self.m_y.last)},
            features=("nwords",),
            seed={"lat": {"intercept": 6.0, "nwords": 0.0}, "fill": {"intercept": -1.0, "nwords": 1.0}},
            calib_dir=CALIB)
        self.status_phase = TimedPhase("status", spans={"st": (self.m_y.last, self.m_status.first)},
                                       seed={"st": {"intercept": 2.0}}, calib_dir=CALIB)
        for ph in (self.loop_phase, self.status_phase):
            self.add_timing_phase(ph)

    #: Two interior lengths, in words (96 and 1000 samples of CALIB_N), test the fit.
    calib_holdout: ClassVar[dict] = {"nwords": (48, 500)}

    def run_iter(self):
        tok = yield from self.s_tok.get_schema(GainTok)
        n = int(tok.n)
        gain = int(tok.gain)
        yield from self.loop_phase.pipeline(lambda x: array(I16, scale(x.val, gain)),
                                            load=self.s_x.get_array(I16, n),
                                            store=self.m_y.write_array(I16, n), nwords=(n + 1) // 2)
        yield self.status_phase.timeout()
        yield from self.m_status.write(GainStatus(tx_id=tok.tx_id, n=n))

    def workload(self, kind: str = "test") -> dict:
        # "calib": each job's samples arrive after its token, spaced so the loop is idle when they do.
        jobs = scenario(kind)
        gap = 2200 if kind == "calib" else 0
        return {"s_tok": [StreamBurst(_words(t), gap_before=gap) for t in tokens(jobs)],
                "s_x": [StreamBurst(b.words, gap_before=gap) for b in samples(jobs)]}

    def golden(self, kind: str = "test") -> dict:
        return expected(scenario(kind))


@dataclass
class Gainer(FreeRunMod):
    """The composite kernel: no body, two children, one internal link."""

    cpp_kernel_name: ClassVar[str | None] = "gainer"
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.recip = Recip(name=f"{self.name}_recip", sim=self.sim, clk=self.clk)
        self.apply = Apply(name=f"{self.name}_apply", sim=self.sim, clk=self.clk)
        for c in (self.recip, self.apply):
            self.add_comp(c)
        tok = StreamIF(name=f"{self.name}_tok_if", sim=self.sim, clk=self.clk, bitwidth=W, framed=True,
                       depth=TOK_DEPTH)
        tok.bind("master", self.recip.m_tok)
        tok.bind("slave", self.apply.s_tok)
        self.add_if(tok)
        self.boundary = ["s_cmd", "s_x", "m_y", "m_status"]
        self.s_cmd = self.recip.s_cmd
        self.s_x = self.apply.s_x
        self.m_y = self.apply.m_y
        self.m_status = self.apply.m_status

    def workload(self, kind: str = "test") -> dict:
        jobs = scenario(kind)
        return {"s_cmd": [_burst(c) for c in commands(jobs)], "s_x": samples(jobs)}

    def golden(self, kind: str = "test") -> dict:
        return expected(scenario(kind))


# --- scenarios ----------------------------------------------------------------------------------

@dataclass
class Job:
    tx_id: int
    x: np.ndarray
    target: int


def _words(msg) -> np.ndarray:
    return np.asarray(msg.serialize(word_bw=W), dtype=np.uint64)


def _burst(msg) -> StreamBurst:
    return StreamBurst(_words(msg))


def scenario(kind: str = "test") -> list[Job]:
    """``test``: the jobs the lead ran at RTL (``SPEC.md``): 16, 64 and 256 samples.  ``calib``: every
    length in :data:`CALIB_N`, the production range."""
    rng = np.random.default_rng({"test": 3, "calib": 4}[kind])
    if kind == "calib":
        sizes, targets = CALIB_N, tuple(300 + 997 * i for i in range(len(CALIB_N)))
    else:
        sizes, targets = (16, 64, 256), (300, 1200, 40000)
    return [Job(i, rng.integers(-3000, 3000, n).astype(np.int16), t)
            for i, (n, t) in enumerate(zip(sizes, targets))]


def commands(jobs: list[Job]) -> list[GainCmd]:
    return [GainCmd(tx_id=j.tx_id, n=len(j.x), target=j.target) for j in jobs]


def tokens(jobs: list[Job]) -> list[GainTok]:
    return [GainTok(tx_id=j.tx_id, n=len(j.x), gain=gain_of(j.target)) for j in jobs]


def samples(jobs: list[Job]) -> list[StreamBurst]:
    return [StreamBurst(_words(array(I16, j.x))) for j in jobs]


def expected(jobs: list[Job]) -> dict:
    return {"m_y": [_words(array(I16, scale(j.x, gain_of(j.target)))) for j in jobs],
            "m_status": [_words(GainStatus(tx_id=j.tx_id, n=len(j.x))) for j in jobs]}


__all__ = ["Recip", "Apply", "Gainer", "Job", "scenario", "commands", "tokens", "samples", "expected",
           "GainCmd", "GainTok", "GainStatus", "gain_of", "scale", "W", "NMAX", "TOK_DEPTH", "CALIB",
           "RTL_STATUS", "CALIB_N"]
