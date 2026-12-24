"""solver.py -- the solver ring as timed pysim, before any HLS body (architecture.md, *The sketch*).

One job is one averaged covariance ``R`` and its effective snapshot count; the ring returns its model -- up to
``k_max`` directions and powers -- by the N-OMP of ``golden.Nomp.run``, split into passes around a ring of
shared stages.  Several jobs are in the ring at once, each in a slot::

    s_job -> admit --R--> spec --R, RG--> detect --> newton --> update --> route --+--> m_out (done)
               ^  \\--R------------------------------^           ^   |            |
               |   \\--job, R---------------------------------------+  |  detect <-+ (another direction)
               +----------- credit (a slot freed) ----------------------+  newton <-+ (a refinement)

* **admit** takes a job when it holds a slot (credits: :data:`SLOTS` by default), and hands its ``R`` to
  the stages that keep it -- ``spec``, ``newton``, ``update`` -- each in its slot's store.
* **spec** forms ``R G``, ``R`` times the 16 x 128 grid of steering vectors, once a job, and hands ``R`` and
  ``RG`` to ``detect``.  In the build it is the library's ``SystolicEngine`` (``MUL``); here a kernel of its
  timing alone, ``spec_macs`` complex MACs a cycle, until the fixed-point formats are chosen.
* **detect**: the grid's GLRT statistic against the job's model, the argmax, the threshold
  (``Nomp.threshold(L_eff)``).  A direction found goes to ``newton``; none, the job is done.
* **newton**: Newton steps on one direction, against the model of the others.  The steering vector comes
  from two CORDIC rotations: in the build the library's ``SinCos``; here inside the stage's timing.
* **update**: the powers, the model, and the decision -- the schedule of ``golden.Nomp.run`` (a new
  direction, then ``refine`` rounds of refining each against the others) -- or done, at ``k_max``, when
  detection stops, or at the job's deadline (``LATE``).  A job done frees its slot.
* **route**: the library's ``StreamDemux``, by the pass's first field: back to ``detect``, back to
  ``newton``, or out.

Each stage computes with the golden's own steps (``Nomp._model``, ``_newton``, ``_x_and_power``), so a job's
model is the golden's on the same ``R`` exactly (``tests/examples/test_cov_nomp_solver.py``).  The data on the
links is ``complex64`` (two 32-bit floats an element); the models travel as 64-bit floats.

**The timing is a plan.**  No body exists, so each stage waits cycles from its body's structure: the work it
does (complex MACs, from the ring's algebra in architecture.md) over its MACs a cycle, plus a pipeline depth.
Every number is in :data:`SEEDS`, each marked assumed; the links move a word a cycle.  When the bodies exist,
each stage is calibrated in its own harness and these seeds are replaced.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from math import ceil
from typing import ClassVar

import numpy as np

from examples.cov_nomp import golden as g
from waveflow.hw.arrayutils import array
from waveflow.hw.clock import Clock
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import DataArray, DataList, EnumField, FloatField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF
from waveflow.streams import StreamDemux
from waveflow.utils.burst_io import StreamBurst

INCLUDE_DIR = "include"
CLOCK_HZ = 250e6
SLOT_CYCLES = 125_000                 #: 0.5 ms at 250 MHz
N = g.N                               #: 16 antennas
D = 128                               #: grid directions (golden.Params: 16 x 8)
K_HW = 4                              #: directions a model holds at most, in the hardware
SLOTS = 8                             #: jobs in the ring at once, by default
W_MSG = 64                            #: headers, passes, credits
W_R = 128                             #: R: two complex64 a word
W_RG = 256                            #: R and RG, spec -> detect: four a word

#: The timing plan's numbers, in cycles of the 250 MHz clock.  All assumed (no body exists): a stage's
#: cycles are its complex MACs over its MACs a cycle plus a depth; the MAC counts are the ring's algebra.
SEEDS = {
    "spec.depth": 40,           # assumed: the array's fill and drain
    "detect.depth": 60,         # assumed: the statistic's divide and log, the argmax
    "detect.grid_ii": 1,        # assumed: a grid point's statistic a cycle once its terms are in
    "newton.depth": 60,         # assumed: a step's chain -- CORDIC, the MAC tree, the 2 x 2 solve
    "update.depth": 40,         # assumed: a power's divide, the k x k update
    "update.decide": 4,         # assumed: the decision and the pass's header
    "admit.decide": 2,          # assumed
}


def spec_macs_job() -> int:
    """R G (16 x 16 by 16 x 128)."""
    return N * N * D


def detect_macs(k: int) -> int:
    """The grid's statistic against a model of k directions, by the low-rank corrections: per grid point
    the inner products with the model's k vectors in two quadratic forms, and the model's own k x 16 terms."""
    return D * (2 * N * k + 4) + N * N * k


def newton_macs(k_others: int) -> int:
    """A Newton step: R a and its two derivatives (3 x 16 x 16), the others' corrections, the steering."""
    return 3 * N * N + 6 * N * k_others + 4 * N


