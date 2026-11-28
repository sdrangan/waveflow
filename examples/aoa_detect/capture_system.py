"""capture_system.py -- the front-end device in a system for its gates (``plans/aoa_capture_rtl.md``,
Stages 2-3).

The DUT: the front-end device -- the capture kernel (:func:`~examples.aoa_detect.capture.capture_kernel`)
with its ring windows, header window and register bank in one adaptor, port A the full-rate leaf --
on a crossbar with two more kernels: a ``MemWStream`` the testbench uses as the host to write the
thresholds into the register bank and commit them, and a ``MemRStream`` that reads the ring back after
the run, and the counters.  The testbench: the sample source (each block one burst, paced at
``block_cycles``), the controller as a script -- a driver on ``s_state`` playing the answers at the
cycles a reactive controller would send them, and a sink on ``m_notif`` -- and the writer's and the
reader's command drivers and the reader's sink::

    samp_drv -> s_samp +-----------------+ m_notif -> notif_snk
    state_drv -> s_state| the front end  |
                        |  (cap + views) |<-- the crossbar <-- wr (MemWStream) <- wcmd, wdat
                        +-----------------+                <-- rd (MemRStream) <- rcmd;  rd -> out_snk

**The controller's script.**  A testbench at RTL cannot react (no model answers a notification), so
the answers are scheduled: :func:`answer_schedule` runs the pysim ``CaptureBench`` with the scenario's
reactive controller and takes each answer's cycle -- ``ANSWER_AFTER`` cycles after its notification for
an answer "at once" (well after the RTL's notification, well before the next block's end), or the
scenario's ``answer_cycles``.  The decide stage reads answers only at a block's end, so a few cycles
either way change nothing.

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
#: An answer "at once": this long after its notification.  The decide stage takes answers only at a
#: block's end, so any time between the notification (the RTL's comes some tens of cycles after
#: pysim's) and the next block's end is the same answer.
ANSWER_AFTER = 600
#: The pysim crossbar at 250 MHz (``bram_window_contention.XBAR_SETTINGS``, measured at 128 bits).
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
#: Where the device sits on the bus.
DEV_BASE = 0x0
#: The controller's links' depth, as ``CaptureBench``'s.
LINK_DEPTH = 64


@dataclass(frozen=True)
class Scenario:
    """The blocks, the thresholds, the controller (``Notification -> ChState | None``, answering
    ``answer_cycles`` after each notification, or :data:`ANSWER_AFTER` when 0), the pacing."""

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
    raise ValueError(f"no capture scenario {name!r}")


def answer_schedule(variant, sc: Scenario):
    """The reactive pysim bench on *sc*: ``(bench, the notifications as sent, [(cycle, StateMsg)])`` --
    each answer at the cycle the scripted controller sends it."""
    nb, cu, nc = variant
    sent, answers = [], []
    bench = CaptureBench(kernel_kw={"n_banks": nb, "catch_up": cu, "n_cred": nc}, ring="window")

    def answer(m):
        sent.append(m)
        st = sc.answer(m)
        if st is not None:
            delay = sc.answer_cycles or ANSWER_AFTER
            answers.append((round(bench.sim.env.now * FREQ) + delay,
                            StateMsg(tx_id=m.tx_id, channel=m.channel, state=st)))
        return st

    # The bench answers as pysim's own gates do (at once, or answer_cycles later, one at a time);
    # the script sends each "at once" answer ANSWER_AFTER after its own notification -- the same block
    # end takes it either way, and no answer waits on another's.
    bench.run(sc.blocks, sc.thresholds, answer, block_cycles=sc.block_cycles,
              answer_cycles=sc.answer_cycles)
    bench.sent_messages = sent
    return bench, sent, sorted(answers, key=lambda a: a[0])


def _gaps(times: list[int], words: int = 1) -> tuple[int, list[int]]:
    """``(start gap, gaps between bursts)`` for one-burst messages sent at *times*."""
    if not times:
        return 0, []
    return int(times[0]), [int(b - a - words) for a, b in zip(times, times[1:])]


@dataclass
class Plan:
    """What a system's testbench plays and what it must see."""

    variant: tuple
    sc: Scenario
    bench: object
    sent: list
    answers: list
    reads: list            # (addr, len) of each read-back command, in order
    want_out: np.ndarray   # the words the reader returns
    read_start: int        # the cycle the reader's commands start


def plan(variant, sc: Scenario) -> Plan:
    """The scenario's answers (from the reactive bench), the read-back commands and their words."""
    nb, cu, nc = variant
    bench, sent, answers = answer_schedule(variant, sc)
    k = bench.k
    lay = k.layout
    cls = capture_kernel(nb, cu, nc)
    from waveflow.hw.mm_device import layout_of

    dl = layout_of(cls, mem_dwidth=lay.bank_bits)
    bpw = lay.word_bytes
    reads, out = [], []
    nblk = len(sc.blocks)
    if sc.readback:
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
    period = sc.block_cycles or (k.C * k.B + 64)
    read_start = nblk * period + max(sc.answer_cycles, ANSWER_AFTER) + 2000
    return Plan(variant, sc, bench, sent, answers, reads, np.concatenate(out), read_start)


