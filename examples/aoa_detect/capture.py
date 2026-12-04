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
s_cfg      in: :class:`Thresholds`, a bus word     a register bank's settings
s_state    in: :class:`StateMsg`                   the controller
m_notif    out: :class:`Notification`              the controller
m_count    out: :class:`Counters`, once a block,   the register bank's status
           a bus word
ring_b<i>  ``BramIFMaster``, write, one per bank   the ring's banks (port B)
ring_hdr   ``BramIFMaster``, write                 the ring's header memory (port B); not the pool's
========== ======================================= =================================================

**The pool** (``store="pool"``, ``plans/aoa_buffer_pool.md``) has no header port: a held buffer is never
written until it is freed, so no reader checks one.  Its two stages are joined by a second message, the
decide stage's :class:`~examples.aoa_detect.schemas.BufAlloc` a block (each channel's buffer for the
next block), inside the kernel.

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

**The register bank's streams** (``s_cfg``, ``m_count``) are a bus word wide, ``bank_bits``: a view's leaf
moves bus words, and the bus is a bank's width (each bank's port A is a bus word).  The controller's
streams (``s_state``, ``m_notif``) are :data:`MSG_BW`.

**Catch-up keeps two bits a block and channel** (``results.md``, *Catch-up notifications*): at each
block's end, after the thresholds are read, whether its energy is below the departure threshold and
whether it is at or above the arrival one -- what the hardware keeps, ``R`` blocks deep, beside the
energies a notification carries.  An earlier block's bits are not re-evaluated against thresholds
changed since.

**At RTL** the body is ``src/aoa_capture_task.h`` (:meth:`CaptureKernel.kernel_task`); a device type --
its ring windows, header window and register bank in one adaptor -- is :func:`capture_kernel`.

**Timing.**  The kernel writes a slot's headers when the block's **first** word arrives (``wait_any``
with ``begun=True``), so a reader of the slot ``R`` blocks earlier sees its header change from that
moment, and its samples as the words arrive (anchored there: the writes overlap the arrival, a word a
cycle).  A reader checks the header before and after its read (``arch.md``, *The ring*).  The end of
the block (the comparisons, the notifications) runs in the decide stage while the next block arrives,
each notification leaving when :data:`END_CYCLES`'s model, measured at RTL, says.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from typing import ClassVar

import numpy as np

from collections import deque

from examples.aoa_detect.ring import CInt16, PoolLayout, RingLayout
from examples.aoa_detect.schemas import (
    BlockEnergy,
    ChState,
    Counters,
    Kind,
    Notification,
    StateMsg,
    Thresholds,
    block_energy,
    buf_alloc,
)
from waveflow.hw.arrayutils import array
from waveflow.hw.bram import BramIFMaster, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF, wait_any
from waveflow.hw.mem_stream import KernelTask