def power_macs(k_others: int) -> int:
    """A direction's power against the others: a^H R a and a^H W a with the corrections."""
    return N * N + 4 * N * k_others


# ---------------------------------------------------------------------------
# 1. Schemas
# ---------------------------------------------------------------------------

U8 = IntField.specialize(bitwidth=8, signed=False, include_dir=INCLUDE_DIR)
U16 = IntField.specialize(bitwidth=16, signed=False, include_dir=INCLUDE_DIR)
U32 = IntField.specialize(bitwidth=32, signed=False, include_dir=INCLUDE_DIR)
F32 = FloatField.specialize(bitwidth=32, include_dir=INCLUDE_DIR)
F64 = FloatField.specialize(bitwidth=64, include_dir=INCLUDE_DIR)
CF32 = ComplexField.specialize(F32)
DirArray = DataArray.specialize(F64, max_shape=(K_HW,))


class Route(IntEnum):
    DETECT = 0
    NEWTON = 1
    DONE = 2


class Kind(IntEnum):
    """What a pass carries."""
    START = 0         # a new job's first detection
    NEW = 1           # newton: a new direction, from the grid point
    REFINE = 2        # newton: direction q against the others
    STOP = 3          # detection found nothing: the job is done
    RESULT = 4        # the finished model


class Code(IntEnum):
    OK = 0
    LATE = 2


RouteField = EnumField.specialize(enum_type=Route)
KindField = EnumField.specialize(enum_type=Kind)
CodeField = EnumField.specialize(enum_type=Code)


class JobHdr(DataList):
    """A job on ``s_job``; its ``R`` follows, 256 complex64, row major."""
    elements = {
        "tx_id":    {"schema": U16, "description": "the job's id, echoed in its result"},
        "l_eff":    {"schema": U32, "description": "effective snapshots behind R (sets the threshold)"},
        "k_max":    {"schema": U8,  "description": "directions at most, 1 to 4"},
        "niter":    {"schema": U8,  "description": "Newton steps, a new direction"},
        "refine":   {"schema": U8,  "description": "refinement rounds after each new direction"},
        "deadline": {"schema": U32, "description": "the cycle by which it must be done; 0 none"},
    }


class SlotHdr(DataList):
    """admit -> the stages that keep R: the job in its slot; its R follows."""
    elements = {
        "slot":     {"schema": U8,  "description": "the slot"},
        "tx_id":    {"schema": U16, "description": "the job"},
        "l_eff":    {"schema": U32, "description": "as the job's"},
        "k_max":    {"schema": U8,  "description": "as the job's"},
        "niter":    {"schema": U8,  "description": "as the job's"},
        "refine":   {"schema": U8,  "description": "as the job's"},
        "deadline": {"schema": U32, "description": "as the job's"},
    }


