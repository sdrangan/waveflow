"""bram_ring.py -- a kernel writing a banked ring through BRAM windows' port B, read over the crossbar.

The test vehicle of ``plans/bram_window_port_b.md``: the smallest device with the shape of the emitter
example's front end (``docs/examples/aoa_detect/arch.md``, *The DUT and its devices*).  A free-running
kernel writes blocks into a ring of ``n_banks`` true dual-port BRAMs through their **port B**; each BRAM
is a window of the kernel's slave adaptor, whose **port A** is on the bus; a ``MemRStream`` reads the
blocks back over the crossbar::

    s_cmd  -> +-----------+ ring_b0 .. ring_b{n-1} (BramIFMaster, write) -> port B of window b
    s_data -> | RingWriter|                                                 |
    m_resp <- +-----------+ m_rd (MRCmd) -> MemRStream --m_mem--> crossbar --> port A (the adaptor)
                                                 |
                                               m_out -> the data, to the testbench

**The ring.**  ``n_banks`` banks of ``512 / n_banks`` bits -- the bus width, since a window's port A is
the bus -- ``nelem`` words each; one window a bank, at ``k * 4 KB`` in the adaptor.  Word *i* of a block
goes to bank ``i % n_banks``, at ``waddr + i // n_banks``: a word a cycle, round robin over the banks.

**One command, one block** (:class:`RingCmd`): ``n`` payload words to write at ``waddr``, and the read to
forward to the reader -- ``rlen`` words of each bank from ``raddr`` (``rlen = 0``: none) -- **after** the
block is written (``rfirst = 0``, the normal case: the reader reads only what is complete) or **before**
it (``rfirst = 1``: the read runs into the write, which :func:`collision_scenario` does on purpose).  The
answer is a :class:`RingResp` echoing ``tx_id``; a command whose block or read leaves a bank, or whose
``n`` is not a multiple of ``n_banks``, is refused whole (``OUT_OF_RANGE``): its payload consumed, nothing
written, nothing forwarded.

The HLS body is hand-written (``src/bram_ring_task.h``); :meth:`RingWriter.run_iter` is the pysim golden.
Port B is untimed in pysim (a BRAM port is a word a cycle at a fixed latency): the writes are charged by
the payload's arrival, as ``write_pipelined`` anchors them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from functools import cache
from pathlib import Path
from typing import ClassVar

import numpy as np

from waveflow.hw.bram import BramIFMaster, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, EnumField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import StreamIFMaster, StreamIFSlave
from waveflow.hw.mem_stream import KernelTask, MRCmd
from waveflow.hw.mm_adaptor import VIEW_BYTES
from waveflow.hw.mm_device import BramWindow
from waveflow.simulation.simobj import ProcessGen

#: One sample word of the emitter example: ``n_rx = 16`` complex int16 samples.
WORD_BITS = 512
#: The clock the ring runs at (the platform's, ``xczu48dr`` at 4 ns).
FREQ = 250e6
#: The device's base on the bus: bank *b*'s window is at ``RING_BASE + b * 4 KB``.
RING_BASE = 0x0


class RingStatus(IntEnum):
    """A command's outcome."""

    OK = 0
    OUT_OF_RANGE = 1


RingStatusField = EnumField.specialize(enum_type=RingStatus, bitwidth=8)
U16 = IntField.specialize(bitwidth=16, signed=False)
U8 = IntField.specialize(bitwidth=8, signed=False)


class RingCmd(DataList):
    """Write ``n`` payload words at ``waddr`` (word *i* to bank ``i % n_banks``, at
    ``waddr + i // n_banks``), and forward the read of ``rlen`` words of each bank from ``raddr``."""

    include_filename: ClassVar[str | None] = "bram_ring_cmd.h"
    elements: ClassVar[dict] = {
        "tx_id":  {"schema": U16, "description": "transaction id, echoed on the response"},
        "waddr":  {"schema": U16, "description": "first word written in each bank"},
        "n":      {"schema": U16, "description": "payload words, all banks (a multiple of n_banks)"},
        "raddr":  {"schema": U16, "description": "first word read in each bank"},
        "rlen":   {"schema": U16, "description": "words read in each bank (0: no read)"},
        "rfirst": {"schema": U8, "description": "1: forward the read before writing, 0: after"},
    }


class RingResp(DataList):
    """One per :class:`RingCmd`."""

    include_filename: ClassVar[str | None] = "bram_ring_resp.h"
    elements: ClassVar[dict] = {
        "tx_id":  {"schema": U16, "description": "the command's transaction id"},
        "status": {"schema": RingStatusField, "description": "OK or OUT_OF_RANGE"},
    }