#: The message streams' word width: every message is one 128-bit word.
MSG_BW = 128
#: The end of a block, measured at RTL (``plans/aoa_capture_rtl.md``, Stage 3: Vitis HLS / xsim 2025.1,
#: ``xczu48dr`` at 4 ns, the decide stage of ``src/aoa_capture_task.h``): a notification leaves
#: ``END_CYCLES + ANSWER_CYCLES * (the answers that block's end drained) + its send slot`` cycles after
#: its block's last word, its slot the channel for a departure and ``C + (channel - rr) % C`` for an
#: arrival (the decide stage walks every slot in that order, a cycle each) -- counted to the cycle the
#: notification reaches the controller.  The design's point: one bank, catch-up, 16 credits.  Without
#: catch-up, :data:`END_CYCLES_NO_CATCH_UP` (the window's scan costs 3 cycles).  Fitted on the 46
#: notifications of the ``golden`` scenario and the 4 of ``catchup`` (no residual over a cycle); it was
#: 16, analytic, before.
END_CYCLES = 41
END_CYCLES_NO_CATCH_UP = 38
ANSWER_CYCLES = 1
#: Four banks of 128 bits: the sample loop's last three cycles (each bank finishing its last word)
#: delay the block's message, and so every notification, by this much (fitted on ``golden`` at four
#: banks: 44 + answers + slot).
FOUR_BANK_CYCLES = 3
#: The credits the body is built for change the answers loop's bound, and its fixed cost: measured at
#: 16 (the design's) and 1 (the drops' gate: 39 + answers + slot); another count is taken as 16's.
CREDIT_CYCLES = {16: 0, 1: -2}
#: At ``C = 12``, two words a cycle (``plans/aoa_site_c12_rtl.md``, Part A; Vitis HLS / xsim 2025.1,
#: ``xczu48dr`` at 4 ns): the same model, its constants refitted on the 21 notifications of each of the
#: ``site`` runs and the one of ``site_nocredit`` (``capture_system``; every notification within a cycle,
#: 20 of each 21 exact).  The cost grows with ``C``: without catch-up 53 against 38 -- the bits and scan
#: loops a cycle a channel (+4 each) and the notify loop's pipeline 8 stages deeper (its slots modulo
#: 12, not a mask) -- and with catch-up 67 against 41, the window scan at II = 2 (a carried dependence on
#: its ``hit`` flags; II = 1 at ``C = 8``).  Four banks of 256 bits add one cycle (the sample loop's one
#: extra beat), one credit takes one off.  Fitted on the ungated decide stage; the sector-gated one the C = 12
#: tops build (``_g1``) keeps them: every notification of its ten gated runs within a cycle.
#: **One cycle more from 2026-12-03** (67 -> 68, 53 -> 54; ``plans/aoa_buffer_pool.md``, *The capture's word
#: energy at 4 ns*): the C = 12 sample loops sum each word's energy in a registered tree (``word_energy_tree``),
#: their iteration 6 cycles against 5 (csynth 2025.1), so the block's message, and every notification, a cycle
#: later at RTL.
END_CYCLES_C12 = {True: 68, False: 54}
#: **The ring's catch-up window scan grows with R** (``plans/aoa_buffer_pool.md``, *At RTL: the paper's two
#: designs*; csynth 2025.1): 28 cycles at R = 8, where :data:`END_CYCLES_C12` was measured, 16 at R = 4 -- 3 a
#: slot plus 4. The whole DUT at R = 4 confirmed it: every notification 12 cycles sooner at RTL than the
#: R = 8 constant gave. Without catch-up the scan is 14 at every R; at R = 2 it is 15 (csynth 2025.1, read by
#: the lab 2026-12-01: the loop's depth grows 2, 3, 4 with R and its II goes to 2 at R = 8, so it is not
#: linear in R). From model v8 (the user's decision, 2026-12-01; R = 2's value measured 2026-12-02).
RING_CU_SCAN_C12 = {2: 15, 4: 16, 8: 28}
FOUR_BANK_C12_CYCLES = 1
CREDIT_C12_CYCLES = {16: 0, 1: -1}
#: The buffer pool's end of the block at ``C = 12`` (``plans/aoa_buffer_pool.md``, *At RTL*; Vitis HLS / xsim
#: 2025.1, ``xczu48dr`` at 4 ns): the same model -- a base, a cycle an answer drained, a cycle a send slot,
#: +1 at 4 x 256 (:data:`FOUR_BANK_C12_CYCLES`), no credit term (the pool has none) -- its base measured on the
#: pool's decide body (``aoa_capture_decide_pool_task``): 9 cycles under the ring's 53 without catch-up (no
#: scan loop, its bits a cycle, its send slots without a remainder by 12; an allocation pass of 2 C cycles
#: before them).  Fitted on the 362 notifications of the six paced runs and the 192 of the two back to
#: back (``capture_system``'s ``siteg``, ``churn12``, ``full12``, ``tight12``, both bank counts): every one
#: within a cycle, 496 of 554 exact (the rest a cycle later at RTL).  Its BufAlloc leaves just before the
#: first send slot -- at RTL the next block's samples could take it 45 cycles after the last word with no
#: answer drained, 56 with twelve (one more at 4 x 256), against this model's 43 and 55.  One cycle more from
#: 2026-12-03 (44 -> 45): the sample loop's energy tree, as :data:`END_CYCLES_C12` -- the BufAlloc too (46 and 57
#: at RTL, the model's 44 and 56), every notification of the 20 pool runs at the cycle it had against pysim.
END_CYCLES_POOL_C12 = 45
#: The pool with catch-up (``plans/aoa_buffer_pool.md``, *At RTL*, *The pool's catch-up*; Vitis HLS / xsim 2025.1):
#: :data:`END_CYCLES_POOL_C12`'s model and these cycles more, by ``(n_banks, R)`` -- the holds' pass (12 cycles,
#: 13 at 2 x 512 from R = 4 and at 4 x 256 from R = 2) before the BufAlloc, and the allocation loop as deep as
#: the free lists make it (csynth: its depth 2 to 4).  Re-measured 2026-12-01 after the catch-up fix (a channel
#: caught up at a block's end may hold that block): its holds loop a stage deeper at (2, 4), (2, 8) and
#: (4, 2), 16 -> 17 there, the rest as before.  On the twelve catch-up runs (``capture_system``'s ``siteg``,
#: ``hold12`` at R = 2, 4, 8, ``nohold12`` at R = 1 and ``pulse12`` at R = 2, both bank counts): every one of
#: the 82 notifications within a cycle, 58 exact (the first of each run a cycle later, as without catch-up; a
#: caught-up departure of stream 1, ``hold12``'s at block 2 and ``pulse12``'s at 2, 6 and 10, a cycle earlier).
POOL_CU_C12_CYCLES = {(2, 1): 15, (2, 2): 15, (2, 4): 17, (2, 8): 17,
                      (4, 1): 14, (4, 2): 17, (4, 4): 17, (4, 8): 17}
#: The link between the capture's two stages: one :class:`BlockEnergy` a block, two words.
BLK_BW = 512


def blk_bits(C: int) -> int:
    """The stages' link width at *C* channels: :data:`BLK_BW` at 8; at 12, 1,024 bits, so that the block's
    message (``block_energy(12)``, 608 bits) is one word -- at 512 bits its reader walks two words with
    the energies at a variable index, the decide stage's slowest path (an estimate of 4.13 ns against
    4, Vitis HLS 2025.1, ``plans/aoa_site_c12_rtl.md``'s record)."""
    return BLK_BW if int(C) == 8 else 1024


