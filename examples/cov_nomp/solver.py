"""solver.py -- the solver ring as timed pysim, before any HLS body (architecture.md, *The sketch*).

One job is one averaged covariance ``R`` and its effective snapshot count; the ring returns its model -- up to
``k_max`` directions and powers -- by the N-OMP of ``golden.Nomp.run``, split into passes around a ring of
shared stages.  Several jobs are in the ring at once, each in a slot::

    s_job -> inbox -> [jobs] -> admit -> bcast -+-> newton_load -> [R]           (each stage's store: a slot a job)
                             +-> update_load -> [R]
                             +-> spec --R, RG--> detect_load -> [R, RG]
                                      --START--> detect --> newton --> update --> route -+-> m_out (done)
               ^                                   ^          ^                         | detect (again)
               +------------- credit --------------|----------|-------------------------+ newton (refine)

* **admit** takes a job when it holds a slot (credits: :data:`SLOTS` by default) and writes its ``R`` once,
  to the library's ``StreamBroadcast``; a **loader** beside each stage that keeps it writes it into the
  stage's slot store as it comes, so a stage computes while the next job's data streams in.
* **spec** forms ``R G``, ``R`` times the 16 x 128 grid of steering vectors, once a job, and hands ``R`` and
  ``RG`` to ``detect``, then the job's first pass -- so a pass never reaches a stage before its data.  In the build it is the library's ``SystolicEngine`` (``MUL``); here a kernel of its
  timing alone, ``spec_macs`` complex MACs a cycle, until the fixed-point formats are chosen.
* **detect** (pipelined over ``detect_contexts`` passes): the grid's GLRT statistic against the job's model, the argmax, the threshold
  (``Nomp.threshold(L_eff)``).  A direction found goes to ``newton``; none, the job is done.
* **newton** (pipelined over ``newton_contexts`` passes, a step of each in flight): Newton steps on one
  direction, against the model of the others.  The steering vector comes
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

from examples.cov_nomp.bench import golden as g
from waveflow.hw.arrayutils import array
from waveflow.hw.clock import Clock
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import DataArray, DataList, EnumField, FloatField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF
from waveflow.streams import StreamBroadcast, StreamDemux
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


def others_macs(k_others: int) -> int:
    """The model of the others, once a pass: their k steering vectors against R and the k x k Woodbury
    core (W and M are never formed; the steps use these terms)."""
    return N * N * k_others + 2 * N * k_others * k_others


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


class SlotStore:
    """A stage's per-slot store: written by its loader as a job's data arrives, read by the stage when the
    job's pass comes.  In the build a BRAM the two tasks share (a write port and a read port, a valid flag a
    slot); here a dict and an event the loader fires, so the stage waits only if a pass beats its data."""

    def __init__(self, env):
        self.env, self.slots, self._ev = env, {}, env.event()

    def put(self, slot: int, value) -> None:
        self.slots[slot] = value
        ev, self._ev = self._ev, self.env.event()
        ev.succeed()

    def get(self, slot: int, tx_id: int):
        """The slot's data for job *tx_id*, waiting for it if it is still being loaded."""
        while slot not in self.slots or self.slots[slot][0] != tx_id:
            yield self._ev
        return self.slots[slot]


@dataclass
class Loader(_Stage):
    """The task beside a stage that keeps a job's data: reads ``SlotHdr``, R (and with ``rg``, R G) off its
    link as they come and writes them into the stage's :class:`SlotStore`, so the stage computes while the
    next job's data streams in."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    bitwidth: int = W_R
    rg: bool = False
    store: object = None

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_in", self.bitwidth)

    def run_iter(self):
        hdr = yield from self.s_in.get_schema(SlotHdr)
        r = yield from self.s_in.get_array(CF32, N * N)
        if self.rg:
            yield from self.s_in.get_array(CF32, N * D)            # R G: kept for the corrections
        R = np.asarray(r.val, dtype=np.complex64).astype(complex).reshape(N, N)
        self.store.put(int(hdr.slot), (int(hdr.tx_id), hdr, R))


class JobQueue:
    """The jobs written but not yet admitted: the command ring in memory.  Written by :class:`Inbox`, taken by
    :class:`Admit`; a list and an event in pysim, so the source -- the host -- is never held back."""

    def __init__(self, env):
        self.env, self.items, self._ev = env, [], env.event()

    def put(self, item) -> None:
        self.items.append(item)
        ev, self._ev = self._ev, self.env.event()
        ev.succeed()

    def wait(self):
        yield self._ev


@dataclass
class Inbox(_Stage):
    """Takes each job as the source writes it, into the :class:`JobQueue` (memory)."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    bitwidth: int = W_R
    queue: object = None

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_job", self.bitwidth)

    def run_iter(self):
        job = yield from self.s_job.get_schema(JobHdr)
        r = yield from self.s_job.get_array(CF32, N * N)
        self.queue.put((job, r))


