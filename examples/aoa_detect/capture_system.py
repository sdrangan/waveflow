"""capture_system.py -- the front-end device in a system for its gates (``plans/aoa_capture_rtl.md``,
Stages 2-3).

The DUT: the front-end device -- the capture kernel (:func:`~examples.aoa_detect.capture.capture_kernel`)
with its ring windows, header window and register bank in one adaptor, port A the full-rate leaf --
on a crossbar with two more kernels: a ``MemWStream`` the testbench uses as the host to write the
thresholds into the register bank and commit them, and a ``MemRStream`` that reads the ring back after
the run, and the counters.  The testbench: the sample source (each block one burst, paced at
``block_cycles``), the controller stand-in on ``m_notif`` and ``s_state``
(:class:`~examples.aoa_detect.controller_script.ControllerScript`, its RTL twin beside it), and the
writer's and the reader's command drivers and the reader's sink::

    samp_drv -> s_samp  +-----------------+ m_notif -> ctl (ControllerScript)
           ctl -> s_state|  the front end  |
                         |  (cap + views)  |<-- the crossbar <-- wr (MemWStream) <- wcmd, wdat
                         +-----------------+                <-- rd (MemRStream) <- rcmd;  rd -> out_snk

**The controller's script.**  :func:`answer_schedule` runs the pysim ``CaptureBench`` with the
scenario's reactive controller and keeps its answers, in the order its notifications came; the stand-in
answers each notification in turn from that table, ``answer_cycles`` after taking it, as the bench's
controller does -- in both backends.  (A driver playing the answers at fixed cycles was the first form:
its gaps count from each word's taking, the capture takes an answer only at a block's end, and at RTL a
held answer pushed the later ones a block late.)

**What is checked** (:func:`check`): the notifications word for word against the reactive bench's (the
golden, for the ``golden`` scenario), the counters (the register bank's last status, read back), and the
ring: every word of the last ``R`` blocks' channel blocks and their headers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from examples.aoa_detect.capture import MSG_BW, CaptureBench, CInt16, capture_kernel, sample_burst
from examples.aoa_detect.schemas import ChState, Counters, Kind, Notification, StateMsg, Thresholds
from waveflow.hw.arrayutils import write_array

#: The clock (``xczu48dr`` at 4 ns).
FREQ = 250e6
#: The pysim crossbar at 250 MHz (``bram_window_contention.XBAR_SETTINGS``, measured at 128 bits).
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
#: Where the device sits on the bus.
DEV_BASE = 0x0
#: The controller's links' depth, as ``CaptureBench``'s.
LINK_DEPTH = 64


@dataclass(frozen=True)
class Scenario:
    """The blocks, the thresholds, the controller (``Notification -> ChState | None``, answering
    ``answer_cycles`` after each notification it takes, one at a time), the pacing."""

    name: str
    blocks: list
    thresholds: Thresholds
    answer: object = field(repr=False)
    block_cycles: int = 2083
    answer_cycles: int = 0
    readback: bool = True


def _golden_answer(g):
    """A controller answering with the golden's decision (``tests/examples/test_aoa_capture.py``'s)."""
    decided = {(d.block, d.channel): d.kind for d in g.decisions}

    def answer(m):
        d = decided.get((int(m.block), int(m.channel)))
        if m.kind == Kind.ARRIVAL:
            return ChState.ACTIVE if d == "arrival" else ChState.ABSENT
        return ChState.ABSENT if d == "departure" else ChState.ACTIVE
    return answer


def scenario(name: str) -> Scenario:
    """``golden``: 24 blocks of seed 5, the golden's thresholds and decisions, answered at once.
    ``catchup``: the pysim catch-up gate's scenario (an emitter on, off, on, off; answers 3,200 cycles
    late).  ``nocredit``: three emitters, never answered (for one credit).  ``endcost``: one emitter
    from block 2, never answered -- the end of the block alone.  Every one paced at 2,083 cycles."""
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.workload import Emitter, Workload, WorkloadConfig

    g = AoaGolden(GoldenConfig())

    def thr():
        return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))

    if name == "golden":
        blocks = list(Workload(WorkloadConfig(seed=5)).blocks(24))
        g.run(blocks)
        return Scenario(name, blocks, thr(), _golden_answer(g))
    if name == "catchup":
        sc = [Emitter(channel=2, start=1, end=3, phi=0.3, eps=-0.05, snr_db=10.0),
              Emitter(channel=2, start=4, end=6, phi=0.3, eps=-0.05, snr_db=10.0)]
        blocks = list(Workload(WorkloadConfig(seed=7), script=sc).blocks(10))
        g.run(blocks)
        return Scenario(name, blocks, thr(), _golden_answer(g), answer_cycles=3200)
    if name == "nocredit":
        sc = [Emitter(channel=c, start=1 + c, end=None, phi=0.1 * c, eps=-0.05, snr_db=10.0)
              for c in (0, 3, 5)]
        blocks = list(Workload(WorkloadConfig(seed=4), script=sc).blocks(10))
        return Scenario(name, blocks, thr(), lambda m: None)
    if name == "endcost":
        sc = [Emitter(channel=1, start=2, end=None, phi=0.0, eps=-0.05, snr_db=10.0)]
        blocks = list(Workload(WorkloadConfig(seed=6), script=sc).blocks(6))
        return Scenario(name, blocks, thr(), lambda m: None, readback=False)
    if name == "gate12":
        # C = 12's sector gate under catch-up (GATE12_TONES): answers 3,200 cycles late
        return Scenario(name, gate12_blocks(), Thresholds(arrival=GATE12_ARRIVAL, departure=0),
                        gate12_answer, answer_cycles=3200)
    if name in ("churn12", "full12", "tight12"):
        # the buffer pool at C = 12 (plans/aoa_buffer_pool.md): every stream crosses every block
        # (churn_blocks, the arrival threshold 0, none departs).  churn12: answered absent at once, so
        # every block allocates 12 buffers and frees 12 -- the free lists wrap; full12: FULL12_HELD never
        # answered (on R = 1, the drops); tight12: churn12 with the blocks back to back, so each block's
        # first word waits for its BufAlloc -- the allocation's own time
        if name == "full12":
            return Scenario(name, churn_blocks(), Thresholds(arrival=0, departure=0), full12_answer)
        return Scenario(name, churn_blocks(8 if name == "tight12" else 12), Thresholds(arrival=0, departure=0),
                        lambda m: ChState.ABSENT, block_cycles=0 if name == "tight12" else 2083)
    if name == "pulse12":
        # the pool's catch-up fix: a channel caught up and holding in the same block, both kinds
        table = {(j, n): ChState.ACTIVE if n in on else ChState.ABSENT
                 for j, on in PULSE12_TONES.items() for n in range(PULSE12_BLOCKS)}
        return Scenario(name, tone_blocks(PULSE12_TONES, PULSE12_BLOCKS),
                        Thresholds(arrival=GATE12_ARRIVAL, departure=HOLD_DEPARTURE), table_answer(table),
                        answer_cycles=3200)
    if name in ("hold12", "nohold12"):
        # the pool's catch-up: holds made and then notified or freed (hold12), or refused (nohold12, R = 1)
        tones, table, nb = ((HOLD12_TONES, HOLD12_ANSWERS, 12) if name == "hold12"
                            else (NOHOLD12_TONES, NOHOLD12_ANSWERS, 8))
        return Scenario(name, tone_blocks(tones, nb), Thresholds(arrival=GATE12_ARRIVAL, departure=HOLD_DEPARTURE),
                        table_answer(table), answer_cycles=3200)
    if name in ("siteg", "siteg_nocredit"):
        # C = 12 (plans/aoa_site_c12_rtl.md): 24 blocks of dse.oracle's gated three-sector site, seed 5,
        # the golden's thresholds -- answered at once as the golden decides, or never (the one credit's
        # drops)
        from examples.aoa_detect.dse.oracle import WORKLOADS, golden_kw
        from examples.aoa_detect.workload import timing_workload

        g12 = AoaGolden(GoldenConfig(C=12, **golden_kw("siteg")))
        blocks = list(Workload(timing_workload(seed=5, **WORKLOADS["siteg"])).blocks(24))
        th = Thresholds(arrival=math.ceil(g12.tau_e), departure=math.ceil(g12.tau_e_depart))
        if name == "siteg_nocredit":
            return Scenario(name, blocks, th, lambda m: None)
        g12.run(blocks)
        return Scenario(name, blocks, th, _golden_answer(g12))
    raise ValueError(f"no capture scenario {name!r}")


#: ``gate12``'s tones: ``{block: {stream: amplitude}}`` over noise of +-3 (C = 12, three sectors of four
#: frequency channels, stream ``j = s * 4 + f``), every answer 3,200 cycles late (1.5 blocks), one
#: notification outstanding at a time -- so the stand-in never queues one, and pysim, csim (``delay`` 1) and
#: RTL see every answer in the same block.  Block 0: stream 6 (frequency 2, sector 1) crosses, answered
#: active (it is never notified again: the departure threshold is 0).  Block 2: stream 2 (frequency 2,
#: sector 0) crosses level with stream 6 and is notified; block 3, pending, it crosses again under stream 6
#: at 4x its energy -- its arrival bit gated off.  Block 5: stream 3 crosses alone and is notified; block 6,
#: pending, it crosses again, alone.  Catch-up, after each answer: stream 3's block 6, not stream 2's block 3
#: -- the gated bit is the one it keeps (ungated it would send ``(3, 2)`` too); without catch-up, neither.
GATE12_TONES = {0: {6: 100}, 2: {2: 100, 6: 100}, 3: {2: 100, 6: 200}, 5: {3: 100}, 6: {3: 100}}
GATE12_ARRIVAL = 256 * 16 * 2 * 50 ** 2          # a tone of amplitude 50's energy: tones cross, noise does not


def gate12_answer(m):
    """``gate12``'s controller: stream 6 active, every other absent."""
    return ChState.ACTIVE if int(m.channel) == 6 else ChState.ABSENT


