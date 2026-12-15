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
  pipeline and its writes are blocking.  A bubble at the end of the pipeline blocks nothing -- except in
  the task that writes the output port: it freezes whenever the port's slice is full, a cycle with nothing
  to write included (its write to the ``axis`` port blocks on the slice's ready, not on the write's
  predicate; a FIFO write between tasks is predicated).  Found at ``L = 256, 1024`` (Stage 3 of
  ``plans/ssr_fft_platform_ledger.md``): only there does the reorder idle with the slice full while the
  sink stalls (its next half still filling, the input with gaps).
* **Between tasks, a FIFO of depth 2** whose room frees the cycle after a read (a write the same cycle as a
  read of a full FIFO waits).
* **At each AXI-Stream port, a register slice of 2 words** (what Vitis puts on an ``axis`` port), with the same
  rule.
* **The stream-of-blocks reorder** (``reorder="sob"``) is its own element, :class:`SobModel`: a writer and a
  reader handing two blocks over by locks, the reader's firing ending only once the port's slice drains.
* **A delay-line commutator** (``commutator="delay"``) is its own element, :class:`DelayModel`: a tick
  machine in groups of ``R*D`` (data, a bubble group, or idle, decided at each group's start), then the rigid
  pipeline of any task.

Checked word for word against the RTL: every beat of every port and internal channel of a traced run, and
every input and output beat of 75 runs back to back and with random gaps, the sink stalling 0-75% of cycles
-- ``L = 64, 256, 1024``, forward and inverse, the runtime direction, the lanes and the stream-of-blocks reorder
at each length, the delay-line commutators at ``L = 64, 256``
(``tests/dsp/ssr_fft/test_chain.py``, ``examples/ssr_fft/backpressure.json``).  Timing only: a word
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
class SobModel:
    """The stream-of-blocks reorder (``reorder="sob"``): its writer ``rw`` and reader ``rr``, two single-firing
    tasks with a ``stream_of_blocks`` of two blocks between them, as one element of the chain (it ends it).
    Traced at RTL (Vitis HLS / xsim 2025.1, ``L = 64``: the lock nets of ``TraceView.block_events``):

    * the writer reads a word a cycle while one waits (its blocking read stalls only itself) and commits
      its block a cycle after the last read -- not before the reader has released the block before it
      (the buffer holds one committed block, ``i_full_n``), a cycle after that release;
    * the reader takes a committed block ``ACQUIRE`` cycles after the commit, and the writer's next block
      may begin from then (its lock is the block the reader has just left);
    * the reader reads its block a word a cycle into a pipeline of ``p - ACQUIRE`` slots (``p`` from the
      record's output hop, as for any task) and writes the output port, so it freezes whenever the port's
      slice is full;
    * its firing ends -- the block released -- only once its last word has left the port's register slice
      (Vitis holds a task's done until its ``axis`` slices drain): a cycle after that last output beat, or
      on it if the sink stalled the cycle before.

    Every beat of eighteen runs (``L = 64, 256, 1024``, back to back and with random gaps, the sink stalling
    0-75%; built at ``L = 64``, then replayed unchanged at the other two) and the lock events
    of two traced ones (``examples/ssr_fft/backpressure.json``, ``plans/ssr_fft_platform_ledger.md`` Stage 3).
    ``group``: the words of a block (``L/R``)."""

    name: str
    group: int
    p: int
    head_dir: bool = False

    COMMIT = 1
    ACQUIRE = 2

    def __post_init__(self) -> None:
        if self.p - self.ACQUIRE < 1:
            raise ValueError(f"{self.name}: the reader's pipeline is at least one slot, got p = {self.p}")
        self.pipe = [None] * (self.p - self.ACQUIRE)
        self._w_cnt = 0                  # words in the block being written
        self._w_from = 0                 # the writer's next block may begin at this cycle
        self._w_last = None              # the cycle of its last read (a full block waiting to commit)
        self._commits: deque = deque()   # commit cycles of blocks the reader has not taken
        self._released = -10 ** 9        # the cycle the reader released its last block
        self._r_busy = False             # the reader holds a block
        self._r_cnt = 0                  # its words read
        self._r_from = 0                 # ... from this cycle
        self._r_drain = False            # every word written; waiting for the port's slice to drain
        self._n_out = 0

    def holds(self) -> bool:
        return (self._w_cnt > 0 or bool(self._commits) or self._r_busy
                or any(w is not None for w in self.pipe))


@dataclass
class DelayModel:
    """A delay-line commutator (``commutator="delay"``, ``ssr_fft_commutator_task``): the ``R x R`` block
    transpose by delay lines, a tick a word, as its ``while(1)`` body runs (``cycle_ref.CommutatorTask``,
    statement for statement), then a rigid pipeline of ``p`` slots as any task.

    * **Ticks come in whole groups** of ``R*D``.  At a group boundary the task decides from its input FIFO
      alone: **data** if a word is waiting; a **bubble** group if not and the last group was data (its tail
      must be pushed out of the delay lines); **idle** otherwise (no tick).  A data group with no word
      waiting skips the tick (a gap inside a group is a pause in tick time); a bubble group ticks every
      cycle, and a word that arrives during it waits for the group's end -- the source of the build's gap
      rule (``hw.GapRhythm``).
    * **A word leaves** on the tick that completes it: at tick ``n`` the output is valid iff tick
      ``m - k*D`` was a data tick, ``m = n - (R-1)*D``, ``k = (m mod R*D) // D`` (the input triangle, the
      switch at slot ``k``, the output triangle).  So a frame's first word leaves ``(R-1)*D`` ticks after its
      first came in: the ``group`` the depths are read with (``hop = group + p + 1``).

    ``d``: the block size ``D``.  Checked against ``cycle_ref`` tick for tick (``test_chain.py``), and against
    the RTL beat for beat (``examples/ssr_fft/backpressure.json``, ``plans/ssr_fft_platform_ledger.md``
    Stage 9)."""

    name: str
    group: int
    p: int
    d: int = 1
    head_dir: bool = False

    R = 4

    def __post_init__(self) -> None:
        if self.p < 1:
            raise ValueError(f"{self.name}: a task's pipeline is at least one slot, got p = {self.p}")
        self.pipe = [None] * self.p
        self._g = self.R * self.d
        self._cnt = 0                           # the tick within the group
        self._data = self._ticking = self._flush = False
        self._n = 0                             # ticks so far
        # each recent tick: a data tick?  (an output looks back at most 2 (R-1) D ticks)
        self._hist: deque = deque(maxlen=2 * (self.R - 1) * self.d + 1)
        self._n_out = 0

    def holds(self) -> bool:
        # mid-group, or a bubble group owed: words may still be in the delay lines
        return any(w is not None for w in self.pipe) or self._cnt != 0 or self._flush

    def tick(self, has_word: bool) -> tuple[bool, bool, object]:
        """One iteration's input side; *has_word*: a word waits in the input FIFO.  Returns (ticked, read a
        word, the word entering the pipeline or ``None``)."""
        if self._cnt == 0:
            self._data = has_word
            self._ticking = has_word or self._flush
            self._flush = has_word
        if not self._ticking or (self._data and not has_word):
            return False, False, None
        n = self._n
        self._hist.append(self._data)
        self._n += 1
        m = n - (self.R - 1) * self.d
        out = None
        if m >= 0:
            back = (self.R - 1) * self.d + ((m % self._g) // self.d) * self.d     # n - src
            if back <= n and self._hist[-1 - back]:
                out = self._n_out
                self._n_out += 1
        self._cnt = (self._cnt + 1) % self._g
        return True, self._data, out


@dataclass
class Chain:
    """The FFT's task chain, stepped a cycle at a time by :meth:`step`.  *frame_words*: words a frame
    (``L/R``), for a ``head_dir`` task's frame heads."""

    tasks: list[TaskModel]
    frame_words: int
    #: ``True``: keep :attr:`pushes` and :attr:`pops` -- for each queue (0 the input port's slice,
    #: ``1 .. k-1`` the FIFOs between tasks, ``k`` the output port's slice), the cycle each word entered it
    #: and left it.  What a traced RTL run gives channel by channel (its write and read sides), so a miss
    #: can be put on the task that made it.
    trace: bool = False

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
        self.cycle = 0
        self._ready_before = True               # the output's consumer took a word last cycle
        self.pushes: list[list[int]] = [[] for _ in range(k + 1)]
        self.pops: list[list[int]] = [[] for _ in range(k + 1)]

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
        self.cycle += 1
        self._ready_before = ready
        if self.trace:
            for j, r in enumerate(reads):
                self.pops[j].extend([self.cycle] * r)
        for j, (q, pq) in enumerate(zip(self._q, self._pend)):
            if self.trace and pq:
                self.pushes[j].extend([self.cycle] * len(pq))
            q.extend(pq)
            pq.clear()
        self.moved = self.moved or took or gave or any(reads)
        return took, gave

    # -- one task --------------------------------------------------------------------------------
    def _room(self, j: int, reads: list[int]) -> bool:
        """Room in queue *j* this cycle: a read this cycle frees its word only the next."""
        return len(self._q[j]) + len(self._pend[j]) + reads[j] < self._depth[j]

    def _step_sob(self, i: int, reads: list[int]) -> None:
        t, now, fin = self.tasks[i], self.cycle, self._q[i]
        # the reader's firing ends once its last word has left the port's slice (Vitis holds a task's done
        # until its axis register slices drain): a cycle after that last beat, or on it if the sink had
        # stalled the cycle before
        if t._r_drain and not self._q[i + 1] and not self._pend[i + 1]:
            t._released = now + (1 if self._ready_before else 0)
            t._r_busy = t._r_drain = False
        # the reader (the output task: frozen whenever the port's slice is full)
        if self._room(i + 1, reads):
            last = t.pipe[-1]
            if last is not None:
                self._pend[i + 1].append(last)
                t._n_out += 1
            new = None
            if not t._r_busy and t._commits and now >= t._commits[0] + t.ACQUIRE:
                t._commits.popleft()
                t._r_busy, t._r_cnt, t._r_from = True, 0, now
            if t._r_busy and t._r_cnt < t.group:
                new = t._r_cnt
                t._r_cnt += 1
            if new is not None or any(w is not None for w in t.pipe):
                self.moved = True
            t.pipe = [new] + t.pipe[:-1]
            if (t._r_busy and not t._r_drain and t._r_cnt == t.group
                    and all(w is None for w in t.pipe)):
                t._r_drain = True                          # its last word left the pipeline this cycle
        # the writer
        if t._w_last is not None:
            if (now >= t._w_last + t.COMMIT and not t._commits and not t._r_busy
                    and now >= t._released + 1):
                t._commits.append(now)
                t._w_last, t._w_cnt = None, 0
                t._w_from = now + t.ACQUIRE
                self.moved = True
        elif now >= t._w_from and fin:
            fin.popleft()
            reads[i] += 1
            t._w_cnt += 1
            if t._w_cnt == t.group:
                t._w_last = now
        # a lock handover counts cycles with nothing at the ports moving: the chain is not frozen
        if ((t._commits and not t._r_busy and now < t._commits[0] + t.ACQUIRE)
                or (t._w_last is not None and not t._r_busy and not t._commits
                    and now < max(t._w_last + t.COMMIT, t._released + 1))
                or (fin and now < t._w_from)):
            self.moved = True

    def _step_delay(self, i: int, reads: list[int]) -> None:
        t, fin = self.tasks[i], self._q[i]
        last = t.pipe[-1]
        if (last is not None or i == len(self.tasks) - 1) and not self._room(i + 1, reads):
            return                                  # frozen: its write cannot go
        ticked, took, new = t.tick(bool(fin))
        if took:
            fin.popleft()
            reads[i] += 1
        if last is not None:
            self._pend[i + 1].append(last)
        # a bubble tick moves nothing at the ports but advances the group: the chain is not frozen
        if ticked or new is not None or any(w is not None for w in t.pipe):
            self.moved = True
        t.pipe = [new] + t.pipe[:-1]

    def _step_task(self, i: int, reads: list[int], dirs_here: int) -> None:
        t = self.tasks[i]
        if isinstance(t, SobModel):
            return self._step_sob(i, reads)
        if isinstance(t, DelayModel):
            return self._step_delay(i, reads)
        fin = self._q[i]
        last = t.pipe[-1]
        if (last is not None or i == len(self.tasks) - 1) and not self._room(i + 1, reads):
            return                                  # frozen: its write cannot go (the port's: any cycle)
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
    """Does the chain model this build's structure?  Either commutator (the buffered one a ping-pong of one
    group, the delay line a :class:`DelayModel`), either reorder (the ping-pong, or the stream-of-blocks pair
    as one :class:`SobModel`), on either boundary (the lanes' adaptors are pass-throughs, and the ``R`` lanes
    move together: the driver offers them together, the sinks share one stall pattern, and each adaptor
    moves all of them at once).  ``lanes`` is accepted on every configuration the chain models, so the
    argument stays for the callers that pass it."""
    del lanes
    return reorder in ("pingpong", "sob") and commutator in ("buffer", "delay")


def task_groups(geo: Geometry, *, reorder: str = "pingpong", commutator: str = "buffer",
                lanes: bool = False) -> dict[str, int]:
    """Each task's input group in chain order: ``0`` a pass-through, else the words of one half of its
    ping-pong (``R * D`` for a buffered commutator, ``L/R`` for the reorder), and for a delay-line
    commutator the ticks from a word in to its first word out, ``(R-1) * D``."""
    out: dict[str, int] = {}
    for t in hls.task_instances(geo, reorder=reorder, lanes=lanes, commutator=commutator):
        if t.kind == "commutator_buf":
            out[t.inst] = geo.R * t.d
        elif t.kind == "commutator":
            out[t.inst] = (geo.R - 1) * t.d
        elif t.kind in ("reorder_pingpong", "reorder_read"):
            out[t.inst] = geo.n_words
        elif t.kind == "reorder_write":
            continue            # the sob pair is one element of the chain, under its reader's name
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
            f"SsrFft's word-level chain models commutator='buffer' or 'delay' (either reorder); not "
            f"commutator={commutator!r}, reorder={reorder!r}.  Use pysim='tasks'.")
    insts = {t.inst: t for t in hls.task_instances(geo, reorder=reorder, lanes=lanes, commutator=commutator)}
    kinds = {k: t.kind for k, t in insts.items()}
    groups = task_groups(geo, reorder=reorder, commutator=commutator, lanes=lanes)
    missing = [t for t in groups if t not in depths]
    if missing:
        raise ValueError(f"SsrFft's word-level chain at L = {geo.L}: no measured depth for {missing}")
    tasks = [DelayModel(t, g, int(depths[t]), d=int(insts[t].d)) if kinds[t] == "commutator" else
             (SobModel if kinds[t] == "reorder_read" else TaskModel)(t, g, int(depths[t]),
                                                                     head_dir=kinds[t] == "dir_in")
             for t, g in groups.items()]
    return Chain(tasks, geo.n_words)


__all__ = ["FIFO_DEPTH", "SLICE_DEPTH", "Chain", "DelayModel", "SobModel", "TaskModel", "chain_for", "modelled",
           "task_groups"]
