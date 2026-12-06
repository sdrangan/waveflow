"""Command-response affine transform: y = a*x + b, rounded in float32 at each operation."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import ClassVar

import numpy as np

from waveflow.hw.arrayutils import array, write_array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, EnumField, FloatField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave
from waveflow.utils.burst_io import StreamBurst

W = 32
Float32 = FloatField.specialize(bitwidth=32, include_dir="include")
U16 = IntField.specialize(bitwidth=16, signed=False)


class StatusCode(IntEnum):
    OK = 0
    TLAST_EARLY = 1


class CmdHdr(DataList):
    elements = {
        "tx_id": {"schema": U16, "description": "command id"},
        "n": {"schema": U16, "description": "announced sample count"},
        "a": {"schema": Float32, "description": "multiplier"},
        "b": {"schema": Float32, "description": "offset"},
    }


class Resp(DataList):
    elements = {
        "tx_id": {"schema": U16, "description": "command answered"},
        "n": {"schema": U16, "description": "announced result count"},
    }


class Status(DataList):
    elements = {
        "tx_id": {"schema": U16, "description": "command reported"},
        "status": {"schema": EnumField.specialize(enum_type=StatusCode),
                   "description": "OK or fatal early TLAST"},
    }


@dataclass(frozen=True)
class Cmd:
    tx_id: int
    samples: np.ndarray
    a: float
    b: float
    sent: int | None = None

    @property
    def n(self) -> int:
        return len(self.samples)

    @property
    def n_sent(self) -> int:
        return self.n if self.sent is None else self.sent

    def __post_init__(self) -> None:
        if not 1 <= self.n_sent <= self.n <= 65535:
            raise ValueError("expected 1 <= samples sent <= samples announced <= 65535")


def default_cmds(seed: int = 1) -> list[Cmd]:
    rng = np.random.default_rng(seed)

    def samples(n: int) -> np.ndarray:
        return rng.uniform(-2, 2, n).astype(np.float32)

    return [Cmd(11, samples(17), -0.75, 0.25), Cmd(12, samples(1), 2, -1),
            Cmd(13, samples(5), 1.25, 0.5, sent=2), Cmd(14, samples(3), 0, 4)]


def _words(samples: np.ndarray) -> np.ndarray:
    return np.asarray(write_array(samples, elem_type=Float32, word_bw=W), dtype=np.uint64)


def stimulus(cmds: list[Cmd]) -> list[StreamBurst]:
    bursts = []
    for c in cmds:
        hdr = CmdHdr(tx_id=c.tx_id, n=c.n, a=c.a, b=c.b)
        bursts.append(StreamBurst(np.asarray(hdr.serialize(word_bw=W), dtype=np.uint64), True))
        bursts.append(StreamBurst(_words(np.asarray(c.samples[:c.n_sent], np.float32)), True))
    return bursts


def expected(cmds: list[Cmd]) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Compute both output streams from the command intents, not the input words."""
    out, statuses = [], []
    for c in cmds:
        resp = Resp(tx_id=c.tx_id, n=c.n)
        out.append(np.asarray(resp.serialize(word_bw=W), dtype=np.uint64))
        x = np.asarray(c.samples[:c.n_sent], np.float32)
        out.append(_words(np.float32(c.a) * x + np.float32(c.b)))
        code = StatusCode.OK if c.n_sent == c.n else StatusCode.TLAST_EARLY
        status = Status(tx_id=c.tx_id, status=code)
        statuses.append(np.asarray(status.serialize(word_bw=W), dtype=np.uint64))
        if code != StatusCode.OK:
            break
    return out, statuses


@dataclass
class AffineKernel(FreeRunMod):
    """One firing consumes one framed command and its sample burst."""

    cpp_kernel_name: ClassVar[str] = "affine_kernel"
    clk: Clock = field(default_factory=lambda: Clock(freq=100e6))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = FramedStreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=W)
        self.m_out = FramedStreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=W)
        self.m_status = FramedStreamIFMaster(name=f"{self.name}_m_status", sim=self.sim, bitwidth=W)
        for port in (self.s_in, self.m_out, self.m_status):
            self.add_endpoint(port)

    def workload(self, kind: str = "test") -> dict:
        if kind != "test":
            raise ValueError(f"unknown workload: {kind}")
        return {"s_in": stimulus(default_cmds())}

    def golden(self, kind: str = "test") -> dict:
        if kind != "test":
            raise ValueError(f"unknown workload: {kind}")
        out, statuses = expected(default_cmds())
        return {"m_out": out, "m_status": statuses}

    def run_iter(self):
        hdr = yield from self.s_in.get_schema(CmdHdr)
        yield from self.m_out.write(Resp(tx_id=hdr.tx_id, n=hdr.n))
        samples = yield from self.s_in.get_array(Float32, hdr.n)
        y = array(Float32, hdr.a * samples.val + hdr.b)
        yield from self.m_out.write_array(Float32, hdr.n, y)
        code = StatusCode.OK if len(samples.val) == hdr.n else StatusCode.TLAST_EARLY
        yield from self.m_status.write(Status(tx_id=hdr.tx_id, status=code))
        if code == StatusCode.TLAST_EARLY:
            yield self.event()  # Never signaled: only a reset can accept another command.
