"""capture.py -- the capture and power detector, in pysim (``docs/examples/aoa_detect/arch.md``).

A free-running kernel at the head of the chain.  Every block it writes the samples of all ``C``
channels into the ring and sums each channel's energy in the same pass; at the block's end it compares
the sums with the thresholds, by each channel's state, and notifies the controller.  It never reads
memory, never waits on an output and never stalls the sample path.

**Ports** (one line each, as the kernel skill asks):

========== ======================================= =================================================
port       stream                                  outside the kernel
========== ======================================= =================================================
s_samp     in, framed, one burst per block         the sample source (the testbench)
s_cfg      in: :class:`Thresholds`                 a register bank's settings
s_state    in: :class:`StateMsg`                   the controller
m_notif    out: :class:`Notification`              the controller
m_count    out: :class:`Counters`, once a block    the register bank's status
ring_b<i>  ``BramIFMaster``, write, one per bank   the ring's banks (port B)
ring_hdr   ``BramIFMaster``, write                 the ring's header memory (port B)
========== ======================================= =================================================

**Choices, stated.**  Credits are an *outstanding count* kept here, not a ``CreditStreamIF``: a credit
returns when the controller **answers** a notification (its :class:`StateMsg`), not when it reads it, so
the state message is the credit, and the notification link is sized to hold every notification
outstanding, which makes each write certain not to wait.  ``s_cfg`` and ``s_state`` are read without
blocking at one stated point, the block's end, state messages first: a setting written during a block
applies at that block's end.

**The ring** is ``n_banks`` banks of ``bank_bits``-bit words, ``n_banks * bank_bits`` = one sample word
(``n_rx`` complex int16 samples, 512 bits at ``n_rx = 16``) so the capture writes a whole sample word
a cycle across the banks.  Channel ``j`` is in bank ``j % n_banks``.  A bank holds ``R`` slots; a slot is
each of its channels' ``B * n_rx`` samples in order, channel after channel
(``slot[channel][sample][antenna]``).  The slots' :class:`SlotHeader` words are in a memory of their
own, ``R`` words of ``bank_bits`` bits, so a bank is exactly ``R * (C / n_banks) * B * n_rx * 32 /
bank_bits`` words -- 16,384 at the defaults, for every ``n_banks`` -- a power of two as a ``bram_t2p``
needs, with nothing padded.  The layout is :class:`~examples.aoa_detect.ring.RingLayout`'s, which the
units read by.

**Timing.**  The kernel writes a slot's headers when the block's **first** word arrives (``wait_any``
with ``begun=True``), so a reader of the slot ``R`` blocks earlier sees its header change from that
moment, and its samples as the words arrive (anchored there: the writes overlap the arrival, a word a
cycle).  A reader checks the header before and after its read (``arch.md``, *The ring*).  The end of the block (the comparisons, the notifications) costs :data:`END_CYCLES`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from examples.aoa_detect.ring import CInt16, RingLayout
from examples.aoa_detect.schemas import (
    ChState,
    Counters,
    Kind,
    Notification,
    StateMsg,
    Thresholds,
)
from waveflow.hw.arrayutils import array
from waveflow.hw.bram import BramIFMaster, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, wait_any

#: The message streams' word width: every message is one 128-bit word.
MSG_BW = 128
#: The end of a block: ``C`` comparisons and the notifications, analytic (``timing.md``).
END_CYCLES = 16


class ChanState:
    """The detector's own view of a channel: the controller's two states, and ``PENDING``."""

    ABSENT, ACTIVE, PENDING = 0, 1, 2


def sample_burst(re: np.ndarray, im: np.ndarray):
    """One block's samples as the stream carries them: ``(C, B, n_rx)`` integer parts to a
    ``DataArray`` of :data:`CInt16` in stream order, sample after sample, channel after channel within
    each sample (``workload.md``, *Word layout*)."""
    x = np.zeros(re.shape, dtype=[("re", "i8"), ("im", "i8")])
    x["re"], x["im"] = re, im
    return array(CInt16, np.ascontiguousarray(x.transpose(1, 0, 2)).reshape(-1))


@dataclass
class CaptureKernel(FreeRunMod):
    """The capture and power detector.  One firing = one block."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_capture"

    C: int = 8
    n_rx: int = 16
    B: int = 256
    R: int = 8                 # ring slots
    n_banks: int = 4
    n_cred: int = 16           # notifications outstanding at most
    #: Catch-up: when a channel's answer comes, notify the earliest block since its job whose energy
    #: crossed the threshold of its new state, if that block is still in the ring (``results.md``,
    #: the blind time).  ``False``: only the current block is compared.
    catch_up: bool = False
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: The end of a block's cycles (analytic, :data:`END_CYCLES`; a study may perturb it).
    end_cycles: float = END_CYCLES

    def __post_init__(self) -> None:
        super().__post_init__()
        self.layout = RingLayout(C=self.C, n_rx=self.n_rx, B=self.B, R=self.R, n_banks=self.n_banks)
        word_bits = 32 * self.n_rx
        self.bank_bits = self.layout.bank_bits
        self.s_samp = FramedStreamIFSlave(name=f"{self.name}_s_samp", sim=self.sim, bitwidth=word_bits)
        self.s_cfg = FramedStreamIFSlave(name=f"{self.name}_s_cfg", sim=self.sim, bitwidth=MSG_BW)
        self.s_state = FramedStreamIFSlave(name=f"{self.name}_s_state", sim=self.sim, bitwidth=MSG_BW)
        self.m_notif = FramedStreamIFMaster(name=f"{self.name}_m_notif", sim=self.sim, bitwidth=MSG_BW)
        self.m_count = FramedStreamIFMaster(name=f"{self.name}_m_count", sim=self.sim, bitwidth=MSG_BW)
        for ep in (self.s_samp, self.s_cfg, self.s_state, self.m_notif, self.m_count):
            self.add_endpoint(ep)
        self.bank_elem = word_element(self.bank_bits)
        self.ring = []
        for b in range(self.n_banks):
            ep = BramIFMaster(name=f"{self.name}_ring_b{b}", sim=self.sim, element_type=self.bank_elem,
                              nelem=self.bank_words, access="write")
            self.add_endpoint(ep)
            self.ring.append(ep)
        self.ring_hdr = BramIFMaster(name=f"{self.name}_ring_hdr", sim=self.sim, element_type=self.bank_elem,
                                     nelem=self.R, access="write")
        self.add_endpoint(self.ring_hdr)
        # state
        self.state = np.full(self.C, ChanState.ABSENT, dtype=np.int64)
        self.tx_of = np.full(self.C, -1, dtype=np.int64)       # the pending notification's tx_id
        self.blk_of = np.full(self.C, -1, dtype=np.int64)      # ... and its block
        self.since = np.zeros(self.C, dtype=np.int64)          # catch-up: first block not yet compared
        self.arrival = np.iinfo(np.int64).max                   # no threshold until s_cfg says so
        self.departure = 0
        self.block = 0
        self.outstanding = 0
        self.next_tx = 0
        self.rr = 0                                             # the round-robin start for arrivals
        self.counts = {"blocks": 0, "notified": 0, "dropped": 0}
        self.energies: list[np.ndarray] = []                    # per block, for tests and traces

    # -- the ring's layout (RingLayout's) -----------------------------------------------------------
    chan_words = property(lambda self: self.layout.chan_words)
    slot_words = property(lambda self: self.layout.slot_words)
    bank_words = property(lambda self: self.layout.bank_words)

    def bank_of(self, channel: int) -> int:
        return self.layout.bank_of(channel)

    def chan_addr(self, slot: int, channel: int) -> int:
        return self.layout.chan_addr(slot, channel)

    def header_addr(self, slot: int) -> int:
        return self.layout.header_addr(slot)

    # -- one block -------------------------------------------------------------------------------
    def run_iter(self):
        yield from wait_any(self.s_samp, begun=True)       # the block's first word is here
        t0 = self.env.now
        n, slot = self.block, self.block % self.R
        self.ring_hdr.write(self.header_addr(slot), self.layout.header_word(n)[0])  # the header first

        nsamp = self.C * self.B * self.n_rx
        x = yield from self.s_samp.get_array(CInt16, nsamp)  # the whole block, delivered
        v = x.val.reshape(self.B, self.C, self.n_rx)
        re, im = v["re"].astype(np.int64), v["im"].astype(np.int64)
        energy = (re * re + im * im).sum(axis=(0, 2))        # exact, per channel
        self.energies.append(energy)
        for j in range(self.C):                              # the samples, overlapped with arrival
            words = self.layout.block_words(re[:, j, :], im[:, j, :])
            yield from self.ring[self.bank_of(j)].write_pipelined(words, self.chan_addr(slot, j), t_start=t0)

        yield self.env.timeout(self.end_cycles * self.clk.period)
        yield from self._end_of_block(n, slot, energy)
        self.block += 1

    def _end_of_block(self, n: int, slot: int, energy: np.ndarray):
        # 1. the controller's answers: each ends a channel's pending state and returns a credit
        while True:
            msg = yield from self.s_state.get_schema_nb(StateMsg)
            if msg is None:
                break
            j = int(msg.channel)       # an index (leaves hardware semantics)
            self.state[j] = ChanState.ACTIVE if msg.state == ChState.ACTIVE else ChanState.ABSENT
            self.tx_of[j] = -1
            self.since[j] = self.blk_of[j] + 1
            self.outstanding -= 1
        # 2. the thresholds, if the host committed new ones
        while True:
            cfg = yield from self.s_cfg.get_schema_nb(Thresholds)
            if cfg is None:
                break
            self.arrival, self.departure = int(cfg.arrival), int(cfg.departure)
        # 3. which channels to notify, and for which block: departures first, then arrivals
        #    round-robin.  Without catch-up, the current block; with it, the earliest block since the
        #    channel's last job whose energy crossed its state's threshold, kept in the ring.
        hit = {j: self._crossing(j, n) for j in range(self.C) if self.state[j] != ChanState.PENDING}
        departs = [j for j in range(self.C)
                   if self.state[j] == ChanState.ACTIVE and hit.get(j) is not None]
        arrivals = [j for j in ((self.rr + i) % self.C for i in range(self.C))
                    if self.state[j] == ChanState.ABSENT and hit.get(j) is not None]
        for j, b in hit.items():
            if b is None:
                self.since[j] = n + 1                     # nothing crossed: compared up to n
        self.rr = (self.rr + 1) % self.C
        for kind, chans in ((Kind.DEPARTURE, departs), (Kind.ARRIVAL, arrivals)):
            for j in chans:
                b = hit[j]
                if self.outstanding >= self.n_cred:
                    self.counts["dropped"] += 1
                    continue
                tx = self.next_tx & 0xFFFF
                self.next_tx += 1
                yield from self.m_notif.write(Notification(
                    tx_id=tx, block=b, channel=j, kind=kind, slot=b % self.R,
                    energy=int(self.energies[b][j])))
                self.state[j], self.tx_of[j], self.blk_of[j] = ChanState.PENDING, tx, b
                self.outstanding += 1
                self.counts["notified"] += 1
        self.counts["blocks"] += 1
        yield from self.m_count.write(Counters(**self.counts))

    def _crossing(self, j: int, n: int) -> int | None:
        """The block to notify channel *j* for at the end of block *n*, or ``None``.  In hardware a bit
        per block and channel (did it cross each threshold), ``R`` deep."""
        first = max(int(self.since[j]), n - (self.R - 2)) if self.catch_up else n
        for b in range(first, n + 1):
            e = int(self.energies[b][j])
            if (e < self.departure) if self.state[j] == ChanState.ACTIVE else (e >= self.arrival):
                return b
        return None