def end_cycles_of(catch_up: bool, n_banks: int, n_cred: int, C: int = 8, store: str = "ring", R: int = 8) -> int:
    """The measured model of a block's end: from its last word to the first send slot (:data:`END_CYCLES`
    by variant at ``C = 8``, :data:`END_CYCLES_C12` at 12, :data:`END_CYCLES_POOL_C12` for the pool and
    :data:`POOL_CU_C12_CYCLES` more by ``(n_banks, R)`` with its catch-up; xsim 2025.1).  Another ``C`` has no
    measurement and takes 8's."""
    if int(C) == 12 and store == "pool":     # the buffer pool's (no credits); with catch-up by (banks, R)
        return (END_CYCLES_POOL_C12 + (FOUR_BANK_C12_CYCLES if n_banks == 4 else 0)
                + (POOL_CU_C12_CYCLES[(int(n_banks), int(R))] if catch_up else 0))
    if int(C) == 12:
        scan = (RING_CU_SCAN_C12.get(int(R), RING_CU_SCAN_C12[8]) - RING_CU_SCAN_C12[8]) if catch_up else 0
        return (END_CYCLES_C12[bool(catch_up)] + scan + (FOUR_BANK_C12_CYCLES if n_banks == 4 else 0)
                + CREDIT_C12_CYCLES.get(int(n_cred), 0))
    base = END_CYCLES if catch_up else END_CYCLES_NO_CATCH_UP
    return base + (FOUR_BANK_CYCLES if n_banks == 4 else 0) + CREDIT_CYCLES.get(int(n_cred), 0)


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
class _CaptureStage(FreeRunMod):
    """What both stages of the capture kernel are built with: the sizes, the credits, catch-up."""

    C: int = 8
    n_rx: int = 16
    B: int = 256
    R: int = 8
    n_banks: int = 4
    #: Sample words a cycle on ``s_samp`` and into the ring (``ring.RingLayout.wpc``): 2 at ``C = 12``.
    wpc: int = 1
    n_cred: int = 16
    catch_up: bool = False
    #: Sector gating of arrivals (``golden.sector_gate``): ``n_sect`` sectors, ``gate_shift`` (``None``: off).
    n_sect: int = 1
    gate_shift: int | None = None
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: From a block's last word to its end's first send slot: ``None``, the measured model
    #: (:func:`end_cycles_of`); a number, an override (a study's perturbation, ``system.AoaSystem``).
    #: pysim only -- the HLS body is what it is.
    end_cycles: float | None = None
    #: ``"ring"``: the ring of ``R`` slots (``arch.md``); ``"pool"``: the same memories as a pool of
    #: single-channel buffers, a notified block's buffer held until its answer (``ring.PoolLayout``,
    #: ``plans/aoa_buffer_pool.md``).  No header; its credits are its free buffers, ``n_cred`` unused.
    #: Its HLS bodies are built at ``C = 12``, two words a cycle, with catch-up and without.  Its catch-up
    #: holds, while a channel is pending, the buffer of the first block that crossed
    #: the threshold its job's likely outcome would watch (below the departure one for a search, at or
    #: above the arrival one for a check), and notifies it when the answer makes it count.
    store: str = "ring"
    #: The pool's catch-up: how many blocks a pending channel may hold, a chain each the first after the
    #: previous to cross the threshold the next job would watch (``plans/aoa_buffer_pool.md``, *More than
    #: one held block*).  1 is the design (its HLS body); more is a pysim study of the error-delay trade.
    pool_holds: int = 1

    def _sizes(self) -> None:
        if self.store not in ("ring", "pool"):
            raise ValueError(f"{self.name}: store must be 'ring' or 'pool', got {self.store!r}")
        Lay = PoolLayout if self.store == "pool" else RingLayout
        self.layout = Lay(C=self.C, n_rx=self.n_rx, B=self.B, R=self.R, n_banks=self.n_banks,
                          wpc=self.wpc)
        self.alloc_type = buf_alloc(self.C)
        self.bank_bits = self.layout.bank_bits
        self.blk_type = block_energy(self.C)
        self.blk_bw = blk_bits(self.C)

    #: The configurations an HLS body is built for: ``(C, wpc) -> bank counts``.  ``C = 8`` a word a
    #: cycle into one 512-bit bank or four of 128; ``C = 12`` (the three-sector site) two words a cycle
    #: into two banks of 512 or four of 256 (``plans/aoa_site_c12_rtl.md``).
    HLS_BODIES: ClassVar[dict] = {(8, 1): (1, 4), (12, 2): (2, 4)}

    def _check_hls(self) -> None:
        if self.store == "pool" and (int(self.C), int(self.wpc)) != (12, 2):
            raise ValueError(f"{self.name}: the pool's HLS bodies are built at C = 12, two words a cycle "
                             f"(plans/aoa_buffer_pool.md), got C = {self.C}, wpc = {self.wpc}")
        if self.store == "pool" and self.catch_up and self.pool_holds != 1:
            raise ValueError(f"{self.name}: the pool's catch-up body holds one block a channel, "
                             f"got pool_holds = {self.pool_holds}")
        banks = self.HLS_BODIES.get((int(self.C), int(self.wpc)))
        if self.n_rx != 16 or banks is None or self.n_banks not in banks:
            raise ValueError(f"{self.name}: the HLS bodies are built for n_rx = 16 and (C, words a cycle, "
                             f"banks) in {self.HLS_BODIES}, got C = {self.C}, n_rx = {self.n_rx}, "
                             f"wpc = {self.wpc}, n_banks = {self.n_banks}")
        if self.wpc == 1:
            self.layout.check_t2p()        # C = 8: a bank a power of two deep, nothing padded