@dataclass
class Admit(_Stage):
    """Takes a job from memory (the :class:`JobQueue`) when a slot is free, and writes its ``R`` once, to a
    ``StreamBroadcast`` that gives it to ``newton``'s and ``update``'s loaders and to ``spec``."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    slots: int = SLOTS
    bitwidth: int = W_R
    queue: object = None

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_crd", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_out", self.bitwidth)
        self.free = list(range(self.slots))
        self.admitted = 0

    def run_iter(self):
        while (crd := (yield from self.s_crd.get_schema_nb(Crd))) is not None:
            self.free.append(int(crd.slot))
        if not self.free:
            crd = yield from self.s_crd.get_schema(Crd)
            self.free.append(int(crd.slot))
            return
        if not self.queue.items:
            yield from self.queue.wait()
            return
        job, r = self.queue.items.pop(0)
        slot = self.free.pop(0)
        self.admitted += 1
        hdr = SlotHdr(slot=slot, tx_id=job.tx_id, l_eff=job.l_eff, k_max=job.k_max, niter=job.niter,
                      refine=job.refine, deadline=job.deadline)
        yield from self._wait(SEEDS["admit.decide"])
        yield from self.m_out.write(hdr)                           # to the broadcast: newton's and update's
        yield from self.m_out.write_array(CF32, N * N, r)          # loaders, and spec


@dataclass
class Spec(_Stage):
    """R G, once a job: ``spec_macs`` complex MACs a cycle.  Hands R and RG to ``detect``'s loader, then the
    job's first pass (START) to ``detect``."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    spec_macs: int = 64

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_in", W_R)
        _ep(FramedStreamIFMaster, self, "m_out", W_RG)
        _ep(FramedStreamIFMaster, self, "m_new", W_MSG)
        self.G = g.Nomp().G                                       # (D, 16), rows the steering vectors

    def run_iter(self):
        hdr, R = yield from self._read_r(self.s_in)
        yield from self._wait(ceil(spec_macs_job() / self.spec_macs) + SEEDS["spec.depth"])
        RG = R @ self.G.T                                         # (16, D)
        yield from self.m_out.write(hdr)
        yield from self.m_out.write_array(CF32, N * N, array(CF32, R.astype(np.complex64).ravel()))
        yield from self.m_out.write_array(CF32, N * D, array(CF32, RG.astype(np.complex64).ravel()))
        yield from self.m_new.write(Pass(route=Route.DETECT, kind=Kind.START, slot=hdr.slot, tx_id=hdr.tx_id, q=0,
                                         steps=hdr.niter, k=0, code=Code.OK, passes=1, nsteps=0, du=0.0, dv=0.0,
                                         u=_arr([]), v=_arr([]), p=_arr([])))


@dataclass
class _Ctx:
    """A pass in a pipelined stage: what it carries, and when its work in flight is done."""
    ps: Pass
    ready_at: float = 0.0             # the cycle its last issued operation's result is out
    left: int = 0                     # operations still to issue
    state: object = None              # the stage's own working state for it