SCHEMA_CLASSES = [RingStatusField, RingCmd, RingResp]


@dataclass
class RingWriter(FreeRunMod):
    """The ring's writer: one firing, one :class:`RingCmd`.  A type a bank count and a leaf
    (:func:`ring_writer`): its ``mm_views`` -- a window a bank, port B on ``ring_b<b>`` -- are the
    type's, as a device's layout is."""

    #: Banks, and port A's leaf, of the type (:func:`ring_writer` sets them).
    n_banks: ClassVar[int] = 1
    bram_leaf: ClassVar[str] = "mm_bram_port"

    nelem: HwParam[int] = 64
    rd_base: HwParam[int] = RING_BASE
    clk: Clock = field(default_factory=lambda: Clock(freq=FREQ))

    @classmethod
    def width(cls) -> int:
        """A bank's word: the bus width."""
        return WORD_BITS // cls.n_banks

    def __post_init__(self) -> None:
        super().__post_init__()
        w, ne = self.width(), int(self.nelem)
        if ne * w // 8 > VIEW_BYTES:
            raise ValueError(f"{self.name}: a bank of {ne} words of {w} bits exceeds a 4 KB view")
        self.s_cmd = StreamIFSlave(name=f"{self.name}_s_cmd", sim=self.sim, bitwidth=w)
        self.s_data = StreamIFSlave(name=f"{self.name}_s_data", sim=self.sim, bitwidth=w)
        self.m_resp = StreamIFMaster(name=f"{self.name}_m_resp", sim=self.sim, bitwidth=w)
        # The reader's command stream is unframed (MemRStream reads an MRCmd by its word count).
        self.m_rd = StreamIFMaster(name=f"{self.name}_m_rd", sim=self.sim, bitwidth=w,
                                   has_tlast=False)
        for ep in (self.s_cmd, self.s_data, self.m_resp, self.m_rd):
            self.add_endpoint(ep)
        self.elem = word_element(w)
        self.ring = []
        for b in range(self.n_banks):
            ep = BramIFMaster(name=f"{self.name}_ring_b{b}", sim=self.sim, element_type=self.elem,
                              nelem=ne, access="write")
            setattr(self, f"ring_b{b}", ep)
            self.add_endpoint(ep)
            self.ring.append(ep)

    def kernel_task(self) -> KernelTask:
        w = self.width()
        return KernelTask(task_fn=f"bram_ring_{self.n_banks}b_task", header="bram_ring_task.h",
                          signature=("s_cmd", "s_data", "m_resp", "m_rd",
                                     *(f"ring_b{b}" for b in range(self.n_banks))),
                          template_args=(w, int(self.nelem), int(self.rd_base) // (w // 8),
                                         VIEW_BYTES // (w // 8)))

    def in_range(self, cmd: RingCmd) -> bool:
        """The command's block and read stay in a bank, and ``n`` is whole rows of banks."""
        nb, ne, n = self.n_banks, int(self.nelem), int(cmd.n)
        return (n % nb == 0 and int(cmd.waddr) + n // nb <= ne
                and int(cmd.raddr) + int(cmd.rlen) <= ne)

    def read_cmds(self, cmd: RingCmd) -> list[MRCmd]:
        """The reads the command forwards: ``rlen`` words of each bank from ``raddr``, as ``MRCmd``\\ s
        on the bus's word addresses (``MemRStream``'s pointer has no base: a word index is the byte
        address over the word's bytes)."""
        w = self.width() // 8
        return [MRCmd(addr=(int(self.rd_base) + b * VIEW_BYTES) // w + int(cmd.raddr),
                      len=int(cmd.rlen)) for b in range(self.n_banks)]

    def _forward(self, cmd: RingCmd) -> ProcessGen[None]:
        for m in self.read_cmds(cmd):
            yield from self.m_rd.write(m)

    def run_iter(self) -> ProcessGen[None]:
        cmd = yield from self.s_cmd.get_schema(RingCmd)
        ok, n, nb = self.in_range(cmd), int(cmd.n), self.n_banks
        if ok and int(cmd.rlen) and int(cmd.rfirst):
            yield from self._forward(cmd)
        if n:
            words = yield from self.s_data.get(nwords_max=n)
            t0 = self.env.now - (n - 1) * self.clk.period          # the first word's arrival
            if ok:
                words = np.asarray(words)
                for b in range(nb):                                 # the banks, overlapped with it
                    yield from self.ring[b].write_pipelined(words[b::nb], int(cmd.waddr), t_start=t0)
        if ok and int(cmd.rlen) and not int(cmd.rfirst):
            yield from self._forward(cmd)
        yield from self.m_resp.write(RingResp(tx_id=int(cmd.tx_id),
                                              status=RingStatus.OK if ok else RingStatus.OUT_OF_RANGE))


def ring_writer(n_banks: int, bram_leaf: str = "mm_bram_port_pipe", spare: int = 0) -> type[RingWriter]:
    """The writer type of *n_banks* banks whose windows' port A is *bram_leaf*: one window a bank in
    its ``mm_views``, port B bound to ``ring_b<b>`` (``access="write"``).  The csynth'd top is the
    bank count's (``bram_ring_<n>b``), whatever the leaf: the leaf is outside the kernel.  *spare*
    adds that many windows no kernel holds (port B idle: a window the bus alone uses).  One type per
    distinct ``(n_banks, bram_leaf, spare)``."""
    return _ring_writer(int(n_banks), str(bram_leaf), int(spare))


@cache
def _ring_writer(n_banks: int, bram_leaf: str, spare: int) -> type[RingWriter]:
    if WORD_BITS % n_banks or (WORD_BITS // n_banks) % 64:
        raise ValueError(f"n_banks must divide {WORD_BITS} into whole 64-bit chunks, got {n_banks}")
    nelem = VIEW_BYTES // (WORD_BITS // n_banks // 8)
    views = tuple(BramWindow(f"ring{b}", nelem=nelem, port=f"ring_b{b}", access="write",
                             bram_leaf=bram_leaf) for b in range(n_banks))
    views += tuple(BramWindow(f"spare{s}", nelem=nelem, bram_leaf=bram_leaf) for s in range(spare))
    leaf = {"mm_bram_port": "", "mm_bram_port_pipe": "Pipe"}[bram_leaf]
    name = f"RingWriter{n_banks}b{leaf}" + (f"Spare{spare}" if spare else "")
    return dataclass(type(name, (RingWriter,), {
        "__module__": __name__, "n_banks": n_banks, "bram_leaf": bram_leaf, "mm_views": views,
        "cpp_kernel_name": f"bram_ring_{n_banks}b", "__annotations__": {"nelem": HwParam[int]},
        "nelem": nelem}))


# ---------------------------------------------------------------------------
# Scenarios: what both backends play, and what they are checked against
# ---------------------------------------------------------------------------

#: The pysim crossbar at 250 MHz on xczu48dr (``bram_window_contention.XBAR_SETTINGS``, xsim 2025.1).
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}


@dataclass(frozen=True)
class Scenario:
    """The commands and their payloads (one burst a command, ``(n, k)`` ``uint64`` rows), and what
    comes back: the responses, and the reader's words in order (``None``: not checked)."""

    cmds: tuple
    data: tuple
    want_resp: tuple
    want_out: object = None
    label: str = ""


def chunks(n_banks: int) -> int:
    """64-bit chunks a bank word (the bus word) is held as."""
    return WORD_BITS // n_banks // 64


def payload(n_banks: int, block: int, n: int) -> np.ndarray:
    """*n* distinct bank words for *block*: ``(n, k)`` ``uint64`` rows, every chunk different."""
    k = chunks(n_banks)
    i = np.arange(n, dtype=np.uint64)[:, None]
    c = np.arange(k, dtype=np.uint64)[None, :]
    return ((c + np.uint64(1)) << np.uint64(40)) | (np.uint64(block) << np.uint64(20)) | i


def cmd(tx: int, waddr: int, n: int, raddr: int, rlen: int, rfirst: int = 0) -> RingCmd:
    return RingCmd(tx_id=tx, waddr=waddr, n=n, raddr=raddr, rlen=rlen, rfirst=rfirst)


def blocks_scenario(n_banks: int, nblocks: int = 4) -> Scenario:
    """The normal case: *nblocks* blocks, one a slot (a quarter of each bank), each read back after it
    is written -- while the writer goes on to the next -- plus a refused command between them (its
    block runs past the bank's end) that must write nothing, forward nothing and answer
    ``OUT_OF_RANGE``.  Every word the reader returns is checked against what was written."""
    ne = ring_writer(n_banks).nelem
    slot = ne // 4
    n = slot * n_banks
    cmds, data, resp, out = [], [], [], []
    for j in range(nblocks):
        if j == 2:                                            # the refusal, between two blocks
            tx = len(cmds) + 1
            cmds.append(cmd(tx, ne - slot // 2, n, ne - slot // 2, slot))
            data.append(payload(n_banks, 99, n))
            resp.append(RingResp(tx_id=tx, status=RingStatus.OUT_OF_RANGE))
        tx = len(cmds) + 1
        words = payload(n_banks, j, n)
        cmds.append(cmd(tx, j * slot, n, j * slot, slot))
        data.append(words)
        resp.append(RingResp(tx_id=tx, status=RingStatus.OK))
        out += [words[b::n_banks] for b in range(n_banks)]   # each bank's rows, bank after bank
    return Scenario(tuple(cmds), tuple(data), tuple(resp), np.concatenate(out), label="blocks")


#: Words of each bank the collision scenario writes and reads: from word 0, the region a read meets
#: the writer in (:func:`collision_scenario`).
COLLISION_REGION = 32


def collision_scenario(n_banks: int, rounds: int = 24, rlen: int = 6) -> Scenario:
    """The **deliberate** hazard.  The region (:data:`COLLISION_REGION` words of each bank) is written
    once first -- a word never written reads as X at RTL, which the testbench refuses -- then each
    round rewrites it and forwards, **before** writing (``rfirst``), a read of ``rlen`` words of each
    bank at an offset that moves by one word a round.  The reader starts its sweep some cycles after
    the writer starts its own (the command, the crossbar, the leaf): at an offset of about that lag in
    words it meets the writer on the word being written, in the same cycle -- and with four banks,
    where the writer fills a bank a word every four cycles, sooner.  Address overlap alone is not a
    collision (two sweeps at one word a cycle are parallel lines in cycle and address); the moving
    offset is what makes them cross.  Only the responses are checked: the words read are whatever the
    BRAM's read-during-write gives, and the hazard scan is the check."""
    region = COLLISION_REGION
    n = region * n_banks
    cmds = [cmd(1, 0, n, 0, 0)]                               # the fill: no read
    data = [payload(n_banks, 100, n)]
    for r in range(rounds):
        cmds.append(cmd(r + 2, 0, n, r % (region - rlen), rlen, rfirst=1))
        data.append(payload(n_banks, r, n))
    resp = tuple(RingResp(tx_id=int(c.tx_id), status=RingStatus.OK) for c in cmds)
    return Scenario(tuple(cmds), tuple(data), resp, None, label="collision")


SCENARIOS = {"blocks": blocks_scenario, "collision": collision_scenario}


def write_scenario(root, sc: Scenario, n_banks: int) -> None:
    """``<root>/vectors/{cmd,data}``: one burst a command, one burst its payload."""
    from waveflow.utils.burst_io import write_burst_bundle

    w, k = WORD_BITS // n_banks, chunks(n_banks)
    v = Path(root) / "vectors"
    write_burst_bundle([np.asarray(c.serialize(word_bw=w), dtype=np.uint64) for c in sc.cmds],
                       v / "cmd", word_chunks=k)
    write_burst_bundle([np.asarray(d, dtype=np.uint64) for d in sc.data], v / "data", word_chunks=k)


def check_outputs(resp_words, out_words, sc: Scenario, n_banks: int, where: str = "") -> None:
    """The responses field by field, and (when the scenario says) every word the reader returned."""
    w, k = WORD_BITS // n_banks, chunks(n_banks)
    raw = np.asarray(resp_words, dtype=np.uint64).reshape(-1, k)
    per = RingResp.nwords_per_inst(w)
    if raw.shape[0] != per * len(sc.want_resp):
        raise AssertionError(f"{where}resp: {raw.shape[0]} words, expected {per * len(sc.want_resp)}")
    for i, want in enumerate(sc.want_resp):
        got = RingResp().deserialize(raw[i * per:(i + 1) * per], word_bw=w)
        if int(got.tx_id) != int(want.tx_id) or got.status != want.status:
            raise AssertionError(f"{where}resp[{i}]: tx_id={got.tx_id} status={got.status!r}, "
                                 f"expected tx_id={want.tx_id} status={want.status!r}")
    if sc.want_out is None:
        return
    got = np.asarray(out_words, dtype=np.uint64).reshape(-1, k)
    want = np.asarray(sc.want_out, dtype=np.uint64).reshape(-1, k)
    if got.shape != want.shape:
        raise AssertionError(f"{where}out: {got.shape[0]} words, expected {want.shape[0]}")
    bad = np.nonzero((got != want).any(axis=1))[0]
    if bad.size:
        i = int(bad[0])
        raise AssertionError(f"{where}out word {i}: {got[i].tolist()} != {want[i].tolist()} "
                             f"({bad.size} of {want.shape[0]} words differ)")


# ---------------------------------------------------------------------------
# The system
# ---------------------------------------------------------------------------

def ring_system(n_banks: int, bram_leaf: str = "mm_bram_port_pipe", scenario: str = "blocks",
                n_cycles: int | None = None, spare: int = 0):
    """The writer's device (its windows in one adaptor), a ``MemRStream`` reader and the crossbar,
    as ``HwSystem(sim, dut)``; the command and data drivers, the response and data sinks are the
    testbench.  ``run()`` checks what the sinks captured against the scenario.  *spare*: windows in
    the adaptor no kernel holds (:func:`ring_writer`)."""
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink

    sc = SCENARIOS[scenario](n_banks)
    w = WORD_BITS // n_banks
    sim = Simulation()
    clk = Clock(freq=FREQ)
    k = ring_writer(n_banks, bram_leaf, spare)(name="wr", sim=sim, clk=clk)
    dev = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=w, prefix="wr_")
    rd = MemRStream(name="rd", sim=sim, mem_dwidth=w, clk=clk)
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=1, nports_slave=1,
                           bitwidth=w, **XBAR)
    xbar.bind("master_0", rd.m_mem)
    slaves, ranges = dev.ranges(RING_BASE)
    for i, sl in enumerate(slaves):
        xbar.bind(f"slave_{i}", sl)
    assign_address_ranges(slaves, ranges)

    def link(name, master, slave, depth=None):
        kw = {} if depth is None else {"depth": int(depth)}
        i = StreamIF(name=name, sim=sim, clk=clk, bitwidth=w, **kw)
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)
        return i

    nmax = max(int(c.n) for c in sc.cmds)
    cmd_drv = StreamDriver(name="cmd_drv", sim=sim, bitwidth=w, in_bundle="vectors/cmd",
                           has_tlast=True)
    data_drv = StreamDriver(name="data_drv", sim=sim, bitwidth=w, in_bundle="vectors/data",
                            has_tlast=True)
    resp_snk = StreamSink(name="resp_snk", sim=sim, bitwidth=w, out_bundle="vectors/resp",
                          has_tlast=True)
    out_snk = StreamSink(name="out_snk", sim=sim, bitwidth=w, out_bundle="vectors/out",
                         queue_size=max(nmax, 64))
    link("cmd_if", cmd_drv.stream_ep, k.s_cmd, 8)
    link("data_if", data_drv.stream_ep, k.s_data, nmax)
    link("resp_if", k.m_resp, resp_snk.stream_ep)
    link("out_if", rd.m_out, out_snk.stream_ep)
    rd_link = link("k_rd", k.m_rd, rd.s_cmd, 8)              # kernel to kernel: a FIFO at RTL
    dut = DutTop.of(f"bram_ring_{n_banks}b", sim, comps=[dev, rd], ifs=[xbar, rd_link])

    def words(sink) -> np.ndarray:
        return np.concatenate(sink.words) if sink.words else np.zeros((0, chunks(n_banks)),
                                                                       dtype=np.uint64)

    def check(sysm):
        check_outputs(words(resp_snk), words(out_snk), sc, n_banks, where="pysim: ")
        return sysm

    if n_cycles is None:          # the RTL run's bound: two cycles a word moved, and a margin
        n_cycles = 2 * sum(int(c.n) + n_banks * int(c.rlen) for c in sc.cmds) + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles),
                    inputs=lambda root: write_scenario(root, sc, n_banks), check=check,
                    fresh=lambda: ring_system(n_banks, bram_leaf, scenario, n_cycles, spare))
    sysm.clk, sysm.data_width = clk, w
    sysm.scenario, sysm.n_banks, sysm.bram_leaf = sc, n_banks, bram_leaf
    sysm.writer, sysm.device, sysm.reader, sysm.xbar = k, dev, rd, xbar
    sysm.resp_snk, sysm.out_snk = resp_snk, out_snk
    return sysm


__all__ = ["FREQ", "RING_BASE", "SCENARIOS", "SCHEMA_CLASSES", "WORD_BITS", "XBAR", "RingCmd",
           "RingResp", "RingStatus", "RingStatusField", "RingWriter", "Scenario", "blocks_scenario",
           "check_outputs", "collision_scenario", "kernel_top_spec", "ring_system", "ring_writer",
           "write_scenario"]

HERE = Path(__file__).resolve().parent


def kernel_top_spec(n_banks: int):
    """The writer's csynth top (``composite_top_spec``): a fresh writer named for its top, its ring
    ports bound by a device of its own (the ``latency=`` pragma is the window's), its streams free (a
    top's boundary carries no depth)."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation

    sim = Simulation()
    cls = ring_writer(n_banks)
    k = cls(name=cls.cpp_kernel_name, sim=sim)
    build_mm_device(k, sim=sim, clk=k.clk, mem_dwidth=cls.width())
    return composite_top_spec(k, width=cls.width())
