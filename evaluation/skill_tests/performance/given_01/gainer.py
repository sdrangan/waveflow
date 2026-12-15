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
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from waveflow.hw.arrayutils import array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF
from waveflow.utils.burst_io import StreamBurst

W = 32
NMAX = 4096
TOK_DEPTH = 4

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

    def run_iter(self):
        cmd = yield from self.s_cmd.get_schema(GainCmd)
        yield from self.m_tok.write(GainTok(tx_id=cmd.tx_id, n=cmd.n, gain=gain_of(cmd.target)))

    def workload(self, kind: str = "test") -> dict:
        return {"s_cmd": [_burst(c) for c in commands(scenario(kind))]}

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

    def run_iter(self):
        tok = yield from self.s_tok.get_schema(GainTok)
        n = int(tok.n)
        x = (yield from self.s_x.get_array(I16, n)).val
        yield from self.m_y.write_array(I16, n, array(I16, scale(x, int(tok.gain))))
        yield from self.m_status.write(GainStatus(tx_id=tok.tx_id, n=n))

    def workload(self, kind: str = "test") -> dict:
        jobs = scenario(kind)
        return {"s_tok": [_burst(t) for t in tokens(jobs)], "s_x": samples(jobs)}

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
    """``test``: the jobs the lead ran at RTL (``SPEC.md``): 16, 64 and 256 samples."""
    rng = np.random.default_rng({"test": 3}[kind])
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
           "GainCmd", "GainTok", "GainStatus", "gain_of", "scale", "W", "NMAX", "TOK_DEPTH"]