@dataclass
class CaptureSamples(_CaptureStage):
    """The capture's first stage, a firing a block: the samples into the ring (the slot's header
    with the block's first word), each channel's energy summed in the same pass, and the block's
    :class:`BlockEnergy` to the decide stage when its last word is in."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self._sizes()
        self.s_samp = FramedStreamIFSlave(name=f"{self.name}_s_samp", sim=self.sim,
                                          bitwidth=32 * self.n_rx * self.wpc)
        self.add_endpoint(self.s_samp)
        self.bank_elem = word_element(self.bank_bits)
        self.ring_hdr = None              # the pool writes no header
        if self.store == "ring":
            self.ring_hdr = BramIFMaster(name=f"{self.name}_ring_hdr", sim=self.sim,
                                         element_type=self.bank_elem, nelem=self.R, access="write")
            self.add_endpoint(self.ring_hdr)
        self.ring = []
        for b in range(self.n_banks):
            ep = BramIFMaster(name=f"{self.name}_ring_b{b}", sim=self.sim, element_type=self.bank_elem,
                              nelem=self.layout.mem_words, access="write")
            setattr(self, f"ring_b{b}", ep)
            self.add_endpoint(ep)
            self.ring.append(ep)
        self.m_blk = FramedStreamIFMaster(name=f"{self.name}_m_blk", sim=self.sim, bitwidth=self.blk_bw)
        self.add_endpoint(self.m_blk)
        self.block = 0
        self.energies: list[np.ndarray] = []                    # per block, for tests and traces
        if self.store == "pool":
            # the buffer each channel writes, from the decide stage's BufAlloc a block
            self.s_alloc = FramedStreamIFSlave(name=f"{self.name}_s_alloc", sim=self.sim, bitwidth=MSG_BW)
            self.add_endpoint(self.s_alloc)
            self.cur = np.arange(self.C, dtype=np.int64)
            #: Blocks whose first word came before the previous block's allocation (the sample path
            #: would wait in hardware): expected 0, the decide stage ends well inside the block gap.
            self.alloc_late = 0

    def kernel_task(self) -> KernelTask:
        """``aoa_capture_samples_<n>b_task`` (``src/aoa_capture_task.h``): a body a bank count; at two
        words a cycle ``aoa_capture_samples_<n>b_w2_task``, its banks padded to a power of two
        (``RingLayout.mem_words``).  The pool's, ``aoa_capture_samples_<n>b_w2_pool_task``: each channel
        into the buffer its block's :class:`BufAlloc` names (``s_alloc``), no header."""
        self._check_hls()
        if self.store == "pool":
            return KernelTask(task_fn=f"aoa_capture_samples_{self.n_banks}b_w2_pool_task",
                              header="aoa_capture_task.h",
                              signature=("s_samp", "s_alloc", *(f"ring_b{b}" for b in range(self.n_banks)),
                                         "m_blk"),
                              template_args=(self.C, self.B, self.R), framed=("s_samp", "s_alloc", "m_blk"))
        name = f"aoa_capture_samples_{self.n_banks}b" + ("_w2" if self.wpc == 2 else "") + "_task"
        return KernelTask(task_fn=name,
                          header="aoa_capture_task.h",
                          signature=("s_samp", "ring_hdr", *(f"ring_b{b}" for b in range(self.n_banks)),
                                     "m_blk"),
                          template_args=(self.C, self.B, self.R), framed=("s_samp", "m_blk"))

    def run_iter(self):
        lay = self.layout
        yield from wait_any(self.s_samp, begun=True)       # the block's first word is here
        t0 = self.env.now
        n, slot = self.block, self.block % self.R
        pool = self.store == "pool"
        if pool:
            if n > 0:
                m = yield from self.s_alloc.get_schema_nb(self.alloc_type)
                if m is None:
                    self.alloc_late += 1
                    m = yield from self.s_alloc.get_schema(self.alloc_type)
                assert int(m.block) == n - 1, (int(m.block), n)
                self.cur = np.asarray(m.buf, dtype=np.int64).reshape(-1)
        else:
            self.ring_hdr.write(lay.header_addr(slot), lay.header_word(n)[0])  # the header first
        nsamp = self.C * self.B * self.n_rx
        x = yield from self.s_samp.get_array(CInt16, nsamp)  # the whole block, delivered
        v = x.val.reshape(self.B, self.C, self.n_rx)
        re, im = v["re"].astype(np.int64), v["im"].astype(np.int64)
        energy = (re * re + im * im).sum(axis=(0, 2))        # exact, per channel
        self.energies.append(energy)
        for j in range(self.C):                              # the samples, overlapped with arrival
            words = lay.block_words(re[:, j, :], im[:, j, :])
            a = lay.chan_addr(int(self.cur[j]) if pool else slot, j)
            yield from self.ring[lay.bank_of(j)].write_pipelined(words, a, t_start=t0)
        arr = self.blk_type.elements["energy"]["schema"]
        yield from self.m_blk.write(self.blk_type(block=n, energy=arr(energy.astype(np.int64))))
        self.block += 1