class _Pipelined(_Stage):
    """A stage pipelined over several passes at once: up to ``contexts`` passes in it, each issuing one
    operation at a time -- the operation holds the stage's MACs for its issue cycles, and its result is out
    a pipeline depth after.  One pass's operations follow each other (each needs the last's result); other
    passes' fill the gap.  ``contexts`` = 1 is a stage that takes one pass at a time.

    A subclass gives its inputs (``_inputs``: (endpoint, read) pairs in priority order), how a pass starts
    (``_start``: the context, its first operation's cycles, or ``None`` to send it straight on), how an
    operation runs (``_op``: its issue cycles, and whether the pass is done after it), and ``m_out``."""
    contexts: int = 1

    def _pipe_init(self) -> None:
        self.ctx: list[_Ctx] = []
        self.issue_free = 0.0         # the cycle the MACs are free
        self.issued = 0
        self.max_ctx = 0

    def _now(self) -> float:
        return self.env.now / self.clk.period

    def _issue(self, c: _Ctx, cycles: float, depth: float) -> None:
        start = max(self._now(), self.issue_free)
        self.issue_free = start + cycles
        c.ready_at = self.issue_free + depth
        self.busy += cycles
        self.issued += 1

    def run_iter(self):
        now = self._now()
        # 1. a pass whose last operation is out, with nothing left: on
        for c in self.ctx:
            if c.left == 0 and c.ready_at <= now + 1e-9:
                self.ctx.remove(c)
                yield from self.m_out.write(c.ps)
                return
        # 2. the MACs free and a pass ready for its next operation: issue it (oldest first)
        if self.issue_free <= now + 1e-9:
            ready = [c for c in self.ctx if c.left > 0 and c.ready_at <= now + 1e-9]
            if ready:
                c = min(ready, key=lambda c: (int(c.ps.tx_id), c.ready_at))      # the oldest job first
                cycles, done = self._op(c)
                self._issue(c, cycles, self.depth())
                c.left = 0 if done else c.left - 1
                return
        # 3. room for another pass: take one
        ins = [ep for ep, _ in self._inputs()]
        if len(self.ctx) < self.contexts:
            i = yield from self.wait_any(*ins, timeout=0)
            if i >= 0:
                yield from self._take(i)
                return
        # 4. nothing to do now: wait for the next result due, the MACs, or (with room) an input
        due = [c.ready_at for c in self.ctx if c.ready_at > now + 1e-9]
        if any(c.left > 0 and c.ready_at <= now + 1e-9 for c in self.ctx):
            due.append(self.issue_free)
        t = min(due) - now if due else None
        if len(self.ctx) < self.contexts:
            i = yield from self.wait_any(*ins, timeout=None if t is None else t * self.clk.period)
            if i >= 0:
                yield from self._take(i)
        elif t is not None:
            yield self.env.timeout(t * self.clk.period)
        else:
            i = yield from self.wait_any(*ins)                 # only data inputs can wake it (R, spectra)

    def _take(self, i: int):
        ep, read = self._inputs()[i]
        out = yield from read(ep)
        if out is None:
            return                                             # data for a slot, kept
        c, cycles = out
        if cycles is None:                                     # straight on (a STOP)
            yield from self.m_out.write(c.ps)
            return
        self._issue(c, cycles, 0)                              # its setup: the MACs, no depth to wait
        self.ctx.append(c)
        self.max_ctx = max(self.max_ctx, len(self.ctx))


