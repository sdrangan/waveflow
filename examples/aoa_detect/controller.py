"""controller.py -- the controller, in pysim (``docs/examples/aoa_detect/arch.md``, *The controller*).

A free-running kernel between the capture and power detector and the two unit pools.  It turns each
notification into a job, each result into a decision, answers every notification once with the
channel's state, and emits a :class:`ResultMsg` for every decision (an arrival detected, a departure
declared).  Only the controller decides: the units compute statistics.

**Ports:**

========== ============================================ =========================================
port       stream                                       outside the kernel
========== ============================================ =========================================
s_notif    in: :class:`Notification`                    the capture and power detector
m_state    out: :class:`StateMsg`                       the capture (the notification's credit)
m_ajob     out: :class:`ArrivalJob`                     the systolic pool (its dispatcher)
m_djob     out: :class:`DepartureJob`                   the vector pool (its dispatcher)
s_ares     in: :class:`ArrivalResult`                   the systolic pool (its arbiter)
s_dres     in: :class:`DepartureResult`                 the vector pool (its arbiter)
m_result   out: :class:`ResultMsg`                      the host's results queue
========== ============================================ =========================================

**Choices, stated.**

* **Results before notifications**: a firing takes an arrival result, else a departure result, else a
  notification (``wait_any`` in that order, then the first that holds a message).  A result frees a
  unit and answers a channel, so it goes first.
* **Jobs are never waited for.**  At most ``n_cred`` notifications are outstanding (the capture's
  credits), so the job links are sized to hold that many and a write cannot block.
* **The pending table** is indexed by the notification's ``tx_id`` (its low bits): the channel, block
  and kind of each job in flight, since a result echoes only the ``tx_id``.
* **The thresholds are tables, one entry a direction** (``tau_p``, ``tau_pb``): the stored statistics
  carry a per-direction scale (the quantized steering vectors' norms, ``golden.py``), so the tests'
  thresholds do too.  Integer tables, ``ceil`` of the golden's, so the comparisons are the golden's
  exactly.  Constant here, as the steering table is in the units; a register bank later.
* **A late read decides nothing**: the channel is answered with the state it had, so the detector
  notifies again on its next block, and the lateness is counted.
* **Timing, analytic**: :data:`MSG_CYCLES` a message handled (a table lookup, a compare, a message out).

Not modelled: the summary record to the A53 every ``P`` blocks.  A deployed design has it; the study's
metrics do not need it (``arch.md``, *The testbench*).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from examples.aoa_detect.golden import AoaGolden
from examples.aoa_detect.schemas import (
    ArrivalJob,
    ArrivalResult,
    ChState,
    DepartureJob,
    DepartureResult,
    Kind,
    Notification,
    ReadStatus,
    ResultMsg,
    StateMsg,
)
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, wait_any

MSG_BW = 128
#: A message handled: a table lookup, a compare, a message out (analytic, ``timing.md``).
MSG_CYCLES = 4


@dataclass
class Controller(FreeRunMod):
    """The controller.  One firing = one message handled."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_controller"

    C: int = 8
    n_cred: int = 16
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: Cycles a message handled (analytic, :data:`MSG_CYCLES`; a study may perturb it).
    msg_cycles: float = MSG_CYCLES

    def __post_init__(self) -> None:
        super().__post_init__()
        F = lambda n, cls: cls(name=f"{self.name}_{n}", sim=self.sim, bitwidth=MSG_BW)
        self.s_notif = F("s_notif", FramedStreamIFSlave)
        self.m_state = F("m_state", FramedStreamIFMaster)
        self.m_ajob = F("m_ajob", FramedStreamIFMaster)
        self.m_djob = F("m_djob", FramedStreamIFMaster)
        self.s_ares = F("s_ares", FramedStreamIFSlave)
        self.s_dres = F("s_dres", FramedStreamIFSlave)
        self.m_result = F("m_result", FramedStreamIFMaster)
        for ep in (self.s_notif, self.m_state, self.m_ajob, self.m_djob, self.s_ares, self.s_dres,
                   self.m_result):
            self.add_endpoint(ep)
        g = self.golden
        self.tau_p = np.array([math.ceil(v) for v in g.tau_p], dtype=np.int64)
        self.tau_pb = np.array([math.ceil(v) for v in g.tau_pb], dtype=np.int64)
        # the table per channel
        self.state = np.full(self.C, ChState.ABSENT, dtype=np.int64)
        self.track = np.full(self.C, -1, dtype=np.int64)
        self.pend: dict[int, tuple[int, int, Kind]] = {}     # tx_id -> (channel, block, kind)
        #: Per job, for the study: ``[kind, channel, block, cycle notified, cycle answered, late]``.
        self.job_log: list[list] = []
        self._log_of: dict[int, list] = {}
        self.counts = {"searches": 0, "checks": 0, "detections": 0, "stops": 0, "late": 0,
                       "answered": 0}

    def run_iter(self):
        yield from wait_any(self.s_ares, self.s_dres, self.s_notif)
        r = yield from self.s_ares.get_schema_nb(ArrivalResult)
        if r is None:
            r = yield from self.s_dres.get_schema_nb(DepartureResult)
        if r is not None:
            yield self.env.timeout(self.msg_cycles * self.clk.period)
            yield from self._result(r)
            return
        m = yield from self.s_notif.get_schema(Notification)
        yield self.env.timeout(self.msg_cycles * self.clk.period)
        yield from self._notification(m)

    def _notification(self, m):
        j, tx = int(m.channel), int(m.tx_id)
        if tx in self.pend:
            raise RuntimeError(f"{self.name}: tx_id {tx} already pending -- more than the table holds")
        self.pend[tx] = (j, int(m.block), m.kind)
        rec = [Kind(int(m.kind)), j, int(m.block), self.env.now * self.clk.freq, None, False]
        self.job_log.append(rec)
        self._log_of[tx] = rec
        if m.kind == Kind.ARRIVAL:
            self.counts["searches"] += 1
            yield from self.m_ajob.write(ArrivalJob(tx_id=tx, channel=j, slot=m.slot, block=m.block))
        else:
            self.counts["checks"] += 1
            yield from self.m_djob.write(DepartureJob(tx_id=tx, channel=j, slot=m.slot, block=m.block,
                                                      ell=int(self.track[j])))

    def _result(self, r):
        j, n, kind = self.pend.pop(int(r.tx_id))
        rec = self._log_of.pop(int(r.tx_id))
        rec[4], rec[5] = self.env.now * self.clk.freq, r.status == ReadStatus.LATE
        if r.status == ReadStatus.LATE:
            self.counts["late"] += 1
        elif kind == Kind.ARRIVAL:
            ell = int(r.ell)
            if int(r.p) >= self.tau_p[ell]:                       # a.4
                self.state[j], self.track[j] = ChState.ACTIVE, ell
                self.counts["detections"] += 1
                yield from self.m_result.write(ResultMsg(channel=j, block=n, kind=Kind.ARRIVAL, ell=ell,
                                                         p=int(r.p)))
        else:
            ell = int(self.track[j])
            if int(r.pb) < self.tau_pb[ell]:                      # b.2
                self.state[j], self.track[j] = ChState.ABSENT, -1
                self.counts["stops"] += 1
                yield from self.m_result.write(ResultMsg(channel=j, block=n, kind=Kind.DEPARTURE, ell=ell,
                                                         p=0))
        self.counts["answered"] += 1
        yield from self.m_state.write(StateMsg(tx_id=r.tx_id, channel=j, state=ChState(int(self.state[j]))))


__all__ = ["MSG_CYCLES", "Controller"]
