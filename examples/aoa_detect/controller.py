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
* **The pending table** is indexed by the notification's ``tx_id``'s low bits (:data:`NPEND` entries,
  as the HLS body's memory is): the channel, block and kind of each job in flight, since a result echoes
  only the ``tx_id``.  Two jobs in flight on one entry would be ``NPEND`` notifications apart; with
  ``n_cred`` of them outstanding at most and a job answered within blocks, it does not happen in the
  design, and the model refuses it.
* **The thresholds are tables, one entry a direction** (``tau_p``, ``tau_pb``): the stored statistics
  carry a per-direction scale (the quantized steering vectors' norms, ``golden.py``), so the tests'
  thresholds do too.  Integer tables, ``ceil`` of the golden's, so the comparisons are the golden's
  exactly.  Constant here, as the steering table is in the units; a register bank later.
* **A late read decides nothing**: the channel is answered with the state it had, so the detector
  notifies again on its next block, and the lateness is counted.
* **Timing, measured**: :data:`MSG_CYCLES` a message handled (a table lookup, a compare, a message
  out), and :data:`RESULT_EXTRA_CYCLES` more for a result (``plans/aoa_devices_rtl.md``, Part C).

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
#: A message handled: a table lookup, a compare, a message out.  Measured (``plans/aoa_devices_rtl.md``,
#: Part C; xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at 4 ns): a notification to its job at a unit,
#: through the controller and the pool's dispatcher, 7 or 9 cycles at RTL, 10 in pysim on this -- the
#: 48 jobs of the gate's script within 3 cycles each, on average 0.2 apart.  Was 4, analytic; it stands.
MSG_CYCLES = 4
#: What a result costs beyond :data:`MSG_CYCLES`: its pending entry and the direction's threshold read,
#: the compare, the result and the state messages out.  Measured likewise: a result to its state
#: message 10 to 13 cycles at RTL, 2.1 more than pysim's on ``MSG_CYCLES`` alone, on average.
RESULT_EXTRA_CYCLES = 2
#: At ``C = 12`` (``plans/aoa_site_c12_rtl.md``, Part B; xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at 4 ns),
#: the body's channel index a clamp (it was a 12-cycle remainder by 12) and its firing 2 to 5 cycles
#: against 2 to 4, measured on the scripted system at 12 channels: a notification to its job at a free
#: unit 1.0 cycle quicker than on :data:`MSG_CYCLES` (22 such jobs, -3 to +1), a result to its state
#: message 0.9 slower (70 results, -2 to +3).  Refitted so: a message 3 cycles, a result 4 more.
MSG_CYCLES_C12 = 3
RESULT_EXTRA_CYCLES_C12 = 4


def msg_cycles_of(C: int) -> int:
    """A message handled, measured: :data:`MSG_CYCLES`, :data:`MSG_CYCLES_C12` at ``C = 12``."""
    return MSG_CYCLES_C12 if int(C) == 12 else MSG_CYCLES


def result_extra_of(C: int) -> int:
    """A result's extra cycles, measured: :data:`RESULT_EXTRA_CYCLES`, :data:`RESULT_EXTRA_CYCLES_C12` at 12."""
    return RESULT_EXTRA_CYCLES_C12 if int(C) == 12 else RESULT_EXTRA_CYCLES


#: The pending table's entries: a ``tx_id``'s low 8 bits.
NPEND = 256


def thresh_tables(golden: AoaGolden) -> tuple[np.ndarray, np.ndarray]:
    """``(tau_p, tau_pb)``: the golden's per-direction thresholds, ``ceil``-ed to the integers the
    stored statistics are compared with (the comparisons the golden's exactly)."""
    return (np.array([math.ceil(v) for v in golden.tau_p], dtype=np.int64),
            np.array([math.ceil(v) for v in golden.tau_pb], dtype=np.int64))


@dataclass
class Controller(FreeRunMod):
    """The controller.  One firing = one message handled."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_controller"

    C: int = 8
    n_cred: int = 16
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: Cycles a message handled (``None``: the measured model, :func:`msg_cycles_of`; a study may
    #: perturb it).
    msg_cycles: float | None = None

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
        self.tau_p, self.tau_pb = thresh_tables(self.golden)
        if self.msg_cycles is None:
            self.msg_cycles = msg_cycles_of(self.C)
        self.result_extra = result_extra_of(self.C)
        # the table per channel
        self.state = np.full(self.C, ChState.ABSENT, dtype=np.int64)
        self.track = np.full(self.C, -1, dtype=np.int64)
        self.pend: dict[int, tuple[int, int, Kind]] = {}     # tx_id -> (channel, block, kind)
        #: Per job, for the study: ``[kind, channel, block, cycle notified, cycle answered, late]``.
        self.job_log: list[list] = []
        self._log_of: dict[int, list] = {}
        self.counts = {"searches": 0, "checks": 0, "detections": 0, "stops": 0, "late": 0,
                       "answered": 0}
        #: Every message handled, ``(port, message)`` in order, and every one sent, by port: what the
        #: HLS body's csim replays and is compared with (``ctl_csim``).
        self.trace_in: list[tuple[str, object]] = []
        self.trace_out: dict[str, list] = {p: [] for p in ("m_state", "m_ajob", "m_djob", "m_result")}

    def run_iter(self):
        yield from wait_any(self.s_ares, self.s_dres, self.s_notif)
        r = yield from self.s_ares.get_schema_nb(ArrivalResult)
        port = "s_ares"
        if r is None:
            r = yield from self.s_dres.get_schema_nb(DepartureResult)
            port = "s_dres"
        if r is not None:
            self.trace_in.append((port, r))
            yield self.env.timeout((self.msg_cycles + self.result_extra) * self.clk.period)
            yield from self._result(r)
            return
        m = yield from self.s_notif.get_schema(Notification)
        self.trace_in.append(("s_notif", m))
        yield self.env.timeout(self.msg_cycles * self.clk.period)
        yield from self._notification(m)

    def kernel_task(self):
        """``aoa_controller_task`` (``src/aoa_controller_task.h``): templated on the channels and the
        pending table's entries; the thresholds its golden's (``ctl_build.thresh_header``)."""
        from examples.aoa_detect.golden import GoldenConfig
        from waveflow.hw.mem_stream import KernelTask

        if self.golden.cfg != GoldenConfig():
            raise ValueError(f"{self.name}: the threshold tables (ctl_build.thresh_header) are the default "
                             f"golden's; this controller's golden is configured otherwise")
        ports = ("s_notif", "m_state", "m_ajob", "m_djob", "s_ares", "s_dres", "m_result")
        return KernelTask("aoa_controller_task", "aoa_controller_task.h", ports,
                          template_args=(int(self.C), NPEND), framed=ports)

    def _notification(self, m):
        j, tx = int(m.channel), int(m.tx_id) % NPEND
        if tx in self.pend:
            raise RuntimeError(f"{self.name}: tx_id {int(m.tx_id)}'s entry ({tx}) is already pending -- "
                               f"{NPEND} notifications apart, more than the table holds")
        self.pend[tx] = (j, int(m.block), m.kind)
        rec = [Kind(int(m.kind)), j, int(m.block), self.env.now * self.clk.freq, None, False]
        self.job_log.append(rec)
        self._log_of[tx] = rec
        if m.kind == Kind.ARRIVAL:
            self.counts["searches"] += 1
            yield from self._send("m_ajob", ArrivalJob(tx_id=m.tx_id, channel=j, slot=m.slot, block=m.block))
        else:
            self.counts["checks"] += 1
            yield from self._send("m_djob", DepartureJob(tx_id=m.tx_id, channel=j, slot=m.slot, block=m.block,
                                                         ell=int(self.track[j]) & 0xFFFF))

    def _result(self, r):
        j, n, kind = self.pend.pop(int(r.tx_id) % NPEND)
        rec = self._log_of.pop(int(r.tx_id) % NPEND)
        rec[4], rec[5] = self.env.now * self.clk.freq, r.status == ReadStatus.LATE
        if r.status == ReadStatus.LATE:
            self.counts["late"] += 1
        elif kind == Kind.ARRIVAL:
            ell = int(r.ell)
            if int(r.p) >= self.tau_p[ell]:                       # a.4
                self.state[j], self.track[j] = ChState.ACTIVE, ell
                self.counts["detections"] += 1
                yield from self._send("m_result", ResultMsg(channel=j, block=n, kind=Kind.ARRIVAL, ell=ell,
                                                         p=int(r.p)))
        else:
            ell = int(self.track[j])
            if int(r.pb) < self.tau_pb[ell]:                      # b.2
                self.state[j], self.track[j] = ChState.ABSENT, -1
                self.counts["stops"] += 1
                yield from self._send("m_result", ResultMsg(channel=j, block=n, kind=Kind.DEPARTURE, ell=ell,
                                                         p=0))
        self.counts["answered"] += 1
        yield from self._send("m_state", StateMsg(tx_id=r.tx_id, channel=j, state=ChState(int(self.state[j]))))

    def _send(self, port: str, msg):
        self.trace_out[port].append(msg)
        yield from getattr(self, port).write(msg)


#: The links between the controller and its pools, as ``AoaSystem``'s: a job is never waited for (at
#: most ``n_cred`` outstanding), a result and a credit word each a burst.
POOL_LINK_DEPTH = 64
#: A unit's own job and result links (``AoaSystem``'s).
UNIT_LINK_DEPTH = 4


@dataclass
class ControllerDevice(FreeRunMod):
    """The controller's device (``arch.md``, *The DUT and its devices*): :class:`Controller` and the two
    pools' blocks -- a first-free ``StreamDispatch`` (one credit a unit) and a round-robin
    ``StreamArbiter`` whose ``m_sel`` returns the credit, each pool's -- one HLS top.  Its ports: the
    capture's (``s_notif``, ``m_state``), the results (``m_result``) and each unit's job and result
    (``m_ajob<u>`` / ``s_ares<u>``, ``m_djob<u>`` / ``s_dres<u>``).  A pool of one has no blocks: its
    unit is wired straight to the controller, as ``AoaSystem`` wires it.  A type a pool size
    (:func:`controller_device`).  The host's slave adaptor (thresholds, the result queue) is not built:
    the thresholds are constant tables and the results a stream (``arch.md``, *The testbench*)."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_ctl"
    endpoint_port_widths: ClassVar[bool] = True
    build_fields: ClassVar[tuple] = ("platform_dir",)

    C: int = 8
    n_cred: int = 16
    n_search: int = 2
    n_check: int = 2
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    platform_dir: object = None
    msg_cycles: float | None = None

    def __post_init__(self) -> None:
        from waveflow.hw.interface import StreamIF
        from waveflow.streams.arbiter import StreamArbiter
        from waveflow.streams.dispatch import StreamDispatch

        super().__post_init__()
        kw = dict(sim=self.sim, clk=self.clk)
        self.ctl = Controller(name=f"{self.name}_ctl", C=self.C, n_cred=self.n_cred, golden=self.golden,
                              msg_cycles=self.msg_cycles, **kw)
        self.add_comp(self.ctl)
        links = []
        self.pools = {}
        # The controller's own unwired ports first, in its endpoints' order (a pool of one leaves its job
        # and result ports to the boundary, named as a unit's), then each pool's blocks' ports.
        straight = {"m_ajob": self.n_search == 1, "s_ares": self.n_search == 1,
                    "m_djob": self.n_check == 1, "s_dres": self.n_check == 1}
        boundary = [nm + "0" if straight.get(nm) else nm
                    for nm in ("s_notif", "m_state", "m_ajob", "m_djob", "s_ares", "s_dres", "m_result")
                    if nm not in straight or straight[nm]]
        for nm, own in straight.items():
            if own:
                setattr(self, f"{nm}0", getattr(self.ctl, nm))
        for kind, n, m_job, s_res in (("search", self.n_search, self.ctl.m_ajob, self.ctl.s_ares),
                                      ("check", self.n_check, self.ctl.m_djob, self.ctl.s_dres)):
            if n < 1:
                raise ValueError(f"{self.name}: a pool of {n}")
            if n == 1:
                continue
            dsp = StreamDispatch(name=f"{self.name}_dsp_{kind}", n_out=n, bitwidth=MSG_BW, frame_bursts=1,
                                 credits=1, policy="first_free", platform_dir=self.platform_dir, **kw)
            arb = StreamArbiter(name=f"{self.name}_arb_{kind}", n_in=n, bitwidth=MSG_BW, frame_bursts=1,
                                policy="round_robin", platform_dir=self.platform_dir, **kw)
            if kind == "check" and self.n_search > 1:    # two pools' blocks of the same parameters:
                dsp.hls_instance = arb.hls_instance = 1   # each its own state
            self.add_comp(dsp)
            self.add_comp(arb)
            self.pools[kind] = (dsp, arb)
            links += [(f"job_{kind}", m_job, dsp.s_in), (f"res_{kind}", arb.m_out, s_res),
                      (f"free_{kind}", arb.m_sel, dsp.s_free)]
            tag = "a" if kind == "search" else "d"
            boundary += [f"m_{tag}job{u}" for u in range(n)] + [f"s_{tag}res{u}" for u in range(n)]
            for u in range(n):
                setattr(self, f"m_{tag}job{u}", dsp.m_out[u])
                setattr(self, f"s_{tag}res{u}", arb.s_in[u])
        for nm, m, s_ in links:
            link = StreamIF(name=f"{self.name}_{nm}_if", bitwidth=MSG_BW, framed=True,
                            depth=POOL_LINK_DEPTH, **kw)
            link.bind("master", m)
            link.bind("slave", s_)
            self.add_if(link)
        self.boundary = boundary
        self.s_notif, self.m_state, self.m_result = self.ctl.s_notif, self.ctl.m_state, self.ctl.m_result
        self.cmd_headers = ("notification.h", "state_msg.h", "arrival_job.h", "departure_job.h",
                            "arrival_result.h", "departure_result.h", "result_msg.h")
        self.extra_includes = ("streamutils_hls.h",)


_CTL_DEVICES: dict = {}


def controller_device(n_search: int = 2, n_check: int = 2, C: int = 8) -> type[ControllerDevice]:
    """The device type of a pool size (its top ``aoa_ctl_<s>s<c>c``) and channel count (``C = 12``, the
    three-sector site: ``aoa_ctl_c12_<s>s<c>c``; the body's channel table is ``C`` entries, its
    threshold tables the same)."""
    key = (int(n_search), int(n_check), int(C))
    if key not in _CTL_DEVICES:
        ns, nc, cc = key
        top = ("aoa_ctl_" if cc == 8 else f"aoa_ctl_c{cc}_") + f"{ns}s{nc}c"

        @dataclass
        class _Dev(ControllerDevice):
            cpp_kernel_name: ClassVar[str | None] = top
            n_search: int = ns
            n_check: int = nc
            C: int = cc

            def __post_init__(self) -> None:
                if (self.n_search, self.n_check, self.C) != key:
                    raise ValueError(f"{self.name}: {top} is built for (n_search, n_check, C) = {key}")
                super().__post_init__()

        _Dev.__name__ = _Dev.__qualname__ = f"ControllerDevice{'' if cc == 8 else f'C{cc}'}{ns}s{nc}c"
        _CTL_DEVICES[key] = _Dev
    return _CTL_DEVICES[key]


def controller_top_spec(n_search: int = 2, n_check: int = 2, platform_dir=None, C: int = 8):
    """The device's csynth top (``composite_top_spec``) on a fresh instance: the controller's task and
    each pool's dispatcher's and arbiter's, the links between them."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.simulation.simulation import Simulation

    cls = controller_device(n_search, n_check, C)
    dev = cls(name=cls.cpp_kernel_name, sim=Simulation(), platform_dir=platform_dir)
    return composite_top_spec(dev, width=MSG_BW)


__all__ = ["MSG_CYCLES", "MSG_CYCLES_C12", "NPEND", "RESULT_EXTRA_CYCLES", "RESULT_EXTRA_CYCLES_C12",
           "msg_cycles_of", "result_extra_of", "POOL_LINK_DEPTH", "UNIT_LINK_DEPTH", "Controller", "ControllerDevice",
           "controller_device", "controller_top_spec", "thresh_tables"]