class Pass(DataList):
    """One trip of a job round the ring: where it goes next (the first field, ``route`` reads it), what it
    is, and the job's model."""
    elements = {
        "route":  {"schema": RouteField, "description": "route's output: detect, newton, or out"},
        "kind":   {"schema": KindField,  "description": "what the pass is"},
        "slot":   {"schema": U8,  "description": "the job's slot"},
        "tx_id":  {"schema": U16, "description": "the job"},
        "q":      {"schema": U8,  "description": "the direction refined (== k for a new one)"},
        "steps":  {"schema": U8,  "description": "Newton steps to take"},
        "k":      {"schema": U8,  "description": "directions in the model"},
        "code":   {"schema": CodeField, "description": "with RESULT: OK or LATE"},
        "passes": {"schema": U16, "description": "trips so far"},
        "nsteps": {"schema": U16, "description": "Newton steps so far"},
        "du":     {"schema": F64, "description": "the direction q's u (from the grid, or refined)"},
        "dv":     {"schema": F64, "description": "and v"},
        "u":      {"schema": DirArray, "description": "the model's directions, u"},
        "v":      {"schema": DirArray, "description": "and v"},
        "p":      {"schema": DirArray, "description": "and their powers"},
    }


class Crd(DataList):
    """update -> admit: a slot is free."""
    elements = {"slot": {"schema": U8, "description": "the slot freed"}}


SCHEMA_CLASSES = [RouteField, KindField, CodeField, JobHdr, SlotHdr, Pass, Crd]


def _arr(x) -> np.ndarray:
    out = np.zeros(K_HW)
    out[:len(x)] = x
    return out


def _model_of(ps: Pass):
    k = int(ps.k)
    def a(x):
        return np.asarray(getattr(x, "val", x), dtype=float)[:k]
    return a(ps.u), a(ps.v), a(ps.p)


# ---------------------------------------------------------------------------
# 2. The stages
# ---------------------------------------------------------------------------

def _ep(cls, owner, name: str, bw: int):
    ep = cls(name=f"{owner.name}_{name}", sim=owner.sim, bitwidth=bw)
    setattr(owner, name, ep)
    owner.add_endpoint(ep)
    return ep


class _Stage(FreeRunMod):
    #: Cycles spent computing (the plan's waits), for the sweep's utilization: links and stalls not counted.
    busy: float = 0.0

    def _wait(self, cycles: float):
        self.busy += cycles
        if cycles > 0:
            yield self.env.timeout(cycles * self.clk.period)

    def _read_r(self, ep, bw=W_R):
        hdr = yield from ep.get_schema(SlotHdr)
        r = yield from ep.get_array(CF32, N * N)
        return hdr, np.asarray(r.val, dtype=np.complex64).astype(complex).reshape(N, N)