def gate12_blocks(n_blocks: int = 11, seed: int = 12):
    """``gate12``'s blocks: ``(n, re, im)``, ``(12, 256, 16)`` integers (as ``Workload.blocks``)."""
    rng = np.random.default_rng(seed)
    out = []
    for n in range(n_blocks):
        re = rng.integers(-3, 4, size=(12, 256, 16))
        im = rng.integers(-3, 4, size=(12, 256, 16))
        for j, a in GATE12_TONES.get(n, {}).items():
            re[j] += a
            im[j] += a
        out.append((n, re, im))
    return out


def churn_blocks(n_blocks: int = 12, seed: int = 21):
    """The pool's churn blocks: noise of +-40 on every channel (C = 12), so with the arrival threshold at 0
    every stream crosses every block and passes the sector gate (its sectors' energies within a factor 2)."""
    rng = np.random.default_rng(seed)
    return [(n, rng.integers(-40, 41, size=(12, 256, 16)), rng.integers(-40, 41, size=(12, 256, 16)))
            for n in range(n_blocks)]


#: ``full12``'s channels never answered: each holds its buffer for good (R = 1: a bank's two free buffers,
#: one at 4 x 256, are then short by one each).
FULL12_HELD = (0, 3)


def full12_answer(m):
    """``full12``'s controller: channels :data:`FULL12_HELD` never answered, every other absent at once."""
    return None if int(m.channel) in FULL12_HELD else ChState.ABSENT