@dataclass
class CaptureDecide(_CaptureStage):
    """The capture's second stage, a firing a block's :class:`BlockEnergy`: the end of the block --
    the answers, the thresholds, the block's two bits, the notifications, the counters -- while the
    next block's samples arrive.  Its timing is :data:`END_CYCLES`'s model, measured at RTL."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self._sizes()
        if self.end_cycles is None:
            self.end_cycles = end_cycles_of(self.catch_up, self.n_banks, self.n_cred, self.C, self.store, self.R)
        self.s_blk = FramedStreamIFSlave(name=f"{self.name}_s_blk", sim=self.sim, bitwidth=self.blk_bw)
        self.s_cfg = FramedStreamIFSlave(name=f"{self.name}_s_cfg", sim=self.sim,
                                         bitwidth=self.bank_bits)
        self.s_state = FramedStreamIFSlave(name=f"{self.name}_s_state", sim=self.sim, bitwidth=MSG_BW)
        self.m_notif = FramedStreamIFMaster(name=f"{self.name}_m_notif", sim=self.sim, bitwidth=MSG_BW)
        self.m_count = FramedStreamIFMaster(name=f"{self.name}_m_count", sim=self.sim,
                                            bitwidth=self.bank_bits)
        for ep in (self.s_blk, self.s_cfg, self.s_state, self.m_notif, self.m_count):
            self.add_endpoint(ep)
        if self.store == "pool":
            self.m_alloc = FramedStreamIFMaster(name=f"{self.name}_m_alloc", sim=self.sim, bitwidth=MSG_BW)
            self.add_endpoint(self.m_alloc)
            lay = self.layout
            self.cur = np.arange(self.C, dtype=np.int64)          # each channel's buffer being written
            self.free = [deque(g for g in range(self.C, lay.n_bufs) if g % self.n_banks == b)
                         for b in range(self.n_banks)]
            self.buf_of = np.full(self.C, -1, dtype=np.int64)     # the buffer a pending channel holds
            # catch-up: the blocks held while pending (``holds``, at most ``pool_holds``; one in the
            # design), its job's kind, and whether the answer made the first count (notified at this
            # block's end).  A channel caught up at a block's end may hold that block itself: it is
            # after the new job's block and still in its buffer (``plans/aoa_buffer_pool.md``, *Why
            # the pool with catch-up misses about 2%*).
            self.cu_ready = np.zeros(self.C, dtype=bool)
            self.kind_of = np.full(self.C, -1, dtype=np.int64)
            #: catch-up holds wanted with no buffer free (the block is then not held)
            self.pool_counts = {"held": 0, "caught_up": 0, "no_hold": 0}
            self.holds = [[] for _ in range(self.C)]      # catch-up's held blocks: (block, buffer)
            #: Per block, at its end: each channel's buffer for the next block (its BufAlloc's), and the
            #: cycles from the block's last word to its BufAlloc -- for tests.
            self.allocs: list[np.ndarray] = []
            self.alloc_after: list[float] = []
            self.last_at: list[float] = []        # each block's last word, in cycles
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
        self.energies: list[np.ndarray] = []                    # per block, as received
        #: Per block, at its end: (below the departure threshold, at or above the arrival one), per
        #: channel -- the two bits catch-up keeps.
        self.bits: list[tuple[np.ndarray, np.ndarray]] = []

    def kernel_task(self) -> KernelTask:
        """``aoa_capture_decide_task`` (``src/aoa_capture_task.h``), templated on the credits, catch-up
        and the register bank's word; with the sector gate of arrivals (``gate_shift`` set,
        ``golden.sector_gate``) ``aoa_capture_decide_g_task``, templated on ``n_sect`` and ``gate_shift``
        besides.  The pool's, ``aoa_capture_decide_pool_task``: templated on the banks and the buffers
        (``PoolLayout.n_bufs``) instead of the credits, catch-up and ``R``, the gate always in its arguments
        (``NSECT`` 1, ``GSHIFT`` -1: none), and its :class:`BufAlloc` out on ``m_alloc``; with catch-up
        ``aoa_capture_decide_pool_cu_task``, the same arguments (the holds' state its own)."""
        self._check_hls()
        args = (self.C, self.R, self.n_cred, int(bool(self.catch_up)), self.bank_bits)
        gated = self.gate_shift is not None and self.n_sect > 1
        if gated and self.C % self.n_sect:
            raise ValueError(f"{self.n_sect} sectors do not divide C = {self.C}")
        if self.store == "pool":
            ports = ("s_blk", "s_cfg", "s_state", "m_notif", "m_count", "m_alloc")
            return KernelTask(task_fn="aoa_capture_decide_pool_cu_task" if self.catch_up
                              else "aoa_capture_decide_pool_task", header="aoa_capture_task.h",
                              signature=ports,
                              template_args=(self.C, self.n_banks, self.layout.n_bufs, self.bank_bits)
                              + ((self.n_sect, int(self.gate_shift)) if gated else (1, -1)),
                              framed=ports)
        return KernelTask(task_fn="aoa_capture_decide_g_task" if gated else "aoa_capture_decide_task",
                          header="aoa_capture_task.h",
                          signature=("s_blk", "s_cfg", "s_state", "m_notif", "m_count"),
                          template_args=args + ((self.n_sect, int(self.gate_shift)) if gated else ()),
                          framed=("s_blk", "s_cfg", "s_state", "m_notif", "m_count"))

    def run_iter(self):
        blk = yield from self.s_blk.get_schema(self.blk_type)
        # The block's last word came in the message's own transfer (a word a cycle) ago.
        t_last = self.env.now - self.blk_type.nwords_per_inst(self.blk_bw) * self.clk.period
        n = int(blk.block)
        energy = np.asarray(blk.energy, dtype=np.int64).reshape(-1)
        self.energies.append(energy)
        yield from self._end_of_block(n, n % self.R, energy, t_last)
        self.block += 1

    def _end_of_block(self, n: int, slot: int, energy: np.ndarray, t_last: float):
        # 1. the controller's answers: each ends a channel's pending state and returns a credit
        drained = 0
        while True:
            msg = yield from self.s_state.get_schema_nb(StateMsg)
            if msg is None:
                break
            drained += 1
            j = int(msg.channel)       # an index (leaves hardware semantics)
            self.state[j] = ChanState.ACTIVE if msg.state == ChState.ACTIVE else ChanState.ABSENT
            self.tx_of[j] = -1
            self.since[j] = self.blk_of[j] + 1
            self.outstanding -= 1
            if self.store == "pool":                              # the answer frees the buffer
                self.free[self.layout.bank_of(j)].append(int(self.buf_of[j]))
                self.buf_of[j] = -1
                if self.holds[j]:                                 # catch-up: does the held block count?
                    new = self.state[j]
                    if (new == ChanState.ACTIVE) == (self.kind_of[j] == Kind.ARRIVAL):
                        self.cu_ready[j] = True
                    else:
                        for _b, g in self.holds[j]:
                            self.free[self.layout.bank_of(j)].append(int(g))
                        self.holds[j] = []
        # 2. the thresholds, if the host committed new ones
        while True:
            cfg = yield from self.s_cfg.get_schema_nb(Thresholds)
            if cfg is None:
                break
            self.arrival, self.departure = int(cfg.arrival), int(cfg.departure)
        # ... and this block's two bits, against them
        from examples.aoa_detect.golden import sector_gate

        self.bits.append((energy < self.departure,
                          (energy >= self.arrival) & sector_gate(energy, self.n_sect, self.gate_shift)))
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
        rr, self.rr = self.rr, (self.rr + 1) % self.C
        # The model counts to the controller: each notification is written its own transfer (a word)
        # earlier.
        words = Notification.nwords_per_inst(MSG_BW)
        t0 = t_last + (self.end_cycles + ANSWER_CYCLES * drained - words) * self.clk.period
        pool = self.store == "pool"
        plan = []                       # the notifications to send: (kind, channel, block, slot)
        for kind, chans in ((Kind.DEPARTURE, departs), (Kind.ARRIVAL, arrivals)):
            for j in chans:
                b = hit[j]
                if pool and self.cu_ready[j] and self.holds[j] and b == self.holds[j][0][0]:
                    slot = int(self.holds[j].pop(0)[1])           # the held block: its own buffer
                    self.buf_of[j] = slot
                    self.cu_ready[j] = False
                    self.pool_counts["caught_up"] += 1
                elif pool:                                        # a free buffer in the channel's bank
                    fl = self.free[self.layout.bank_of(j)]
                    if not fl:
                        self.counts["dropped"] += 1               # state unchanged; the buffer reused
                        continue
                    slot, self.cur[j] = int(self.cur[j]), fl.popleft()
                    self.buf_of[j] = slot
                elif self.outstanding + len(plan) >= self.n_cred:
                    self.counts["dropped"] += 1
                    continue
                else:
                    slot = b % self.R
                plan.append((kind, j, b, slot))
        if pool and self.catch_up:      # hold the first block a pending channel's answer may need
            late = {j: kind for kind, j, b, _s in plan if b < n}   # caught up: block n is after its job
            for j in range(self.C):
                if j in late:
                    k = late[j]
                elif self.state[j] != ChanState.PENDING or n <= self.blk_of[j]:
                    continue
                else:
                    k = self.kind_of[j]
                h = len(self.holds[j])
                if h >= self.pool_holds or (h and n <= self.holds[j][-1][0]):
                    continue
                watch = 0 if k == Kind.ARRIVAL else 1             # the threshold the job's answer watches
                if not self.bits[n][watch if h % 2 == 0 else 1 - watch][j]:
                    continue
                fl = self.free[self.layout.bank_of(j)]
                if not fl:
                    self.pool_counts["no_hold"] += 1
                    continue
                self.holds[j].append((n, int(self.cur[j])))
                self.cur[j] = fl.popleft()
                self.pool_counts["held"] += 1
        if pool:                        # the next block's buffers, before its first word
            if t0 > self.env.now:
                yield self.env.timeout(t0 - self.env.now)
            arr = self.alloc_type.elements["buf"]["schema"]
            self.allocs.append(self.cur.copy())
            self.alloc_after.append((self.env.now - t_last) * self.clk.freq)
            self.last_at.append(t_last * self.clk.freq)
            yield from self.m_alloc.write(self.alloc_type(block=n, buf=arr(self.cur.astype(np.int64))))
        for kind, j, b, slot in plan:
            at = t0 + (j if kind == Kind.DEPARTURE else self.C + (j - rr) % self.C) * self.clk.period
            if at > self.env.now:                     # its send slot (END_CYCLES)
                yield self.env.timeout(at - self.env.now)
            tx = self.next_tx & 0xFFFF
            self.next_tx += 1
            yield from self.m_notif.write(Notification(
                tx_id=tx, block=b, channel=j, kind=kind, slot=slot,
                energy=int(self.energies[b][j])))
            self.state[j], self.tx_of[j], self.blk_of[j] = ChanState.PENDING, tx, b
            if pool:
                self.kind_of[j] = int(kind)
            self.outstanding += 1
            self.counts["notified"] += 1
        self.counts["blocks"] += 1
        yield from self.m_count.write(Counters(**self.counts))

    @property
    def cu_buf(self) -> np.ndarray:
        """Each channel's first held buffer (-1: none)."""
        return np.array([h[0][1] if h else -1 for h in self.holds], dtype=np.int64)

    @property
    def cu_blk(self) -> np.ndarray:
        """Each channel's first held block (-1: none)."""
        return np.array([h[0][0] if h else -1 for h in self.holds], dtype=np.int64)

    def _crossing(self, j: int, n: int) -> int | None:
        """The block to notify channel *j* for at the end of block *n*, or ``None``.  In hardware a bit
        per block and channel (did it cross each threshold), ``R`` deep."""
        if self.store == "pool":        # the held block if its answer made it count, else this block
            if self.catch_up and self.cu_ready[j]:
                return int(self.holds[j][0][0])
            first = n
        else:
            first = max(int(self.since[j]), n - (self.R - 2)) if self.catch_up else n
        below = self.state[j] == ChanState.ACTIVE
        for b in range(first, n + 1):
            if self.bits[b][0 if below else 1][j]:
                return b
        return None


@dataclass
class CaptureKernel(_CaptureStage):
    """The capture and power detector: a composite of two stages joined by one :class:`BlockEnergy` a
    block -- :class:`CaptureSamples` (the samples, the ring, the energies) and :class:`CaptureDecide`
    (the end of the block) -- so the end of one block overlaps the next block's samples and the sample
    path never waits on it.  Its ports are its stages'; its state is read through them."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_capture"
    #: Each stream port its endpoint's width in the csynth top: the samples 512 bits, the register
    #: bank's a bus word, the controller's 128 (``plans/stream_width_and_views.md``, Part A).
    endpoint_port_widths: ClassVar[bool] = True
    #: What a fresh copy (a system's csynth spec) is built with: every structural field.
    build_fields: ClassVar[tuple] = ("C", "n_rx", "B", "R", "n_banks", "wpc", "n_cred", "catch_up", "store")
    #: Notifications outstanding at most (``n_cred``); catch-up: when a channel's answer comes,
    #: notify the earliest block since its job whose energy crossed the threshold of its new state, if
    #: that block is still in the ring (``results.md``, the blind time).

    def __post_init__(self) -> None:
        super().__post_init__()
        self._sizes()
        if self.end_cycles is None:
            self.end_cycles = end_cycles_of(self.catch_up, self.n_banks, self.n_cred, self.C, self.store, self.R)
        kw = dict(sim=self.sim, clk=self.clk, C=self.C, n_rx=self.n_rx, B=self.B, R=self.R,
                  n_banks=self.n_banks, wpc=self.wpc, n_cred=self.n_cred, catch_up=self.catch_up,
                  n_sect=self.n_sect, gate_shift=self.gate_shift, end_cycles=self.end_cycles,
                  store=self.store, pool_holds=self.pool_holds)
        self.samples = CaptureSamples(name=f"{self.name}_samples", **kw)
        self.decide = CaptureDecide(name=f"{self.name}_decide", **kw)
        self.add_comp(self.samples)
        self.add_comp(self.decide)
        # One message a block, taken within the next block's END_CYCLES: two deep is one in hand and
        # one arriving.
        link = StreamIF(name=f"{self.name}_blk_if", sim=self.sim, clk=self.clk, bitwidth=blk_bits(self.C),
                        framed=True, depth=2)
        link.bind("master", self.samples.m_blk)
        link.bind("slave", self.decide.s_blk)
        self.add_if(link)
        if self.store == "pool":        # the decide stage's buffer allocation, once a block
            al = StreamIF(name=f"{self.name}_alloc_if", sim=self.sim, clk=self.clk, bitwidth=MSG_BW,
                          framed=True, depth=2)
            al.bind("master", self.decide.m_alloc)
            al.bind("slave", self.samples.s_alloc)
            self.add_if(al)
        rings = [f"ring_b{b}" for b in range(self.n_banks)]
        hdr = ["ring_hdr"] if self.store == "ring" else []        # the pool has none
        self.boundary = ["s_samp", *hdr, *rings, "s_cfg", "s_state", "m_notif", "m_count"]
        self.s_samp, self.ring_hdr, self.ring = self.samples.s_samp, self.samples.ring_hdr, self.samples.ring
        for r in rings:
            setattr(self, r, getattr(self.samples, r))
        d = self.decide
        self.s_cfg, self.s_state, self.m_notif, self.m_count = d.s_cfg, d.s_state, d.m_notif, d.m_count
        self.bank_elem = self.samples.bank_elem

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

    # -- the state, the decide stage's ---------------------------------------------------------------
    energies = property(lambda self: self.decide.energies)
    bits = property(lambda self: self.decide.bits)
    counts = property(lambda self: self.decide.counts)
    block = property(lambda self: self.decide.block)
    state = property(lambda self: self.decide.state)
    since = property(lambda self: self.decide.since)
    outstanding = property(lambda self: self.decide.outstanding)


# --- the device type: the kernel with its views, at RTL ------------------------------------------


def capture_kernel(n_banks: int = 1, catch_up: bool = True, n_cred: int = 16,
                   bram_leaf: str = "mm_bram_port_pipe", R: int = 8, C: int = 8, n_sect: int = 1,
                   gate_shift: int | None = None, store: str = "ring") -> type[CaptureKernel]:
    """The capture kernel type of the front-end device (``plans/aoa_capture_rtl.md``): its
    ``mm_views`` -- a window a bank (port B ``ring_b<b>``, write), the header window (port B
    ``ring_hdr``), and a register bank ``regs`` (``s_cfg`` its settings, :class:`Thresholds`; ``m_count``
    its status, :class:`Counters`) -- in one adaptor, placed by size; port A is *bram_leaf*.  The
    defaults are the design to build: one 512-bit bank, catch-up on.  The csynth'd top is named for what
    its body is built with: ``aoa_capture_<n_banks>b``, ``_cu`` with catch-up, ``_c<n_cred>`` for other
    than 16 credits, ``_r<R>`` for other than 8 slots.  At ``C = 12`` (two words a cycle) the name begins
    ``aoa_capture_c12_`` and each window is the bank padded to a power of two (``RingLayout.mem_words``);
    with the sector gate of arrivals (*n_sect* sectors, *gate_shift*: ``golden.sector_gate``) it ends
    ``_g<gate_shift>``.  The buffer pool (*store* ``"pool"``, ``plans/aoa_buffer_pool.md``): no header window,
    no catch-up, the credits unused -- ``aoa_capture_c12_<n>b_pool_r<R>_g1``.  An instance must keep the
    type's values (refused otherwise): the top's name says them."""
    gate = None if gate_shift is None or int(n_sect) == 1 else int(gate_shift)
    return _capture_kernel(int(n_banks), bool(catch_up), int(n_cred), str(bram_leaf), int(R), int(C),
                           int(n_sect) if gate is not None else 1, gate, str(store))


@cache
def _capture_kernel(n_banks: int, catch_up: bool, n_cred: int, bram_leaf: str,
                    R: int = 8, C: int = 8, n_sect: int = 1, gate_shift: int | None = None,
                    store: str = "ring") -> type[CaptureKernel]:
    from waveflow.hw.mm_device import BramWindow, RegBank

    wpc = 2 if C == 12 else 1
    pool = store == "pool"
    lay = (PoolLayout if pool else RingLayout)(C=C, n_banks=n_banks, R=R, wpc=wpc)
    views = tuple(BramWindow(f"ring{b}", nelem=lay.mem_words, port=f"ring_b{b}", access="write",
                             bram_leaf=bram_leaf) for b in range(n_banks))
    if not pool:                          # the pool writes no header
        views += (BramWindow("hdr", nelem=lay.R, port="ring_hdr", access="write", bram_leaf=bram_leaf),)
    views += (RegBank("regs", cfg_port="s_cfg", status_port="m_count", cfg_type=Thresholds,
                      status_type=Counters),)
    top = ("aoa_capture_" + ("" if C == 8 else f"c{C}_") + f"{n_banks}b" + ("_cu" if catch_up else "")
           + ("_pool" if pool else ("" if n_cred == 16 else f"_c{n_cred}")) + ("" if R == 8 else f"_r{R}")
           + ("" if gate_shift is None else f"_g{gate_shift}"))
    leaf = {"mm_bram_port": "", "mm_bram_port_pipe": "Pipe"}[bram_leaf]
    fixed = {"n_banks": n_banks, "catch_up": catch_up, "n_cred": n_cred, "R": R, "C": C, "wpc": wpc,
             "n_sect": n_sect, "gate_shift": gate_shift, "store": store}

    def __post_init__(self) -> None:
        CaptureKernel.__post_init__(self)
        bad = {k: getattr(self, k) for k, v in fixed.items() if getattr(self, k) != v}
        if bad:
            raise ValueError(f"{type(self).__name__} is built with {fixed}; this instance has {bad}")

    rname = "" if R == 8 else f"R{R}"
    cname = "" if C == 8 else f"Ch{C}"
    gname = "" if gate_shift is None else f"G{gate_shift}"
    pname = "Pool" if pool else ""
    return dataclass(type(f"Capture{cname}{n_banks}b{'Cu' if catch_up else ''}{pname}C{n_cred}{rname}{gname}{leaf}",
                          (CaptureKernel,), {
        "__module__": __name__, "mm_views": views, "cpp_kernel_name": top, "bram_leaf": bram_leaf,
        "__post_init__": __post_init__,
        "__annotations__": {"n_banks": int, "catch_up": bool, "n_cred": int, "R": int, "C": int, "wpc": int,
                            "n_sect": int, "gate_shift": "int | None", "store": str},
        "n_banks": n_banks, "catch_up": catch_up, "n_cred": n_cred, "R": R, "C": C, "wpc": wpc,
        "n_sect": n_sect, "gate_shift": gate_shift, "store": store}))


def kernel_top_spec(n_banks: int = 1, catch_up: bool = True, n_cred: int = 16, R: int = 8, C: int = 8,
                    n_sect: int = 1, gate_shift: int | None = None, store: str = "ring"):
    """The capture's csynth top (``composite_top_spec``), elaborated as the system top elaborates it: a
    fresh kernel of the type, its ring ports bound to twins of the windows a device of its own gives
    it (``bind_window_twins``: each ``latency=`` pragma is its window's), its streams free."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.build.system_top import bind_window_twins
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation

    cls = capture_kernel(n_banks, catch_up, n_cred, R=R, C=C, n_sect=n_sect, gate_shift=gate_shift,
                         store=store)
    held = cls(name=cls.cpp_kernel_name, sim=Simulation())
    build_mm_device(held, sim=held.sim, clk=held.clk, mem_dwidth=held.bank_bits)
    fresh = cls(name=cls.cpp_kernel_name, sim=Simulation())
    bind_window_twins(fresh, held)
    return composite_top_spec(fresh, width=held.bank_bits, port_widths=None)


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
        wb = 32 * k.n_rx * k.wpc                 # the sample stream: wpc sample words a beat

        def link(name, m, s, bw, depth):
            i = StreamIF(name=name, sim=sim, bitwidth=bw, clk=self.clk, depth=depth)
            i.bind("master", m)
            i.bind("slave", s)

        self.src = FramedStreamIFMaster(name="src", sim=sim, bitwidth=wb)
        self.cfg = FramedStreamIFMaster(name="cfg", sim=sim, bitwidth=k.bank_bits)
        self.st = FramedStreamIFMaster(name="st", sim=sim, bitwidth=MSG_BW)
        self.nt = FramedStreamIFSlave(name="nt", sim=sim, bitwidth=MSG_BW)
        self.ct = FramedStreamIFSlave(name="ct", sim=sim, bitwidth=k.bank_bits)
        link("l_samp", self.src, k.s_samp, wb, k.C * k.B // k.wpc)
        link("l_cfg", self.cfg, k.s_cfg, k.bank_bits, self.link_depth)
        link("l_state", self.st, k.s_state, MSG_BW, self.link_depth)
        link("l_notif", k.m_notif, self.nt, MSG_BW, max(self.link_depth, k.n_cred))
        link("l_count", k.m_count, self.ct, k.bank_bits, self.link_depth)
        if self.ring not in ("t2p", "window"):
            raise ValueError(f"CaptureBench: ring must be 't2p' or 'window', got {self.ring!r}")
        self.banks = []
        for b, ep in enumerate(k.ring):
            depth = k.layout.mem_words          # a bank, padded to a power of two at C = 12
            if self.ring == "t2p":
                mem = T2pBram(name=f"bank{b}", sim=sim, element_type=k.bank_elem, nelem=depth)
                port = mem.wr_port
            else:
                mem = MemSlaveBramWindow(name=f"bank{b}", sim=sim, mem_dwidth=k.bank_bits,
                                         nelem=depth, window=depth * k.bank_bits // 8,
                                         clk=self.clk, port_b_access="write")
                port = mem.b_port
            bi = BramIF(name=f"bi{b}", sim=sim, clk=self.clk)
            bi.bind(ep_name="master", endpoint=ep)
            bi.bind(ep_name="slave", endpoint=port)
            self.banks.append(mem)
        self.hdr = None                   # the pool has no header
        if k.ring_hdr is not None:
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
        per = max(block_cycles, k.C * k.B // k.wpc + END_CYCLES + 8) + answer_cycles
        sim.run_sim(until=(n + 2) * per * self.clk.period)
        return self