@dataclass
class Admit(_Stage):
    """Takes a job when a slot is free; its R to ``spec``, ``newton`` and ``update``, in that order.  Jobs
    not yet admitted wait in memory (the command ring), so the source is never held back."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    slots: int = SLOTS

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_job", W_R)
        _ep(FramedStreamIFSlave, self, "s_crd", W_MSG)
        for name in ("m_spec", "m_newton", "m_update"):
            _ep(FramedStreamIFMaster, self, name, W_R)
        self.free = list(range(self.slots))
        self.queue: list = []
        self.admitted = 0

    def run_iter(self):
        """A job waiting and a slot free: admit it.  Otherwise take what comes -- a credit, or a job, which
        waits in :attr:`queue` (the command ring in memory: the driver is never held back)."""
        if not (self.queue and self.free):
            i = yield from self.wait_any(self.s_crd, self.s_job)
            if i == 0:
                crd = yield from self.s_crd.get_schema(Crd)
                self.free.append(int(crd.slot))
            else:
                job = yield from self.s_job.get_schema(JobHdr)
                r = yield from self.s_job.get_array(CF32, N * N)
                self.queue.append((job, r))
            return
        job, r = self.queue.pop(0)
        slot = self.free.pop(0)
        self.admitted += 1
        hdr = SlotHdr(slot=slot, tx_id=job.tx_id, l_eff=job.l_eff, k_max=job.k_max, niter=job.niter,
                      refine=job.refine, deadline=job.deadline)
        yield from self._wait(SEEDS["admit.decide"])
        for ep in (self.m_spec, self.m_newton, self.m_update):
            yield from ep.write(hdr)
            yield from ep.write_array(CF32, N * N, r)


@dataclass
class Spec(_Stage):
    """R G, once a job: ``spec_macs`` complex MACs a cycle.  Hands R and RG to ``detect``."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    spec_macs: int = 64

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_in", W_R)
        _ep(FramedStreamIFMaster, self, "m_out", W_RG)
        self.G = g.Nomp().G                                       # (D, 16), rows the steering vectors

    def run_iter(self):
        hdr, R = yield from self._read_r(self.s_in)
        yield from self._wait(ceil(spec_macs_job() / self.spec_macs) + SEEDS["spec.depth"])
        RG = R @ self.G.T                                         # (16, D)
        yield from self.m_out.write(hdr)
        yield from self.m_out.write_array(CF32, N * N, array(CF32, R.astype(np.complex64).ravel()))
        yield from self.m_out.write_array(CF32, N * D, array(CF32, RG.astype(np.complex64).ravel()))