def capture_system(variant=(1, True, 16), scenario_name: str = "golden", n_cycles: int | None = None):
    """The front-end device, the threshold writer and the read-back reader on a crossbar, and their
    testbench, as ``HwSystem(sim, dut)``.  *variant* is ``(n_banks, catch_up, n_cred)``."""
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream, MemWStream, MRCmd, MWCmd
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink
    from waveflow.utils.burst_io import write_burst_bundle

    nb, cu, nc = variant
    sc = scenario(scenario_name)
    p = plan(variant, sc)
    sim = Simulation()
    clk = Clock(freq=FREQ)
    k = capture_kernel(nb, cu, nc)(name="cap", sim=sim, clk=clk)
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

    nw = k.C * k.B
    samp_drv = StreamDriver(name="samp_drv", sim=sim, bitwidth=512, in_bundle="vectors/samp",
                            has_tlast=True, burst_gap_cycles=max(sc.block_cycles - nw, 0),
                            accept_bundle="vectors/samp_acc")
    start, gaps = _gaps([t for t, _ in p.answers])
    state_drv = StreamDriver(name="state_drv", sim=sim, bitwidth=MSG_BW, in_bundle="vectors/state",
                             has_tlast=True, start_gap_cycles=start, burst_gaps=gaps)
    notif_snk = StreamSink(name="notif_snk", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/notif",
                           has_tlast=True, queue_size=64)
    regs = dev.layout["regs"]
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    rcmd = StreamDriver(name="rcmd", sim=sim, bitwidth=bw, in_bundle="vectors/rcmd",
                        start_gap_cycles=p.read_start)
    out_snk = StreamSink(name="out_snk", sim=sim, bitwidth=bw, out_bundle="vectors/out",
                         queue_size=max(k.layout.chan_words, 64))
    link("samp_if", samp_drv.stream_ep, k.s_samp, 512)
    # The controller's links as the bench's (64 deep).  At RTL there is no FIFO on a testbench port:
    # the driver offers each answer the cycle after the last is taken and the decide stage drains them
    # a cycle each, so every answer sent before a block's end is seen there -- which a 2-deep pysim link
    # (the default) would not model: an answer behind two queued ones would wait a block.
    link("state_if", state_drv.stream_ep, k.s_state, MSG_BW, depth=LINK_DEPTH)
    link("notif_if", k.m_notif, notif_snk.stream_ep, MSG_BW, depth=LINK_DEPTH)
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    link("rcmd_if", rcmd.stream_ep, rd.s_cmd, bw)
    link("out_if", rd.m_out, out_snk.stream_ep, bw)
    dut = DutTop.of(f"cap{nb}b", sim, comps=[dev, wr, rd], ifs=[xbar])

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
        samp = [np.asarray(write_array(sample_burst(re, im), elem_type=CInt16, word_bw=512),
                           dtype=np.uint64).reshape(-1, 8) for _n, re, im in sc.blocks]
        write_burst_bundle(samp, v / "samp", word_chunks=8)
        write_burst_bundle([rows(m, MSG_BW) for _t, m in p.answers], v / "state", word_chunks=2)
        write_burst_bundle([rows(c, bw) for c in wcmds], v / "wcmd", word_chunks=kc)
        write_burst_bundle(wdata, v / "wdat", word_chunks=kc)
        write_burst_bundle([rows(MRCmd(addr=a, len=n), bw) for a, n in p.reads], v / "rcmd",
                           word_chunks=kc)

    def words(sink, kk):
        return np.concatenate(sink.words) if sink.words else np.zeros((0, kk), dtype=np.uint64)

    def check_run(sysm):
        check(words(notif_snk, 2), words(out_snk, kc), p, where="pysim: ")
        return sysm

    if n_cycles is None:
        n_cycles = p.read_start + sum(n for _a, n in p.reads) * 2 + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=check_run,
                    fresh=lambda: capture_system(variant, scenario_name, n_cycles))
    sysm.clk, sysm.data_width = clk, bw
    sysm.plan, sysm.kernel, sysm.device, sysm.writer, sysm.reader = p, k, dev, wr, rd
    sysm.notif_snk, sysm.out_snk, sysm.samp_drv = notif_snk, out_snk, samp_drv
    return sysm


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


__all__ = ["ANSWER_AFTER", "FREQ", "Plan", "Scenario", "answer_schedule", "capture_system", "check",
           "plan", "scenario"]