#: The pool's catch-up (``plans/aoa_buffer_pool.md``, *Decisions after step 1*): tones of amplitude 100 over
#: noise of +-3, every answer 3,200 cycles late (1.5 blocks: drained at the end of block n + 2), one
#: notification outstanding at a time -- so csim (``delay`` 1), pysim and RTL see each answer in the same
#: block.  The departure threshold :data:`HOLD_DEPARTURE` is between the noise's energy (32,768) and a tone's.
#: ``hold12`` (stream 1, then stream 6), every hold made and then notified or freed:
#: block 0 stream 1 arrives (answered active); block 1, pending, it falls below departure: **held**; block 2
#: the answer makes it count: a departure **notified from the held buffer** (answered absent) -- and, caught
#: up at that block's end, block 2 itself, above arrival, is **held** for the new check (the catch-up fix,
#: *Why the pool with catch-up misses about 2%*; before it block 3 was held); block 4 counts: an arrival
#: notified from it (answered absent); block 5, pending, below departure: **held**; block 6 the absent answer
#: **frees** it.  Stream 6: arrives at block 7 (active), departs at block 9 (answered still active); block 10,
#: pending, above arrival: **held**; block 11 the active answer **frees** it.  Five notifications, two of them
#: caught up; four holds, one in the block its channel is caught up at.
HOLD12_TONES = {1: (0, 2, 3, 4), 6: (7, 8, 10, 11)}
#: ``hold12``'s answers by ``(channel, block)`` (stream 1's arrival is block 2's since the fix: it was 3's).
HOLD12_ANSWERS = {(1, 0): ChState.ACTIVE, (1, 1): ChState.ABSENT, (1, 2): ChState.ABSENT,
                  (6, 7): ChState.ACTIVE, (6, 9): ChState.ACTIVE}
#: ``pulse12`` (the catch-up fix on a pulsing emitter, the pattern behind the pool's misses): stream 1 on at
#: blocks 0, 2, 6 and 7, then stream 2 the same from block 13 (banks 1 and 0 at 2 x 512, 1 and 2 at 4 x 256),
#: 26 blocks, each answer its block's truth (a search active when its block is on, a check absent when it is
#: off), 1.5 blocks late -- one notification outstanding at a time, as ``hold12``, so csim (``delay`` 1),
#: pysim and RTL see each answer in the same block.  Each stream is caught up and holds the block it is
#: caught up at four times, alternating: at block 2 a departure (its held block 1) and block 2, on, held for
#: the new check; at block 4 an arrival (block 2) and block 4, off, held for the new search; at 6 and 8 the
#: same (stream 2 at 15, 17, 19 and 21); at block 10 (23) caught up as a departure with nothing to hold (the
#: block is off; the check watches above arrival), its check answered absent: idle.  Twelve notifications, ten
#: of them caught up; ten holds, eight in the block their channel is caught up at.
PULSE12_TONES = {1: (0, 2, 6, 7), 2: (13, 15, 19, 20)}
PULSE12_BLOCKS = 26
#: ``nohold12`` (R = 1: a bank's free buffers two at 2 x 512, one at 4 x 256), every hold refused: stream 2 on
#: throughout, notified at block 0 and never answered (at 2 x 512 its bank is stream 4's, at 4 x 256 not);
#: stream 4 arrives at block 2 (answered active), so its bank has no buffer free; block 3, pending, below
#: departure: the hold **refused**; block 4 departs (from the buffer its answer freed; answered absent);
#: block 5, pending, above arrival: **refused** again.
NOHOLD12_TONES = {2: tuple(range(8)), 4: (2, 5)}
NOHOLD12_ANSWERS = {(4, 2): ChState.ACTIVE, (4, 4): ChState.ABSENT}
HOLD_DEPARTURE = 1_000_000


