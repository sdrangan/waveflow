"""The commutator tasks, one tick at a time -- the C++ bodies' algorithms, written in Python.

Two forms: :class:`CommutatorTask`, the delay line (``ssr_fft_commutator_task``, described below), and
:class:`BufferedCommutatorTask`, the ping-pong buffer (``ssr_fft_commutator_buf_task``,
``SsrFft(commutator="buffer")``).

:func:`.model.commute` says *what* a commutator computes (a block-transpose gather).  This module
says *how* the free-running task computes it, at one word per tick, with nothing but delay lines
and a lane switch -- the structure ``ssr_fft_commutator_task`` (``src/ssr_fft_tasks.h``)
implements, statement for statement.  The test that the two agree, for every block size the FFT
uses and with gaps in the input, is what ties the re-indexing in the model to the hardware.

The structure (``R`` lanes, block size ``D``, one *group* = ``R`` slots of ``D`` words):

1. **input triangle** -- lane ``j`` is delayed ``j*D`` ticks;
2. **switch** -- output lane ``l`` takes input lane ``(k - l) mod R``, where the slot
   ``k = (tick // D) mod R`` advances every ``D`` ticks;
3. **output triangle** -- lane ``l`` is delayed ``(R-1-l)*D`` ticks.

Sample ``(slot i, lane j)`` of a group leaves as ``(slot j, lane i)``, ``(R-1)*D`` ticks later.

**Ticks come in whole groups.**  The switch's slot is a function of the tick count, so a group must
occupy ``R*D`` consecutive ticks.  At each group boundary the task decides what the next group is:

* **data** if a word is waiting -- it then reads ``R*D`` words (blocking: a gap *inside* a group
  stalls every delay line in place, which is just a pause in tick time);
* **bubble** if nothing is waiting and the previous group was data -- ``R*D`` ticks of invalid
  samples push the tail out;
* **idle** otherwise -- no tick at all.

One bubble group is always enough: sample ``(slot i, lane j)`` of a group leaves at group tick
``(j + R - 1)*D + e < (2R - 1)*D``, inside the following group.  So the task needs one flag, "the
last group was data", not a count of samples inside -- which keeps the output path out of the
decision's timing path (a counter there cost 1.3 ns of slack at 250 MHz).

Every sample carries a valid bit; only valid words are written.  An output word's lanes all come
from one group, so they are all valid or all not.  Nothing is written that was not read, which keeps
the task on the safe side of the ``hls::task`` reset trap.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np


@dataclass
class _DelayLine:
    """``n`` ticks of delay; ``n = 0`` is a wire."""
    n: int
    buf: deque = field(init=False)

    def __post_init__(self) -> None:
        self.buf = deque([(0, False)] * self.n)

    def shift(self, x: tuple) -> tuple:
        if self.n == 0:
            return x
        self.buf.append(x)
        return self.buf.popleft()


class CommutatorTask:
    """One commutator, ticked by :meth:`step` -- the C++ task's ``while(1)`` body."""

    def __init__(self, d: int, r: int = 4) -> None:
        self.d, self.r = d, r
        self.group = r * d
        self.cnt = 0                 # tick within the current group
        self.mode = "idle"           # 'data' | 'bubble' | 'idle'
        self.flush = False           # the last group was data: one bubble group still owed
        self.in_dl = [_DelayLine(j * d) for j in range(r)]
        self.out_dl = [_DelayLine((r - 1 - j) * d) for j in range(r)]

    def step(self, fifo_in: deque, out: list) -> bool:
        """One loop iteration.  Returns False if it did not tick (idle, or stalled on input)."""
        if self.cnt == 0:
            if fifo_in:
                self.mode = "data"
            elif self.flush:
                self.mode = "bubble"
            else:
                self.mode = "idle"
            self.flush = self.mode == "data"
        if self.mode == "idle":
            return False
        if self.mode == "data":
            if not fifo_in:
                return False                          # blocking read: stall, no tick
            word = fifo_in.popleft()
            x = [(word[j], True) for j in range(self.r)]
        else:
            x = [(0, False)] * self.r

        a = [self.in_dl[j].shift(x[j]) for j in range(self.r)]
        k = (self.cnt // self.d) % self.r
        b = [a[(k - ln) % self.r] for ln in range(self.r)]
        c = [self.out_dl[ln].shift(b[ln]) for ln in range(self.r)]

        if c[0][1]:
            assert all(v for _, v in c), "an output word mixed valid and invalid lanes"
            out.append([s for s, _ in c])
        self.cnt = (self.cnt + 1) % self.group
        return True

    @property
    def busy(self) -> bool:
        """Mid-group, or a bubble group still owed: the task has not settled to idle."""
        return self.cnt != 0 or self.flush


class BufferedCommutatorTask:
    """The buffered commutator (``SsrFft(commutator="buffer")``), one loop iteration a :meth:`step` --
    ``ssr_fft_commutator_buf_task``'s ``while(1)`` body, statement for statement.

    A ping-pong buffer of one group a half.  The write side stores each arriving word into the filling
    half at its natural word (a gap stalls it; nothing ticks); the read side, once a half holds a
    complete group, writes output word ``{j, e}`` a cycle, lane ``l`` taking input (slot ``l``, lane
    ``j``).  No flush and no phase: the latency is ``R*D`` cycles whatever the gaps.

    The banks are skewed: sample (slot ``i``, lane ``j``) lives in bank ``(i + j) mod R`` at word
    ``i*D + e``, so each side touches every bank once a cycle (see the C++ body)."""

    def __init__(self, d: int, r: int = 4) -> None:
        self.d, self.r = d, r
        self.group = r * d
        self.bank = [[0] * (2 * self.group) for _ in range(r)]
        self.wcnt = self.rcnt = 0
        self.whalf = self.rhalf = False
        self.full = [False, False]

    def step(self, fifo_in: deque, out: list) -> bool:
        """One loop iteration.  Returns False if it neither read nor wrote."""
        r, d, g = self.r, self.d, self.group
        wfull = self.full[self.whalf]
        rfull = self.full[self.rhalf]
        do_w = not wfull and bool(fifo_in)
        do_r = rfull
        if do_r:
            j, e = self.rcnt // d, self.rcnt % d
            v = [self.bank[b][(g if self.rhalf else 0) + ((b - j) % r) * d + e] for b in range(r)]
            out.append([v[(ln + j) % r] for ln in range(r)])
        if do_w:
            i = self.wcnt // d
            x = fifo_in.popleft()
            for b in range(r):
                self.bank[b][(g if self.whalf else 0) + self.wcnt] = x[(b - i) % r]
        r_done = do_r and self.rcnt == g - 1
        w_done = do_w and self.wcnt == g - 1
        if do_r:
            self.rcnt = 0 if r_done else self.rcnt + 1
        if do_w:
            self.wcnt = 0 if w_done else self.wcnt + 1
        if r_done:
            self.full[self.rhalf] = False
            self.rhalf = not self.rhalf
        if w_done:
            self.full[self.whalf] = True
            self.whalf = not self.whalf
        return do_r or do_w

    @property
    def busy(self) -> bool:
        """A complete group still to read out (a part-filled half waits for its words)."""
        return any(self.full)


#: The commutator forms by ``SsrFft.commutator``: the delay line (default) and the buffered one.
TASKS = {"delay": CommutatorTask, "buffer": BufferedCommutatorTask}


def run(words: np.ndarray, d: int, r: int = 4, *, gaps: dict[int, int] | None = None,
        max_ticks: int = 10_000_000, commutator: str = "buffer") -> np.ndarray:
    """Feed ``words`` (shape ``(n, R)``) through one commutator; return everything it writes.

    ``gaps`` maps an input word index to a number of idle cycles before that word is offered --
    the input FIFO is empty during them, so the task stalls, bubbles or idles as the rules say.
    ``commutator`` picks the form (:data:`TASKS`).
    """
    gaps = gaps or {}
    task = TASKS[commutator](d, r)
    fifo: deque = deque()
    out: list = []
    pending = list(range(len(words)))
    wait = gaps.get(0, 0)
    cycles = 0
    while (pending or fifo or task.busy) and cycles < max_ticks:
        cycles += 1
        if pending:
            if wait > 0:
                wait -= 1
            else:
                fifo.append(words[pending.pop(0)])
                if pending:
                    wait = gaps.get(pending[0], 0)
        task.step(fifo, out)
    if cycles >= max_ticks:
        raise RuntimeError("commutator did not drain")
    return np.asarray(out).reshape(-1, r)