@dataclass
class Detect(_Pipelined):
    store: object = None
    """Keeps each slot's R and RG.  Per pass, one operation: the grid's statistic against the model, the
    argmax, the threshold; a direction found to ``newton`` (its ``steps`` the job's ``niter``, set by
    ``update``), none the job done (through ``newton``, to ``update``).  Pipelined over ``contexts`` passes:
    the next pass's statistic starts while this one's argmax and threshold finish."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    detect_macs: int = 16
    contexts: int = 1

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_new", W_MSG)
        _ep(FramedStreamIFSlave, self, "s_pass", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_out", W_MSG)
        self.nomp = g.Nomp()
        self._pipe_init()

    def depth(self) -> float:
        return SEEDS["detect.depth"]

    def _inputs(self):
        """Returning passes before new jobs."""
        return [(self.s_pass, self._read_pass), (self.s_new, self._read_pass)]

    def _read_pass(self, ep):
        ps = yield from ep.get_schema(Pass)
        c = _Ctx(ps, left=1)
        _tx, hdr, R = yield from self.store.get(int(ps.slot), int(ps.tx_id))
        c.state = (int(hdr.l_eff), R)
        return c, 0

    def _op(self, c: _Ctx):
        ps = c.ps
        L, R = c.state
        u, v, p = _model_of(ps)
        W, M = self.nomp._model(R, g.steer(u, v).reshape(-1, N), p, g.Work())
        num = np.real(np.einsum("di,ij,dj->d", self.nomp.G.conj(), M, self.nomp.G))
        den = np.real(np.einsum("di,ij,dj->d", self.nomp.G.conj(), W, self.nomp.G))
        x = num / den
        J = L * (np.maximum(x, 1) - 1 - np.log(np.maximum(x, 1)))
        j = int(np.argmax(J))
        if J[j] < self.nomp.threshold(L):
            ps.kind = Kind.STOP
        else:
            ps.kind, ps.q, ps.du, ps.dv = Kind.NEW, len(u), float(self.nomp.gu[j]), float(self.nomp.gv[j])
        return ceil(detect_macs(len(u)) / self.detect_macs) + D * SEEDS["detect.grid_ii"], True


@dataclass
class Newton(_Pipelined):
    store: object = None
    """Keeps each slot's R.  Per pass: the model of the others (the Woodbury terms), then up to ``steps``
    Newton steps on direction q (``Nomp._newton_step``), stopping at ``tol``; a STOP passes through.
    Pipelined over ``contexts`` passes: one step of each in flight."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    newton_macs: int = 16
    contexts: int = 1

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_det", W_MSG)
        _ep(FramedStreamIFSlave, self, "s_fb", W_MSG)
        _ep(FramedStreamIFMaster, self, "m_out", W_MSG)
        self.nomp = g.Nomp()
        self._pipe_init()

    def depth(self) -> float:
        return SEEDS["newton.depth"]

    def _inputs(self):
        return [(self.s_fb, self._read_pass), (self.s_det, self._read_pass)]

    def _read_pass(self, ep):
        ps = yield from ep.get_schema(Pass)
        if ps.kind == Kind.STOP:
            return _Ctx(ps), None
        _tx, _hdr, R = yield from self.store.get(int(ps.slot), int(ps.tx_id))
        u, v, p = _model_of(ps)
        q = int(ps.q)
        others = [t for t in range(len(u)) if t != q]
        W, M = self.nomp._model(R, g.steer(u[others], v[others]).reshape(-1, N), p[others], g.Work())
        c = _Ctx(ps, left=int(ps.steps), state=(W, M, len(others)))
        return c, ceil(others_macs(len(others)) / self.newton_macs)

    def _op(self, c: _Ctx):
        W, M, k = c.state
        u, v, done = self.nomp._newton_step(float(c.ps.du), float(c.ps.dv), W, M, g.Work())
        c.ps.du, c.ps.dv = u, v
        c.ps.nsteps = int(c.ps.nsteps) + 1
        return ceil(newton_macs(k) / self.newton_macs), done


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
    store: object = None
    """Keeps each slot's R (its loader writes it) and the job's schedule.  Per pass: the powers, the model,
    the decision -- the schedule of ``Nomp.run`` -- or done (OK, or LATE past the deadline), freeing the
    slot."""
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    update_macs: int = 16
    refine_newton: int = 2

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_pass", W_MSG)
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
        ps = yield from self.s_pass.get_schema(Pass)
        slot = int(ps.slot)
        if slot not in self.jobs or self.jobs[slot].tx_id != int(ps.tx_id):
            _tx, hdr, R = yield from self.store.get(slot, int(ps.tx_id))
            self.jobs[slot] = _Job(int(hdr.tx_id), int(hdr.l_eff), R, int(hdr.k_max), int(hdr.niter),
                                   int(hdr.refine), int(hdr.deadline))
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
    a data link holds two jobs' (its loader drains it as it comes)."""
    p = Pass.nwords_per_inst(W_MSG)
    r = SlotHdr.nwords_per_inst(W_R) + N * N // 2
    rg = SlotHdr.nwords_per_inst(W_RG) + (N * N + N * D) // 4
    return {"bcast": 2 * r, "spec_in": 2 * r, "newton_r": 2 * r, "update_r": 2 * r, "spec_out": 2 * rg,
            "spec_new": slots * p, "det_newton": slots * p, "newton_update": slots * p, "update_route": slots * p,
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
    newton_contexts: int = 1
    detect_contexts: int = 1
    #: Jobs the harness drives: ``(release cycle, JobHdr, R)``.
    stim: list = field(default_factory=list)
    build_fields: ClassVar[tuple[str, ...]] = ("slots", "spec_macs", "detect_macs", "newton_macs", "update_macs",
                                               "newton_contexts", "detect_contexts",
                                               "stim")

    def __post_init__(self) -> None:
        super().__post_init__()
        n, sim, clk = self.name, self.sim, self.clk
        env = sim.env
        st = {k: SlotStore(env) for k in ("detect", "newton", "update")}
        jq = JobQueue(env)
        self.inbox = Inbox(name=f"{n}_inbox", sim=sim, clk=clk, bitwidth=W_R, queue=jq)
        self.admit = Admit(name=f"{n}_admit", sim=sim, clk=clk, slots=self.slots, bitwidth=W_R, queue=jq)
        self.bcast = StreamBroadcast(name=f"{n}_bcast", sim=sim, clk=clk, n_out=3, bitwidth=W_R)
        self.spec = Spec(name=f"{n}_spec", sim=sim, clk=clk, spec_macs=self.spec_macs)
        self.detect_load = Loader(name=f"{n}_detect_load", sim=sim, clk=clk, bitwidth=W_RG, rg=True, store=st["detect"])
        self.newton_load = Loader(name=f"{n}_newton_load", sim=sim, clk=clk, bitwidth=W_R, store=st["newton"])
        self.update_load = Loader(name=f"{n}_update_load", sim=sim, clk=clk, bitwidth=W_R, store=st["update"])
        self.detect = Detect(name=f"{n}_detect", sim=sim, clk=clk, detect_macs=self.detect_macs,
                             contexts=self.detect_contexts, store=st["detect"])
        self.newton = Newton(name=f"{n}_newton", sim=sim, clk=clk, newton_macs=self.newton_macs,
                             contexts=self.newton_contexts, store=st["newton"])
        self.update = Update(name=f"{n}_update", sim=sim, clk=clk, update_macs=self.update_macs, store=st["update"])
        self.route = StreamDemux(name=f"{n}_route", sim=sim, clk=clk, n_out=3, bitwidth=W_MSG, frame_bursts=1,
                                 route="header", sel_lsb=0, sel_bits=2)
        for c in (self.inbox, self.admit, self.bcast, self.spec, self.detect_load, self.newton_load, self.update_load,
                  self.detect, self.newton, self.update, self.route):
            self.add_comp(c)
        dp = _depths(self.slots)

        def link(name, master, slave, bw):
            iface = StreamIF(name=f"{n}_{name}_if", sim=sim, clk=clk, bitwidth=bw, framed=True, depth=dp[name])
            iface.bind("master", master)
            iface.bind("slave", slave)
            self.add_if(iface)

        link("bcast", self.admit.m_out, self.bcast.s_in, W_R)
        link("newton_r", self.bcast.m_out_0, self.newton_load.s_in, W_R)
        link("update_r", self.bcast.m_out_1, self.update_load.s_in, W_R)
        link("spec_in", self.bcast.m_out_2, self.spec.s_in, W_R)
        link("spec_out", self.spec.m_out, self.detect_load.s_in, W_RG)
        link("spec_new", self.spec.m_new, self.detect.s_new, W_MSG)
        link("det_newton", self.detect.m_out, self.newton.s_det, W_MSG)
        link("newton_update", self.newton.m_out, self.update.s_pass, W_MSG)
        link("update_route", self.update.m_out, self.route.s_in, W_MSG)
        link("route_det", self.route.m_out_0, self.detect.s_pass, W_MSG)
        link("route_newton", self.route.m_out_1, self.newton.s_fb, W_MSG)
        link("crd", self.update.m_crd, self.admit.s_crd, W_MSG)
        self.s_job, self.m_out = self.inbox.s_job, self.route.m_out_2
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