def tone_blocks(tones: dict, n_blocks: int, seed: int = 13):
    """``(n, re, im)`` blocks (C = 12): noise of +-3, and a tone of amplitude 100 on each stream of *tones*
    (``{stream: blocks}``) in its blocks."""
    rng = np.random.default_rng(seed)
    out = []
    for n in range(n_blocks):
        re = rng.integers(-3, 4, size=(12, 256, 16))
        im = rng.integers(-3, 4, size=(12, 256, 16))
        for j, on in tones.items():
            if n in on:
                re[j] += 100
                im[j] += 100
        out.append((n, re, im))
    return out


def table_answer(table: dict):
    """A controller answering from ``{(channel, block): ChState}``; any other notification never."""
    def answer(m):
        return table.get((int(m.channel), int(m.block)))
    return answer


def unpack(variant):
    """``(n_banks, catch_up, n_cred[, R[, C[, store]]])`` -> the first five (``R`` 8 and ``C`` 8 by default)."""
    nb, cu, nc, *rest = variant
    return nb, cu, nc, (rest[0] if rest else 8), (rest[1] if len(rest) > 1 else 8)


def store_of(variant) -> str:
    """A variant's store, its sixth field: ``"ring"`` by default, ``"pool"`` (``plans/aoa_buffer_pool.md``)."""
    return str(variant[5]) if len(variant) > 5 else "ring"


def _kernel_kw(variant) -> dict:
    nb, cu, nc, R, C = unpack(variant)
    from examples.aoa_detect.capture_build import gating

    kw = {"n_banks": nb, "catch_up": cu, "n_cred": nc, "R": R, "C": C, "wpc": 2 if C == 12 else 1,
          **gating(C)}
    if store_of(variant) != "ring":
        kw["store"] = store_of(variant)
    return kw


def answer_schedule(variant, sc: Scenario):
    """The reactive pysim bench on *sc*: ``(bench, the notifications as sent, the answers, each
    notification's answer index or -1)`` -- the table the controller stand-in answers from, in the
    order the notifications come (:class:`~examples.aoa_detect.controller_script.ControllerScript`)."""
    sent, answers, index = [], [], []
    bench = CaptureBench(kernel_kw=_kernel_kw(variant), ring="window")

    def answer(m):
        sent.append(m)
        st = sc.answer(m)
        index.append(len(answers) if st is not None else -1)
        if st is not None:
            answers.append(StateMsg(tx_id=m.tx_id, channel=m.channel, state=st))
        return st

    bench.run(sc.blocks, sc.thresholds, answer, block_cycles=sc.block_cycles,
              answer_cycles=sc.answer_cycles)
    bench.sent_messages = sent
    return bench, sent, answers, index


@dataclass
class Plan:
    """What a system's testbench plays and what it must see."""

    variant: tuple
    sc: Scenario
    bench: object
    sent: list
    answers: list          # the StateMsg answers, in the order they are sent
    answer_index: list     # per notification, its answer's index in ``answers``, or -1
    reads: list            # (addr, len) of each read-back command, in order
    want_out: np.ndarray   # the words the reader returns
    read_start: int        # the cycle the reader's commands start


