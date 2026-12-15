"""chain.py -- ``SsrFft``'s task chain a word a cycle: when the RTL takes each input word and gives each
output word, under any input gaps and any back-pressure on the output.

The free-running tasks of ``src/ssr_fft_tasks.h``, as their bodies behave at RTL (measured, Vitis HLS / xsim
2025.1, ``plans/ssr_fft_gap_throughput.md``):

* **a task** is an input side, then a rigid pipeline of ``p`` slots.  The input side is a pass-through
  (``in_reg``, a stage: a word in whenever one waits) or a ping-pong of two groups of ``G`` words (a buffered
  commutator, ``G = 4D``; the reorder, ``G = L/R``): the write side fills one half while a word waits and its
  half is not full, the read side drains a complete half a word a cycle.  An iteration with nothing to read
  is a bubble (``!s_in.empty()`` guards every read).
* **A blocked write freezes the task whole** for the cycle -- input side included: the loop is a stall-style
  pipeline and its writes are blocking.  A bubble at the end of the pipeline blocks nothing.
* **Between tasks, a FIFO of depth 2** whose room frees the cycle after a read (a write the same cycle as a
  read of a full FIFO waits).
* **At each AXI-Stream port, a register slice of 2 words** (what Vitis puts on an ``axis`` port), with the same
  rule.

Checked word for word against the RTL: every beat of every port and internal channel of a traced run, and
every input and output beat of seven runs back to back and with random gaps, the sink stalling 0-75% of
cycles (``tests/dsp/ssr_fft/test_chain.py``, ``examples/ssr_fft/backpressure.json``).  Timing only: a word
is its index; what it carries is the model's (``model.py``).

The depths ``p`` are csynth's choices, so they are measured per build: each is read from the traced hops
of the FFT's timing record on a calibration platform (:func:`~waveflow.dsp.ssr_fft.calib.chain_depths`,
``plans/ssr_fft_platform_ledger.md`` Stage 2); a configuration the platform has not measured is refused,
not guessed.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from . import hls
from .model import Geometry

#: Words each internal FIFO holds, and each port's register slice.
FIFO_DEPTH = 2
SLICE_DEPTH = 2



@dataclass
class TaskModel:
    """One task: its input side (``group`` 0: pass-through; else a ping-pong of two groups of ``group``
    words) and its pipeline depth ``p``; ``head_dir``: its first word of a frame also needs the frame's
    direction word (``in_reg`` of a runtime build)."""

    name: str
    group: int
    p: int
    head_dir: bool = False
    pipe: list = field(init=False)

    def __post_init__(self) -> None:
        if self.p < 1:
            raise ValueError(f"{self.name}: a task's pipeline is at least one slot, got p = {self.p}")
        self.pipe = [None] * self.p
        self._halves: list[list] = [[], []]
        self._full = [False, False]
        self._wh = self._rh = 0
        self._rcnt = 0
        self._n_in = 0                          # words taken in (to know a frame's head)

    def holds(self) -> bool:
        return any(w is not None for w in self.pipe) or any(self._full) or any(self._halves)


@dataclass
class Chain:
    """The FFT's task chain, stepped a cycle at a time by :meth:`step`.  *frame_words*: words a frame
    (``L/R``), for a ``head_dir`` task's frame heads."""

    tasks: list[TaskModel]
    frame_words: int

    def __post_init__(self) -> None:
        k = len(self.tasks)
        # queue 0: the input port's slice; 1 .. k-1: the FIFOs between tasks; k: the output port's slice
        self._depth = [SLICE_DEPTH] + [FIFO_DEPTH] * (k - 1) + [SLICE_DEPTH]
        self._q = [deque() for _ in range(k + 1)]
        self._pend: list[list] = [[] for _ in range(k + 1)]
        self._n_in = 0
        self._n_out = 0
        self.dirs_taken = 0                     # direction words the head task has used
        #: Did anything move in the last :meth:`step`?  ``False``: the chain is frozen (its output blocked
        #: and every task behind it stalled) or empty, and stays so until its inputs change.
        self.moved = False

    @property
    def n_in(self) -> int:
        """Words the input port has taken."""
        return self._n_in

    @property
    def n_out(self) -> int:
        """Words the output port has given."""
        return self._n_out

    def busy(self) -> bool:
        """Does any word remain inside (a slice, a FIFO, a task)?"""
        return any(self._q) or any(self._pend) or any(t.holds() for t in self.tasks)

    def step(self, offered: bool, ready: bool, dirs_here: int = 0) -> tuple[bool, bool]:
        """One cycle.  *offered*: a word waits at the input port; *ready*: the output port's consumer takes
        a word this cycle; *dirs_here*: direction words that have arrived so far (a runtime build).
        Returns ``(took, gave)``: whether the input port took a word, and the output port gave one."""
        k = len(self.tasks)
        reads = [0] * (k + 1)
        gave = False
        self.moved = False
        if self._q[k] and ready:
            self._q[k].popleft()
            reads[k] += 1
            self._n_out += 1
            gave = True
        for i in reversed(range(k)):
            self._step_task(i, reads, dirs_here)
        took = False
        if offered and self._room(0, reads):
            self._pend[0].append(self._n_in)
            self._n_in += 1
            took = True
        for q, pq in zip(self._q, self._pend):
            q.extend(pq)
            pq.clear()
        self.moved = self.moved or took or gave or any(reads)
        return took, gave

    # -- one task --------------------------------------------------------------------------------
    def _room(self, j: int, reads: list[int]) -> bool:
        """Room in queue *j* this cycle: a read this cycle frees its word only the next."""
        return len(self._q[j]) + len(self._pend[j]) + reads[j] < self._depth[j]

    def _step_task(self, i: int, reads: list[int], dirs_here: int) -> None:
        t = self.tasks[i]
        fin = self._q[i]
        last = t.pipe[-1]
        if last is not None and not self._room(i + 1, reads):
            return                                  # frozen: its write cannot go
        new = None

        def can_read() -> bool:
            if not fin:
                return False
            if t.head_dir and t._n_in % self.frame_words == 0:
                return self.dirs_taken < dirs_here
            return True

        def read():
            reads[i] += 1
            if t.head_dir and t._n_in % self.frame_words == 0:
                self.dirs_taken += 1
            t._n_in += 1
            return fin.popleft()

        if t.group == 0:
            if can_read():
                new = read()
        else:
            if t._full[t._rh]:                      # read side: a complete group, a word a cycle
                new = t._halves[t._rh][t._rcnt]
                t._rcnt += 1
                if t._rcnt == t.group:
                    t._rcnt, t._full[t._rh], t._halves[t._rh] = 0, False, []
                    t._rh ^= 1
            if not t._full[t._wh] and can_read():   # write side
                t._halves[t._wh].append(read())
                if len(t._halves[t._wh]) == t.group:
                    t._full[t._wh] = True
                    t._wh ^= 1
        if last is not None:
            self._pend[i + 1].append(last)
        if new is not None or any(w is not None for w in t.pipe):
            self.moved = True
        t.pipe = [new] + t.pipe[:-1]