# --- a bench: the kernel alone, its streams and its ring ------------------------------------------


@dataclass
class CaptureBench:
    """The capture kernel with stand-ins at its streams and ``T2pBram`` banks on its ring ports --
    or, with ``ring="window"``, BRAM windows (``MemSlaveBramWindow``, port B the kernel's, port A
    unused here): the binding the front end's device makes (``plans/bram_window_port_b.md``).

    ``answer(notification) -> ChState | None`` is the controller stand-in: the state it answers a
    notification with, at once, or ``None`` to leave it unanswered (its credit held).  The source writes
    each block as one burst; ``block_cycles`` paces the blocks (0: as fast as the link takes them).
    """

    kernel_kw: dict = field(default_factory=dict)
    link_depth: int = 64
    ring: str = "t2p"

    def __post_init__(self) -> None:
        from waveflow.hw.bram import BramIF, T2pBram
        from waveflow.hw.interface import StreamIF
        from waveflow.hw.mm_bram import MemSlaveBramWindow
        from waveflow.simulation.simulation import Simulation

        self.sim = Simulation()
        self.clk = Clock(freq=250e6)
        self.k = CaptureKernel(name="cap", sim=self.sim, **self.kernel_kw)
        k, sim = self.k, self.sim
        wb = 32 * k.n_rx

        def link(name, m, s, bw, depth):
            i = StreamIF(name=name, sim=sim, bitwidth=bw, clk=self.clk, depth=depth)
            i.bind("master", m)
            i.bind("slave", s)

        self.src = FramedStreamIFMaster(name="src", sim=sim, bitwidth=wb)
        self.cfg = FramedStreamIFMaster(name="cfg", sim=sim, bitwidth=MSG_BW)
        self.st = FramedStreamIFMaster(name="st", sim=sim, bitwidth=MSG_BW)
        self.nt = FramedStreamIFSlave(name="nt", sim=sim, bitwidth=MSG_BW)
        self.ct = FramedStreamIFSlave(name="ct", sim=sim, bitwidth=MSG_BW)
        link("l_samp", self.src, k.s_samp, wb, k.C * k.B)
        link("l_cfg", self.cfg, k.s_cfg, MSG_BW, self.link_depth)
        link("l_state", self.st, k.s_state, MSG_BW, self.link_depth)
        link("l_notif", k.m_notif, self.nt, MSG_BW, max(self.link_depth, k.n_cred))
        link("l_count", k.m_count, self.ct, MSG_BW, self.link_depth)
        if self.ring not in ("t2p", "window"):
            raise ValueError(f"CaptureBench: ring must be 't2p' or 'window', got {self.ring!r}")
        self.banks = []
        for b, ep in enumerate(k.ring):
            if self.ring == "t2p":
                mem = T2pBram(name=f"bank{b}", sim=sim, element_type=k.bank_elem, nelem=k.bank_words)
                port = mem.wr_port
            else:
                mem = MemSlaveBramWindow(name=f"bank{b}", sim=sim, mem_dwidth=k.bank_bits,
                                         nelem=k.bank_words, window=k.bank_words * k.bank_bits // 8,
                                         clk=self.clk, port_b_access="write")
                port = mem.b_port
            bi = BramIF(name=f"bi{b}", sim=sim, clk=self.clk)
            bi.bind(ep_name="master", endpoint=ep)
            bi.bind(ep_name="slave", endpoint=port)
            self.banks.append(mem)
        if self.ring == "t2p":
            self.hdr = T2pBram(name="hdr", sim=sim, element_type=k.bank_elem, nelem=k.R)
            port = self.hdr.wr_port
        else:
            self.hdr = MemSlaveBramWindow(name="hdr", sim=sim, mem_dwidth=k.bank_bits, nelem=k.R,
                                          window=k.layout.header_bytes, clk=self.clk,
                                          port_b_access="write")
            port = self.hdr.b_port
        bi = BramIF(name="bi_hdr", sim=sim, clk=self.clk)
        bi.bind(ep_name="master", endpoint=k.ring_hdr)
        bi.bind(ep_name="slave", endpoint=port)
        self.notifications: list[tuple[int, int, Kind, float]] = []   # (block, channel, kind, cycle)
        self.counters: list = []

    def run(self, blocks, thresholds: Thresholds, answer, block_cycles: int = 0, answer_cycles: int = 0):
        """Play *blocks* (``(block, re, im)``), answer notifications with *answer*, run to the end.
        *answer_cycles*: how long the controller stand-in takes to answer each notification (as a job
        would), so a channel stays pending across blocks."""
        sim, k = self.sim, self.k

        def source():
            yield from self.cfg.write(thresholds)
            for n, re, im in blocks:
                t0 = sim.env.now
                yield from self.src.write_array(CInt16, re.size, sample_burst(re, im))
                if block_cycles:
                    rest = t0 + block_cycles * self.clk.period - sim.env.now
                    if rest > 0:
                        yield sim.env.timeout(rest)

        def controller():
            while True:
                m = yield from self.nt.get_schema(Notification)
                self.notifications.append((int(m.block), int(m.channel), m.kind,
                                           sim.env.now * self.clk.freq))
                state = answer(m)
                if answer_cycles:
                    yield sim.env.timeout(answer_cycles * self.clk.period)
                if state is not None:
                    yield from self.st.write(StateMsg(tx_id=m.tx_id, channel=m.channel, state=state))

        def counters():
            while True:
                self.counters.append((yield from self.ct.get_schema(Counters)))

        for proc in (source, controller, counters):
            sim.env.process(proc())
        n = len(blocks)
        per = max(block_cycles, k.C * k.B + END_CYCLES + 8) + answer_cycles
        sim.run_sim(until=(n + 2) * per * self.clk.period)
        return self