def plan(variant, sc: Scenario) -> Plan:
    """The scenario's answers (from the reactive bench), the read-back commands and their words."""
    nb, cu, nc, R, C = unpack(variant)
    bench, sent, answers, index = answer_schedule(variant, sc)
    k = bench.k
    lay = k.layout
    from examples.aoa_detect.capture_build import gating

    cls = capture_kernel(nb, cu, nc, R=R, C=C, store=store_of(variant), **gating(C))
    from waveflow.hw.mm_device import layout_of

    dl = layout_of(cls, mem_dwidth=lay.bank_bits)
    bpw = lay.word_bytes
    reads, out = [], []
    nblk = len(sc.blocks)
    if sc.readback and k.store == "pool":
        # the pool: each channel's buffer of the last block, and every buffer still held (a pending
        # channel's), which must hold its notified block still -- a held buffer is never written
        d = k.decide
        held = [(j, int(d.buf_of[j]), int(d.blk_of[j])) for j in range(k.C) if d.buf_of[j] >= 0]
        if k.catch_up:                    # and each block catch-up still holds
            held += [(j, int(g), int(b)) for j in range(k.C) for b, g in d.holds[j]]
        last = [(j, int(k.samples.cur[j]), nblk - 1) for j in range(k.C)]
        for j, buf, n in last + held:
            _n, re, im = sc.blocks[n]
            bank = dl[f"ring{lay.bank_of(j)}"].base
            reads.append(((DEV_BASE + bank) // bpw + lay.chan_addr(buf, j), lay.chan_words))
            out.append(np.asarray(lay.block_words(re[j], im[j]), dtype=np.uint64).reshape(lay.chan_words, -1))
    elif sc.readback:
        for n, re, im in sc.blocks[max(0, nblk - k.R):]:
            slot = n % k.R
            reads.append(((DEV_BASE + dl["hdr"].base) // bpw + lay.header_addr(slot), 1))
            out.append(lay.header_word(n).reshape(1, -1))
            for j in range(k.C):
                bank = dl[f"ring{lay.bank_of(j)}"].base
                reads.append(((DEV_BASE + bank) // bpw + lay.chan_addr(slot, j), lay.chan_words))
                out.append(np.asarray(lay.block_words(re[j], im[j]), dtype=np.uint64).reshape(
                    lay.chan_words, -1))
    regs = dl["regs"]
    nstat = Counters.nwords_per_inst(lay.bank_bits)
    reads.append(((DEV_BASE + regs.status_addr) // bpw, nstat))
    out.append(np.asarray(bench.counters[-1].serialize(word_bw=lay.bank_bits),
                          dtype=np.uint64).reshape(nstat, -1))
    period = sc.block_cycles or (k.C * k.B // k.wpc + 64)
    read_start = nblk * period + sc.answer_cycles + 2000
    return Plan(variant, sc, bench, sent, answers, index, reads, np.concatenate(out), read_start)


def capture_system(variant=(1, True, 16), scenario_name: str = "golden", n_cycles: int | None = None):
    """The front-end device, the threshold writer and the read-back reader on a crossbar, and their
    testbench, as ``HwSystem(sim, dut)``.  *variant* is ``(n_banks, catch_up, n_cred[, R, C])``."""
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream, MemWStream, MRCmd, MWCmd
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink
    from waveflow.utils.burst_io import write_burst_bundle

    nb, cu, nc, R, C = unpack(variant)
    sc = scenario(scenario_name)
    p = plan(variant, sc)
    sim = Simulation()
    clk = Clock(freq=FREQ)
    from examples.aoa_detect.capture_build import gating

    k = capture_kernel(nb, cu, nc, R=R, C=C, store=store_of(variant), **gating(C))(name="cap", sim=sim, clk=clk)
    bw, kc = k.bank_bits, k.bank_bits // 64
    dev = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=bw, prefix="cap_")
    wr = MemWStream(name="wr", sim=sim, mem_dwidth=bw, clk=clk)
    rd = MemRStream(name="rd", sim=sim, mem_dwidth=bw, clk=clk)
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=2, nports_slave=1,
                           bitwidth=bw, **XBAR)
    xbar.bind("master_0", wr.m_mem)
    xbar.bind("master_1", rd.m_mem)
    slaves, ranges = dev.ranges(DEV_BASE)
    for i, sl in enumerate(slaves):
        xbar.bind(f"slave_{i}", sl)
    assign_address_ranges(slaves, ranges)

    def link(name, master, slave, bits, depth=None):
        kw = {} if depth is None else {"depth": int(depth)}
        i = StreamIF(name=name, sim=sim, clk=clk, bitwidth=bits, **kw)
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)
        return i

    nw = k.C * k.B // k.wpc                     # beats a block
    sw = 512 * k.wpc                            # a beat: wpc sample words
    samp_drv = StreamDriver(name="samp_drv", sim=sim, bitwidth=sw, in_bundle="vectors/samp",
                            has_tlast=True, burst_gap_cycles=max(sc.block_cycles - nw, 0),
                            accept_bundle="vectors/samp_acc")
    from examples.aoa_detect.controller_script import ControllerScript

    # The controller: the bench's, one notification at a time, from its table (its arrivals timed).
    ctl = ControllerScript(name="ctl", sim=sim, in_bundle="vectors/state",
                           answer_index=list(p.answer_index), delay=int(sc.answer_cycles),
                           out_bundle="vectors/notif", bitwidth=MSG_BW)
    regs = dev.layout["regs"]
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    rcmd = StreamDriver(name="rcmd", sim=sim, bitwidth=bw, in_bundle="vectors/rcmd",
                        start_gap_cycles=p.read_start)
    out_snk = StreamSink(name="out_snk", sim=sim, bitwidth=bw, out_bundle="vectors/out",
                         queue_size=max(k.layout.chan_words, 64))
    link("samp_if", samp_drv.stream_ep, k.s_samp, sw)
    # The controller's links as the bench's (64 deep).  At RTL a testbench port has no FIFO: the
    # stand-in keeps its own queue of answers sent and presents each until taken, and the decide stage
    # drains them a cycle each -- every answer sent before a block's end is seen there, as through the
    # bench's 64-deep link.
    link("state_if", ctl.m_state, k.s_state, MSG_BW, depth=LINK_DEPTH)
    link("notif_if", k.m_notif, ctl.s_notif, MSG_BW, depth=LINK_DEPTH)
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    link("rcmd_if", rcmd.stream_ep, rd.s_cmd, bw)
    link("out_if", rd.m_out, out_snk.stream_ep, bw)
    pool = "" if store_of(variant) == "ring" else ("_cu" if cu else "") + f"_pool_r{R}"   # a module of its own
    dut = DutTop.of(("" if C == 8 else f"cap_c{C}_") + (f"cap{nb}b" if C == 8 else f"{nb}b") + pool, sim,
                    comps=[dev, wr, rd], ifs=[xbar])

    bpw = bw // 8
    ncfg = Thresholds.nwords_per_inst(bw)
    wcmds = [MWCmd(addr=(DEV_BASE + regs.base) // bpw, len=ncfg),
             MWCmd(addr=(DEV_BASE + regs.commit_addr) // bpw, len=1)]
    wdata = [np.asarray(sc.thresholds.serialize(word_bw=bw), dtype=np.uint64).reshape(ncfg, -1),
             np.ones((1, kc), dtype=np.uint64) if kc > 1 else np.ones(1, dtype=np.uint64)]

    def rows(msg, w):
        return np.asarray(msg.serialize(word_bw=w), dtype=np.uint64).reshape(-1, max(1, w // 64))

    def inputs(root) -> None:
        v = Path(root) / "vectors"
        samp = [np.asarray(write_array(sample_burst(re, im), elem_type=CInt16, word_bw=sw),
                           dtype=np.uint64).reshape(-1, sw // 64) for _n, re, im in sc.blocks]
        write_burst_bundle(samp, v / "samp", word_chunks=sw // 64)
        write_burst_bundle([rows(m, MSG_BW) for m in p.answers], v / "state", word_chunks=2)
        write_burst_bundle([rows(c, bw) for c in wcmds], v / "wcmd", word_chunks=kc)
        write_burst_bundle(wdata, v / "wdat", word_chunks=kc)
        write_burst_bundle([rows(MRCmd(addr=a, len=n), bw) for a, n in p.reads], v / "rcmd",
                           word_chunks=kc)

    def words(sink, kk):
        return np.concatenate(sink.words) if sink.words else np.zeros((0, kk), dtype=np.uint64)

    def check_run(sysm):
        check(words(ctl, 2), words(out_snk, kc), p, where="pysim: ")
        return sysm

    if n_cycles is None:
        n_cycles = p.read_start + sum(n for _a, n in p.reads) * 2 + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=check_run,
                    fresh=lambda: capture_system(variant, scenario_name, n_cycles))
    sysm.clk, sysm.data_width = clk, bw
    sysm.plan, sysm.kernel, sysm.device, sysm.writer, sysm.reader = p, k, dev, wr, rd
    sysm.ctl, sysm.notif_snk, sysm.out_snk, sysm.samp_drv = ctl, ctl, out_snk, samp_drv
    return sysm


#: The readers gate: each pair's channels (the first and second reader's) and the bank count.
PAIRS = {"diff4": (4, (0, 1)), "same4": (4, (0, 4)), "pair1": (1, (0, 1))}
#: The cycle both readers' commands start: block 0 written (2,048 words from cycle 0) and a margin.
READERS_START = 2400


def readers_system(pair: str = "diff4", n_cycles: int | None = None):
    """The readers gate (``plans/aoa_capture_rtl.md``): the front-end device of *pair*'s bank count
    fills block 0 (one burst, no thresholds: no notification), then two ``MemRStream``\\ s each read one
    channel's block of it at the same cycle, :data:`READERS_START` -- channels 0 and 1 (``diff4``: two
    banks; ``pair1``: one 512-bit bank holds both) or 0 and 4 (``same4``: one bank of four).  Each
    read's time is its command's acceptance to its last word.  The windows are timed from the platform
    (``units.PLATFORM``), so pysim's front is the one the views share (``MemSlaveAdaptor``)."""
    from examples.aoa_detect.units import PLATFORM
    from waveflow.calib.fixtures.bram_window_contention import TimedSink
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream, MRCmd
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device, layout_of
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver
    from waveflow.utils.burst_io import write_burst_bundle

    from examples.aoa_detect.workload import Workload, WorkloadConfig

    nb, chans = PAIRS[pair]
    variant = (nb, True, 16)
    sim = Simulation()
    clk = Clock(freq=FREQ)
    k = capture_kernel(*variant)(name="cap", sim=sim, clk=clk)
    bw, kc = k.bank_bits, k.bank_bits // 64
    dev = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=bw, prefix="cap_")
    for v in dev.views.values():
        if hasattr(v, "b_port"):
            v.calib_dir = PLATFORM
    readers = [MemRStream(name=f"rd{i}", sim=sim, mem_dwidth=bw, clk=clk) for i in range(2)]
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=2, nports_slave=1,
                           bitwidth=bw, **XBAR)
    for i, r in enumerate(readers):
        xbar.bind(f"master_{i}", r.m_mem)
    slaves, ranges = dev.ranges(DEV_BASE)
    for i, sl in enumerate(slaves):
        xbar.bind(f"slave_{i}", sl)
    assign_address_ranges(slaves, ranges)

    def link(name, master, slave, bits, depth=None):
        i = StreamIF(name=name, sim=sim, clk=clk, bitwidth=bits, **({} if depth is None else {"depth": depth}))
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)

    (n, re, im), = list(Workload(WorkloadConfig(seed=5)).blocks(1))
    samp_drv = StreamDriver(name="samp_drv", sim=sim, bitwidth=512, in_bundle="vectors/samp",
                            has_tlast=True)
    state_drv = StreamDriver(name="state_drv", sim=sim, bitwidth=MSG_BW, in_bundle="vectors/state",
                             has_tlast=True)
    from waveflow.simulation.stream_tb import StreamSink

    notif_snk = StreamSink(name="notif_snk", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/notif",
                           has_tlast=True, queue_size=64)
    link("samp_if", samp_drv.stream_ep, k.s_samp, 512)
    link("state_if", state_drv.stream_ep, k.s_state, MSG_BW, LINK_DEPTH)
    link("notif_if", k.m_notif, notif_snk.stream_ep, MSG_BW, LINK_DEPTH)
    lay, dl = k.layout, layout_of(type(k), mem_dwidth=bw)
    bpw = lay.word_bytes
    cmds, sinks, drivers = [], [], []
    for i, (r, j) in enumerate(zip(readers, chans)):
        d = StreamDriver(name=f"rcmd{i}", sim=sim, bitwidth=bw, in_bundle=f"vectors/rcmd{i}",
                         start_gap_cycles=READERS_START, accept_bundle=f"vectors/rcmd{i}_acc")
        s = TimedSink(name=f"out{i}", sim=sim, bitwidth=bw, out_bundle=f"vectors/out{i}",
                      queue_size=lay.chan_words)
        link(f"rcmd{i}_if", d.stream_ep, r.s_cmd, bw)
        link(f"out{i}_if", r.m_out, s.stream_ep, bw)
        bank = dl[f"ring{lay.bank_of(j)}"].base
        cmds.append(MRCmd(addr=(DEV_BASE + bank) // bpw + lay.chan_addr(0, j), len=lay.chan_words))
        sinks.append(s)
        drivers.append(d)
    dut = DutTop.of(f"rd{nb}b", sim, comps=[dev, *readers], ifs=[xbar])
    want = [np.asarray(lay.block_words(re[j], im[j]), dtype=np.uint64).reshape(lay.chan_words, -1)
            for j in chans]

    def inputs(root) -> None:
        v = Path(root) / "vectors"
        samp = [np.asarray(write_array(sample_burst(re, im), elem_type=CInt16, word_bw=512),
                           dtype=np.uint64).reshape(-1, 8)]
        write_burst_bundle(samp, v / "samp", word_chunks=8)
        write_burst_bundle([], v / "state", word_chunks=2)
        for i, c in enumerate(cmds):
            write_burst_bundle([np.asarray(c.serialize(word_bw=bw), dtype=np.uint64).reshape(-1, kc)],
                               v / f"rcmd{i}", word_chunks=kc)

    def check_run(sysm):
        for i, (s, w) in enumerate(zip(sinks, want)):
            got = np.concatenate(s.words).reshape(-1, kc) if s.words else np.zeros((0, kc), np.uint64)
            if got.shape != w.shape or not np.array_equal(got, w):
                raise AssertionError(f"pysim: reader {i} returned {got.shape[0]} words, not channel "
                                     f"{chans[i]}'s block")
        return sysm

    if n_cycles is None:
        n_cycles = READERS_START + 4 * lay.chan_words + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=check_run,
                    fresh=lambda: readers_system(pair, n_cycles))
    sysm.clk, sysm.data_width = clk, bw
    sysm.kernel, sysm.device, sysm.readers, sysm.sinks, sysm.drivers = k, dev, readers, sinks, drivers
    sysm.want, sysm.chans, sysm.pair = want, chans, pair
    return sysm


def pysim_read_times(sysm) -> list[float]:
    """Each reader's read in pysim (*sysm* run): :data:`READERS_START` to its block's last word, in
    cycles -- as ``bram_window_contention`` measures."""
    period = 1.0 / FREQ
    out = []
    for s in sysm.sinks:
        if sum(w for _t, w in s.arrivals) != sysm.kernel.layout.chan_words:
            raise RuntimeError(f"{s.name}: not a whole channel block in pysim")
        out.append(s.arrivals[-1][0] / period - READERS_START)
    return out


def rtl_read_times(work, sysm) -> list[int]:
    """Each reader's read at RTL: :data:`READERS_START` to its block's last word (its sink's per-word
    cycles, ``vectors/out<k>/cycles.bin`` of the run)."""
    run = Path(work) / "xsi_run" / "vectors"
    out = []
    for k in range(len(sysm.sinks)):
        cyc = np.fromfile(run / f"out{k}" / "cycles.bin", dtype=np.uint64)
        if len(cyc) != sysm.kernel.layout.chan_words:
            raise RuntimeError(f"out{k}: {len(cyc)} words at RTL, not a channel block")
        out.append(int(cyc[-1]) - READERS_START)
    return out


def pysim_notif_latency(sysm) -> list[int]:
    """Each notification's cycle after its block's last word, in pysim (*sysm* run): the block whose end
    sent it is the latest whose last word came before it (block *n*'s last word in at ``n * block_cycles
    + C * B / wpc`` in pysim's count, the source never stalled)."""
    k, sc = sysm.kernel, sysm.plan.sc
    last = [n * sc.block_cycles + k.C * k.B // k.wpc for n in range(len(sc.blocks))]
    out = []
    for t, _w in sysm.notif_snk.arrivals:
        c = t * FREQ
        e = max(i for i, x in enumerate(last) if x < c)
        out.append(round(c - last[e]))
    return out


def rtl_notif_latency(work, sysm) -> list[int]:
    """Each notification's cycle after its block's last word at RTL: its sink's cycles against the
    sample driver's acceptance of each block's last word (``samp_acc``)."""
    v = Path(work) / "xsi_run" / "vectors"
    nw = sysm.kernel.C * sysm.kernel.B // sysm.kernel.wpc      # beats a block
    last = np.fromfile(v / "samp_acc" / "cycles.bin", dtype="<u8").astype(int).reshape(-1, nw)[:, -1]
    out = []
    for c in np.fromfile(v / "notif" / "cycles.bin", dtype="<u8").astype(int):
        e = int(np.searchsorted(last, c) - 1)
        out.append(int(c - last[e]))
    return out


def check(notif_words, out_words, p: Plan, where: str = "") -> None:
    """The notifications, word for word, against the reactive bench's; the reader's words (the ring's
    last blocks, their headers, the counters) against the samples and the bench's last counters."""
    want = (np.concatenate([np.asarray(m.serialize(word_bw=MSG_BW), dtype=np.uint64).reshape(-1, 2)
                            for m in p.sent]) if p.sent else np.zeros((0, 2), dtype=np.uint64))
    got = np.asarray(notif_words, dtype=np.uint64).reshape(-1, 2)
    if got.shape != want.shape:
        raise AssertionError(f"{where}{got.shape[0]} notification words, the bench sent {want.shape[0]}")
    bad = np.nonzero((got != want).any(axis=1))[0]
    if bad.size:
        i = int(bad[0])
        raise AssertionError(f"{where}notification {i}: {Notification().deserialize(got[i:i + 1], word_bw=MSG_BW)}"
                             f" != {p.sent[i]}")
    kc = p.want_out.shape[1]
    got = np.asarray(out_words, dtype=np.uint64).reshape(-1, kc)
    if got.shape != p.want_out.shape:
        raise AssertionError(f"{where}{got.shape[0]} words read back, expected {p.want_out.shape[0]}")
    bad = np.nonzero((got != p.want_out).any(axis=1))[0]
    if bad.size:
        raise AssertionError(f"{where}read-back word {int(bad[0])} differs ({bad.size} of "
                             f"{p.want_out.shape[0]})")


__all__ = ["FREQ", "FULL12_HELD", "PAIRS", "Plan", "READERS_START", "Scenario", "answer_schedule",
           "capture_system", "check", "churn_blocks", "full12_answer", "plan", "pysim_notif_latency",
           "pysim_read_times", "readers_system", "rtl_notif_latency", "rtl_read_times", "scenario", "store_of"]