@dataclass
class Detect(_Stage):
    """Keeps each slot's R and RG.  Per pass: the grid's statistic against the model, the argmax, the
    threshold; a direction found to ``newton`` (its ``steps`` the job's ``niter``, set by ``update``), none the
    job done (through ``newton``, to ``update``)."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    detect_macs: int = 16

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_spec", W_RG)
        _ep(FramedStreamIFSlave, self, "s_pass", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_out", W_MSG)
        self.nomp = g.Nomp()
        self.store: dict[int, tuple] = {}

    def _take_spec(self):
        hdr = yield from self.s_spec.get_schema(SlotHdr)
        r = yield from self.s_spec.get_array(CF32, N * N)
        yield from self.s_spec.get_array(CF32, N * D)              # RG: held in the slot (the body's use)
        R = np.asarray(r.val, dtype=np.complex64).astype(complex).reshape(N, N)
        self.store[int(hdr.slot)] = (int(hdr.tx_id), int(hdr.l_eff), R)

    def run_iter(self):
        i = yield from self.wait_any(self.s_pass, self.s_spec)
        if i == 1:
            yield from self._take_spec()
            return
        ps = yield from self.s_pass.get_schema(Pass)
        slot = int(ps.slot)
        while slot not in self.store or self.store[slot][0] != int(ps.tx_id):
            yield from self._take_spec()                           # its spectrum is still on its way
        _tx, L, R = self.store[slot]
        u, v, p = _model_of(ps)
        W, M = self.nomp._model(R, g.steer(u, v).reshape(-1, N), p, g.Work())
        num = np.real(np.einsum("di,ij,dj->d", self.nomp.G.conj(), M, self.nomp.G))
        den = np.real(np.einsum("di,ij,dj->d", self.nomp.G.conj(), W, self.nomp.G))
        x = num / den
        J = L * (np.maximum(x, 1) - 1 - np.log(np.maximum(x, 1)))
        j = int(np.argmax(J))
        yield from self._wait(ceil(detect_macs(len(u)) / self.detect_macs) + D * SEEDS["detect.grid_ii"]
                              + SEEDS["detect.depth"])
        if J[j] < self.nomp.threshold(L):
            ps.kind = Kind.STOP
        else:
            ps.kind, ps.q, ps.du, ps.dv = Kind.NEW, len(u), float(self.nomp.gu[j]), float(self.nomp.gv[j])
        yield from self.m_out.write(ps)


@dataclass
class Newton(_Stage):
    """Keeps each slot's R.  Per pass: ``steps`` Newton steps on direction q against the model of the
    others (``Nomp._newton``); a STOP passes through."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    newton_macs: int = 16

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_r", W_R)
        _ep(FramedStreamIFSlave, self, "s_det", W_MSG)
        _ep(FramedStreamIFSlave, self, "s_fb", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_out", W_MSG)
        self.nomp = g.Nomp()
        self.store: dict[int, tuple] = {}

    def _take_r(self):
        hdr, R = yield from self._read_r(self.s_r)
        self.store[int(hdr.slot)] = (int(hdr.tx_id), R)

    def run_iter(self):
        i = yield from self.wait_any(self.s_fb, self.s_det, self.s_r)     # refinements first
        if i == 2:
            yield from self._take_r()
            return
        ps = yield from (self.s_fb, self.s_det)[i].get_schema(Pass)
        if ps.kind == Kind.STOP:
            yield from self.m_out.write(ps)
            return
        slot = int(ps.slot)
        while slot not in self.store or self.store[slot][0] != int(ps.tx_id):
            yield from self._take_r()
        R = self.store[slot][1]
        u, v, p = _model_of(ps)
        q = int(ps.q)
        others = [t for t in range(len(u)) if t != q]
        W, M = self.nomp._model(R, g.steer(u[others], v[others]).reshape(-1, N), p[others], g.Work())
        w = g.Work()
        ps.du, ps.dv = self.nomp._newton(float(ps.du), float(ps.dv), W, M, int(ps.steps), w)
        ps.nsteps = int(ps.nsteps) + w.newton_steps
        yield from self._wait(w.newton_steps * (ceil(newton_macs(len(others)) / self.newton_macs)
                                                + SEEDS["newton.depth"]))
        yield from self.m_out.write(ps)


@dataclass
class _Job:
    tx_id: int
    L: int
    R: np.ndarray
    k_max: int
    niter: int
    refine: int
    deadline: int
    us: list = field(default_factory=list)
    vs: list = field(default_factory=list)
    ps: list = field(default_factory=list)
    r: int = 0
    q: int = 0


@dataclass
class Update(_Stage):
    """Keeps each slot's R and the job's schedule.  Per pass: the powers, the model, the decision -- the
    schedule of ``Nomp.run`` -- or done (OK, or LATE past the deadline), freeing the slot.  Takes a returning
    pass before a new job."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    update_macs: int = 16
    refine_newton: int = 2

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_pass", W_MSG)
        _ep(FramedStreamIFSlave, self, "s_job", W_R)
        _ep(FramedStreamIFMaster, self, "m_out", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_crd", W_MSG)
        self.nomp = g.Nomp()
        self.jobs: dict[int, _Job] = {}
        #: Each job done: (tx_id, cycle, code, passes, Newton steps, (u, v, p)) -- the run's own log, read by
        #: the sweep (the result itself is on ``m_out``).
        self.done_log: list[tuple] = []

    def _power(self, jb: _Job, q: int) -> float:
        others = [t for t in range(len(jb.us)) if t != q]
        us, vs, ps = np.array(jb.us), np.array(jb.vs), np.array(jb.ps)
        W, M = self.nomp._model(jb.R, g.steer(us[others], vs[others]).reshape(-1, N), ps[others], g.Work())
        _, pw = self.nomp._x_and_power(g.steer(jb.us[q], jb.vs[q]), W, M)
        jb.ps[q] = max(pw, 0.0)
        return ceil(power_macs(len(others)) / self.update_macs) + SEEDS["update.depth"]

    def _pass(self, ps: Pass, jb: _Job, route: Route, kind: Kind, q: int = 0, steps: int = 0):
        ps.route, ps.kind, ps.q, ps.steps, ps.k = route, kind, q, steps, len(jb.us)
        ps.u, ps.v, ps.p = _arr(jb.us), _arr(jb.vs), _arr(jb.ps)
        if kind == Kind.REFINE:
            ps.du, ps.dv = jb.us[q], jb.vs[q]
        ps.passes = int(ps.passes) + 1

    def _advance(self, ps: Pass, jb: _Job):
        """The schedule from (r, q): the next pass, or the result.  Powers needing no Newton step are done
        here, in this firing."""
        cycles = SEEDS["update.decide"]
        if jb.deadline and self.env.now / self.clk.period > jb.deadline:
            return cycles, Code.LATE
        while True:
            k = len(jb.us)
            if jb.q < k:
                if jb.r > 0 or jb.q < k - 1:
                    self._pass(ps, jb, Route.NEWTON, Kind.REFINE, jb.q, self.refine_newton)
                    return cycles, None
                cycles += self._power(jb, jb.q)
                jb.q += 1
                continue
            jb.r, jb.q = jb.r + 1, 0
            if jb.r > jb.refine:
                if k < jb.k_max:
                    self._pass(ps, jb, Route.DETECT, Kind.START, steps=jb.niter)
                    return cycles, None
                return cycles, Code.OK

    def run_iter(self):
        i = yield from self.wait_any(self.s_pass, self.s_job)
        if i == 1:
            hdr, R = yield from self._read_r(self.s_job)
            jb = _Job(int(hdr.tx_id), int(hdr.l_eff), R, int(hdr.k_max), int(hdr.niter), int(hdr.refine),
                      int(hdr.deadline))
            self.jobs[int(hdr.slot)] = jb
            ps = Pass(route=Route.DETECT, kind=Kind.START, slot=hdr.slot, tx_id=hdr.tx_id, q=0, steps=jb.niter, k=0,
                      code=Code.OK, passes=1, nsteps=0, du=0.0, dv=0.0, u=_arr([]), v=_arr([]), p=_arr([]))
            yield from self._wait(SEEDS["update.decide"])
            yield from self.m_out.write(ps)
            return
        ps = yield from self.s_pass.get_schema(Pass)
        slot = int(ps.slot)
        jb = self.jobs[slot]
        cycles, done = SEEDS["update.decide"], None
        if ps.kind == Kind.STOP:
            done = Code.OK
        elif ps.kind == Kind.NEW:
            jb.us.append(float(ps.du))
            jb.vs.append(float(ps.dv))
            jb.ps.append(0.0)
            jb.r, jb.q = 0, 0
            cycles, done = self._advance(ps, jb)
        else:                                                      # REFINE returned
            jb.us[int(ps.q)], jb.vs[int(ps.q)] = float(ps.du), float(ps.dv)
            cycles = self._power(jb, int(ps.q))
            jb.q += 1
            c, done = self._advance(ps, jb)
            cycles += c
        yield from self._wait(cycles)
        if done is not None:
            self._pass(ps, jb, Route.DONE, Kind.RESULT)
            ps.code = done
            del self.jobs[slot]
            self.done_log.append((jb.tx_id, self.env.now / self.clk.period, done, int(ps.passes), int(ps.nsteps),
                                  (np.array(jb.us), np.array(jb.vs), np.array(jb.ps))))
            yield from self.m_out.write(ps)
            yield from self.m_crd.write(Crd(slot=slot))
            return
        yield from self.m_out.write(ps)


# ---------------------------------------------------------------------------
# 3. The ring
# ---------------------------------------------------------------------------

def _depths(slots: int) -> dict[str, int]:
    """Link depths, in words.  A job has at most one pass in the ring, so a pass link holds every slot's;
    a data link holds two jobs' (the stage drains it whenever it waits)."""
    p = Pass.nwords_per_inst(W_MSG)
    r = SlotHdr.nwords_per_inst(W_R) + N * N // 2
    rg = SlotHdr.nwords_per_inst(W_RG) + (N * N + N * D) // 4
    return {"spec_in": 2 * r, "newton_r": slots * r, "update_job": slots * r, "spec_out": 2 * rg,
            "det_newton": slots * p, "newton_update": slots * p, "update_route": slots * p,
            "route_det": slots * p, "route_newton": slots * p, "crd": slots + 1}


@dataclass
class SolverRing(FreeRunMod):
    """The ring: ``s_job`` in (``JobHdr`` then R), ``m_out`` out (a ``Pass`` of kind RESULT a job)."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    slots: int = SLOTS
    spec_macs: int = 64
    detect_macs: int = 16
    newton_macs: int = 16
    update_macs: int = 16
    #: Jobs the harness drives: ``(release cycle, JobHdr, R)``.
    stim: list = field(default_factory=list)
    build_fields: ClassVar[tuple[str, ...]] = ("slots", "spec_macs", "detect_macs", "newton_macs", "update_macs",
                                               "stim")

    def __post_init__(self) -> None:
        super().__post_init__()
        n, sim, clk = self.name, self.sim, self.clk
        self.admit = Admit(name=f"{n}_admit", sim=sim, clk=clk, slots=self.slots)
        self.spec = Spec(name=f"{n}_spec", sim=sim, clk=clk, spec_macs=self.spec_macs)
        self.detect = Detect(name=f"{n}_detect", sim=sim, clk=clk, detect_macs=self.detect_macs)
        self.newton = Newton(name=f"{n}_newton", sim=sim, clk=clk, newton_macs=self.newton_macs)
        self.update = Update(name=f"{n}_update", sim=sim, clk=clk, update_macs=self.update_macs)
        self.route = StreamDemux(name=f"{n}_route", sim=sim, clk=clk, n_out=3, bitwidth=W_MSG, frame_bursts=1,
                                 route="header", sel_lsb=0, sel_bits=2)
        for c in (self.admit, self.spec, self.detect, self.newton, self.update, self.route):
            self.add_comp(c)
        dp = _depths(self.slots)

        def link(name, master, slave, bw):
            iface = StreamIF(name=f"{n}_{name}_if", sim=sim, clk=clk, bitwidth=bw, framed=True, depth=dp[name])
            iface.bind("master", master)
            iface.bind("slave", slave)
            self.add_if(iface)

        link("spec_in", self.admit.m_spec, self.spec.s_in, W_R)
        link("newton_r", self.admit.m_newton, self.newton.s_r, W_R)
        link("update_job", self.admit.m_update, self.update.s_job, W_R)
        link("spec_out", self.spec.m_out, self.detect.s_spec, W_RG)
        link("det_newton", self.detect.m_out, self.newton.s_det, W_MSG)
        link("newton_update", self.newton.m_out, self.update.s_pass, W_MSG)
        link("update_route", self.update.m_out, self.route.s_in, W_MSG)
        link("route_det", self.route.m_out_0, self.detect.s_pass, W_MSG)
        link("route_newton", self.route.m_out_1, self.newton.s_fb, W_MSG)
        link("crd", self.update.m_crd, self.admit.s_crd, W_MSG)
        self.s_job, self.m_out = self.admit.s_job, self.route.m_out_2
        self.boundary = ["s_job", "m_out"]

    def workload(self, kind: str = "test") -> dict:
        """The jobs, each released at its cycle: a header burst, then R (the driver idles between jobs)."""
        bursts, t = [], 0
        for rel, hdr, R in self.stim:
            gap = max(0, int(rel) - t)
            h = np.asarray(hdr.serialize(word_bw=W_R), dtype=np.uint64).reshape(JobHdr.nwords_per_inst(W_R), -1)
            r = _r_words(R)
            bursts += [StreamBurst(h, True, gap_before=gap), StreamBurst(r, True)]
            t = max(t, int(rel)) + h.shape[0] + r.shape[0]
        return {"s_job": bursts}


def _r_words(R: np.ndarray) -> np.ndarray:
    from waveflow.hw.arrayutils import write_array
    return np.asarray(write_array(np.asarray(R, np.complex64).ravel(), elem_type=CF32, word_bw=W_R),
                      dtype=np.uint64).reshape(-1, W_R // 64)