def modelled(*, reorder: str, commutator: str, lanes: bool) -> bool:
    """Does the chain model this build's structure?  The buffered commutators and the ping-pong reorder on
    the ``RadixWord`` boundary (each task a pass-through or a ping-pong of one group); not the delay-line
    commutators, the stream-of-blocks reorder or the lanes boundary."""
    return reorder == "pingpong" and commutator == "buffer" and not lanes


def task_groups(geo: Geometry, *, reorder: str = "pingpong", commutator: str = "buffer",
                lanes: bool = False) -> dict[str, int]:
    """Each task's input group in chain order: ``0`` a pass-through, else the words of one half of its
    ping-pong (``R * D`` for a buffered commutator, ``L/R`` for the reorder)."""
    out: dict[str, int] = {}
    for t in hls.task_instances(geo, reorder=reorder, lanes=lanes, commutator=commutator):
        if t.kind == "commutator_buf":
            out[t.inst] = geo.R * t.d
        elif t.kind == "reorder_pingpong":
            out[t.inst] = geo.n_words
        else:
            out[t.inst] = 0
    return out


def chain_for(geo: Geometry, depths: dict[str, int], *, reorder: str = "pingpong",
              commutator: str = "buffer", lanes: bool = False) -> Chain:
    """The chain of one ``SsrFft`` build, each task's pipeline depth from *depths* (``{task: p}``, measured:
    :func:`~waveflow.dsp.ssr_fft.calib.chain_depths`).  A structure the chain does not model, or a task
    *depths* does not hold, is refused (``ValueError``)."""
    if not modelled(reorder=reorder, commutator=commutator, lanes=lanes):
        raise ValueError(
            f"SsrFft's word-level chain models commutator='buffer', reorder='pingpong', lanes=False; not "
            f"commutator={commutator!r}, reorder={reorder!r}, lanes={lanes}.  Use pysim='tasks'.")
    kinds = {t.inst: t.kind for t in hls.task_instances(geo, reorder=reorder, lanes=lanes,
                                                         commutator=commutator)}
    groups = task_groups(geo, reorder=reorder, commutator=commutator, lanes=lanes)
    missing = [t for t in groups if t not in depths]
    if missing:
        raise ValueError(f"SsrFft's word-level chain at L = {geo.L}: no measured depth for {missing}")
    tasks = [TaskModel(t, g, int(depths[t]), head_dir=kinds[t] == "dir_in") for t, g in groups.items()]
    return Chain(tasks, geo.n_words)


__all__ = ["FIFO_DEPTH", "SLICE_DEPTH", "Chain", "TaskModel", "chain_for", "modelled", "task_groups"]
