"""wide_ring.py -- a 512-bit input written across four 128-bit banks, large banks beside a register view.

The test vehicle of ``plans/stream_width_and_views.md``: the emitter example's front end
(``docs/examples/aoa_detect/arch.md``, *The DUT and its devices*) reduced to the two things its system
top lacked -- a sample stream **wider than the bus** (Part A) and, in one slave adaptor, BRAM windows
**larger than 4 KB** beside a 4 KB register view (Part B)::

    s_cmd  -> +---------------+ ring_b0 .. ring_b3 (BramIFMaster, write) -> port B of window b
    s_data => | WideRingWriter|   (512 bits: lane b of each word to bank b)
    m_resp <- |               | s_cfg / m_status <-> the register view 'regs'
              +---------------+ m_rd (MRCmd) -> MemRStream --m_mem--> crossbar --> the adaptor

``s_data`` is 512 bits from the testbench; everything else -- the bus, the banks, the commands, the
reader -- is 128.  Word *i* of a block is written to all four banks at once, lane *b* (bits
``128b .. 128b+127``) to bank *b* at ``waddr + i``: a word a cycle, each bank written once a cycle.

**The adaptor** holds the four windows (``bank_words`` words of 128 bits each, 4 KB to 256 KB) and the
register bank ``regs`` (4 KB), in declaration order; where each sits is the adaptor's layout
(:func:`~waveflow.hw.mm_device.layout_of`), which the reads below take their addresses from.

**One command** (:class:`WideCmd`): ``n`` 512-bit words to write at ``waddr``, then ``rcount`` reads to
forward to the reader, ``rlen`` words each, the first at ``raddr`` -- a bus word address within the
device -- and each next one a bank further (the windows' stride).  So a command reads a block back
from every bank (``rcount = 4``), or reads anything else in the device once (``rcount = 1``): the
register view's status, or the adaptor's hole, which the bus answers with zeros.  A block leaving a
bank is refused whole (``OUT_OF_RANGE``): its payload consumed, nothing written, nothing forwarded.

**The register view.**  The kernel takes a :class:`WideCfg` whenever the host commits one (without
blocking, once a command is in; nobody does here: ``mark`` stays 0) and publishes a :class:`WideStat`
after every command: the 512-bit words written so far, and the latest ``mark``.  A command that writes
nothing leaves it as it was, so a read of it forwarded by such a command sees one value however the
status and the read race.

The HLS body is hand-written (``src/wide_ring_task.h``); :meth:`WideRingWriter.run_iter` is the pysim
golden.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import ClassVar

import numpy as np

from examples.bram_ring.bram_ring import FREQ, RING_BASE, WORD_BITS, XBAR, RingResp, RingStatus
from waveflow.hw.bram import BramIFMaster, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import StreamIFMaster, StreamIFSlave
from waveflow.hw.mem_stream import KernelTask, MRCmd
from waveflow.hw.mm_device import BramWindow, RegBank
from waveflow.simulation.simobj import ProcessGen

#: The bus, the banks, the commands: 128 bits.  The sample input is :data:`WORD_BITS` (512).
BUS_BITS = 128
#: Banks: one 128-bit lane of the sample word each.
N_BANKS = WORD_BITS // BUS_BITS
#: 64-bit chunks of a bus word and of a sample word.
BUS_CHUNKS, WORD_CHUNKS = BUS_BITS // 64, WORD_BITS // 64

U8 = IntField.specialize(bitwidth=8, signed=False)
U16 = IntField.specialize(bitwidth=16, signed=False)
U32 = IntField.specialize(bitwidth=32, signed=False)


class WideCmd(DataList):
    """Write ``n`` sample words at ``waddr`` of every bank, then forward ``rcount`` reads of ``rlen``
    words, the first at bus word ``raddr``, each next one a bank's stride further."""

    include_filename: ClassVar[str | None] = "wide_ring_cmd.h"
    elements: ClassVar[dict] = {
        "tx_id":  {"schema": U16, "description": "transaction id, echoed on the response"},
        "waddr":  {"schema": U16, "description": "first word written in each bank"},
        "n":      {"schema": U16, "description": "512-bit words to write (0: none)"},
        "raddr":  {"schema": U32, "description": "the first read's bus word address in the device"},
        "rlen":   {"schema": U16, "description": "words each read"},
        "rcount": {"schema": U8, "description": "reads to forward (0: none), a bank apart"},
    }


class WideCfg(DataList):
    """The register view's configuration: a mark the status echoes."""

    include_filename: ClassVar[str | None] = "wide_ring_cfg.h"
    elements: ClassVar[dict] = {
        "mark": {"schema": U16, "description": "echoed in every status after it arrives"},
    }


class WideStat(DataList):
    """The register view's status, after every command."""

    include_filename: ClassVar[str | None] = "wide_ring_stat.h"
    elements: ClassVar[dict] = {
        "words": {"schema": U32, "description": "512-bit words written so far"},
        "mark":  {"schema": U16, "description": "the latest configuration's mark"},
    }


@dataclass
class WideRingWriter(FreeRunMod):
    """The wide ring's writer: one firing, one :class:`WideCmd`.  A type a bank depth and a leaf
    (:func:`wide_ring_writer`).  Its ports are each its endpoint's width (``endpoint_port_widths``):
    ``s_data`` 512 bits in its csynth top, the rest 128."""

    endpoint_port_widths: ClassVar[bool] = True
    bank_words: ClassVar[int] = 256
    bram_leaf: ClassVar[str] = "mm_bram_port_pipe"

    nelem: HwParam[int] = 256
    rd_base: HwParam[int] = RING_BASE
    clk: Clock = field(default_factory=lambda: Clock(freq=FREQ))

    def __post_init__(self) -> None:
        super().__post_init__()
        sim, w = self.sim, BUS_BITS
        self.s_cmd = StreamIFSlave(name=f"{self.name}_s_cmd", sim=sim, bitwidth=w)
        self.s_data = StreamIFSlave(name=f"{self.name}_s_data", sim=sim, bitwidth=WORD_BITS)
        self.m_resp = StreamIFMaster(name=f"{self.name}_m_resp", sim=sim, bitwidth=w)
        self.m_rd = StreamIFMaster(name=f"{self.name}_m_rd", sim=sim, bitwidth=w, has_tlast=False)
        self.s_cfg = StreamIFSlave(name=f"{self.name}_s_cfg", sim=sim, bitwidth=w)
        self.m_status = StreamIFMaster(name=f"{self.name}_m_status", sim=sim, bitwidth=w)
        for ep in (self.s_cmd, self.s_data, self.m_resp, self.m_rd, self.s_cfg, self.m_status):
            self.add_endpoint(ep)
        self.elem = word_element(w)
        self.ring = []
        for b in range(N_BANKS):
            ep = BramIFMaster(name=f"{self.name}_ring_b{b}", sim=sim, element_type=self.elem,
                              nelem=int(self.nelem), access="write")
            setattr(self, f"ring_b{b}", ep)
            self.add_endpoint(ep)
            self.ring.append(ep)
        self.words = 0
        self.mark = 0

    @classmethod
    def layout(cls):
        """The adaptor's layout (offsets within the device, no base): what the reads address."""
        from waveflow.hw.mm_device import layout_of

        return layout_of(cls, mem_dwidth=BUS_BITS)

    @classmethod
    def stride(cls) -> int:
        """Bus words from one bank's window to the next (the layout's)."""
        lay = cls.layout()
        return (lay["ring1"].base - lay["ring0"].base) // (BUS_BITS // 8)

    def kernel_task(self) -> KernelTask:
        return KernelTask(task_fn="wide_ring_task", header="wide_ring_task.h",
                          signature=("s_cmd", "s_data", "m_resp", "m_rd", "s_cfg", "m_status",
                                     *(f"ring_b{b}" for b in range(N_BANKS))),
                          template_args=(int(self.nelem), int(self.rd_base) // (BUS_BITS // 8),
                                         self.stride()))

    def in_range(self, cmd: WideCmd) -> bool:
        """The block stays in a bank."""
        return int(cmd.waddr) + int(cmd.n) <= int(self.nelem)

    def read_cmds(self, cmd: WideCmd) -> list[MRCmd]:
        """The reads the command forwards, on the bus's word addresses (``MemRStream``'s pointer has
        no base)."""
        first = int(self.rd_base) // (BUS_BITS // 8) + int(cmd.raddr)
        return [MRCmd(addr=first + j * self.stride(), len=int(cmd.rlen))
                for j in range(int(cmd.rcount))]

    def run_iter(self) -> ProcessGen[None]:
        cmd = yield from self.s_cmd.get_schema(WideCmd)         # the blocking read first
        # A configuration, without blocking, once the command is in: at most one is waiting (the
        # register bank holds one snapshot until it is taken), so one try is all of them.
        cfg = yield from self.s_cfg.get_schema_nb(WideCfg)
        if cfg is not None:
            self.mark = int(cfg.mark)
        ok, n = self.in_range(cmd), int(cmd.n)
        if n:
            words = yield from self.s_data.get(nwords_max=n)
            t0 = self.env.now - (n - 1) * self.clk.period          # the first word's arrival
            if ok:
                rows = np.asarray(words, dtype=np.uint64).reshape(n, WORD_CHUNKS)
                for b in range(N_BANKS):                            # the banks, overlapped with it
                    lane = rows[:, b * BUS_CHUNKS:(b + 1) * BUS_CHUNKS]
                    yield from self.ring[b].write_pipelined(lane, int(cmd.waddr), t_start=t0)
                self.words += n
        if ok:
            for m in self.read_cmds(cmd):
                yield from self.m_rd.write(m)
        yield from self.m_resp.write(RingResp(tx_id=int(cmd.tx_id),
                                              status=RingStatus.OK if ok else RingStatus.OUT_OF_RANGE))
        yield from self.m_status.write(WideStat(words=self.words, mark=self.mark))


def wide_ring_writer(bank_words: int = 256, bram_leaf: str = "mm_bram_port_pipe",
                     port_widths: bool = True) -> type[WideRingWriter]:
    """The writer type whose banks are *bank_words* words of 128 bits (a power of two: a
    ``bram_t2p``'s depth) and whose windows' port A is *bram_leaf*: a window a bank, port B
    ``ring_b<b>``, then the register view ``regs``.  The csynth'd top is the depth's
    (``wide_ring_<bank_words>``), whatever the leaf.  *port_widths* ``False`` is the type whose csynth
    top has every stream port at the bus width -- a type the system top must refuse, its 512-bit
    link meeting a 128-bit port."""
    return _wide_ring_writer(int(bank_words), str(bram_leaf), bool(port_widths))


@cache
def _wide_ring_writer(bank_words: int, bram_leaf: str, port_widths: bool) -> type[WideRingWriter]:
    if bank_words < 2 or bank_words & (bank_words - 1):
        raise ValueError(f"bank_words must be a power of two (a bram_t2p's depth), got {bank_words}")
    views = tuple(BramWindow(f"ring{b}", nelem=bank_words, port=f"ring_b{b}", access="write",
                             bram_leaf=bram_leaf) for b in range(N_BANKS))
    views += (RegBank("regs", cfg_port="s_cfg", status_port="m_status", cfg_type=WideCfg,
                      status_type=WideStat),)
    leaf = {"mm_bram_port": "", "mm_bram_port_pipe": "Pipe"}[bram_leaf]
    name = f"WideRingWriter{bank_words}{leaf}" + ("" if port_widths else "BusPorts")
    return dataclass(type(name, (WideRingWriter,), {
        "__module__": __name__, "bank_words": bank_words, "bram_leaf": bram_leaf, "mm_views": views,
        "endpoint_port_widths": port_widths, "cpp_kernel_name": f"wide_ring_{bank_words}",
        "__annotations__": {"nelem": HwParam[int]}, "nelem": bank_words}))


SCHEMA_CLASSES = [WideCmd, WideCfg, WideStat]


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WideScenario:
    """The commands and their payloads (``(n, 8)`` ``uint64`` rows a command), the responses and
    the reader's words in order (``(m, 2)`` rows)."""

    cmds: tuple
    data: tuple
    want_resp: tuple
    want_out: np.ndarray
    label: str = ""


def payload(block: int, n: int) -> np.ndarray:
    """*n* distinct sample words for *block*: ``(n, 8)`` ``uint64`` rows, every chunk different."""
    i = np.arange(n, dtype=np.uint64)[:, None]
    c = np.arange(WORD_CHUNKS, dtype=np.uint64)[None, :]
    return ((c + np.uint64(1)) << np.uint64(40)) | (np.uint64(block) << np.uint64(24)) | i


def lane(words: np.ndarray, b: int) -> np.ndarray:
    """Bank *b*'s words of a block: lane *b* of each sample word, ``(n, 2)``."""
    return np.asarray(words)[:, b * BUS_CHUNKS:(b + 1) * BUS_CHUNKS]


def edges_scenario(bank_words: int = 256, bram_leaf: str = "mm_bram_port_pipe",
                   slot: int = 32) -> WideScenario:
    """Every edge of the layout, read over the bus after it is written:

    1. a block at the start of every bank, read back from every bank;
    2. a block at the **end** of every bank (its last word the bank's last), read back;
    3. a refused block (it would run past the end): nothing written, nothing forwarded;
    4. the register view's status -- two blocks of *slot* words written -- at its offset in the layout;
    5. the hole: its first two words, and its last word (the last of the adaptor's span) -- zeros.
    """
    cls = wide_ring_writer(bank_words, bram_leaf)
    lay, bpw = cls.layout(), BUS_BITS // 8
    regs = lay["regs"]
    used = max(v.base + v.window for v in lay.views.values())
    ne = int(bank_words)
    cmds, data, resp, out = [], [], [], []

    def add(waddr, n, raddr, rlen, rcount, words=None, ok=True):
        tx = len(cmds) + 1
        cmds.append(WideCmd(tx_id=tx, waddr=waddr, n=n, raddr=raddr, rlen=rlen, rcount=rcount))
        data.append(np.zeros((0, WORD_CHUNKS), dtype=np.uint64) if words is None else words)
        resp.append(RingResp(tx_id=tx, status=RingStatus.OK if ok else RingStatus.OUT_OF_RANGE))

    for j, waddr in enumerate((0, ne - slot)):                      # 1 and 2
        words = payload(j, slot)
        add(waddr, slot, lay["ring0"].base // bpw + waddr, slot, N_BANKS, words)
        out += [lane(words, b) for b in range(N_BANKS)]
    add(ne - slot // 2, slot, 0, slot, N_BANKS, payload(99, slot), ok=False)       # 3
    nstat = int(regs.nstat)                                           # 4
    add(0, 0, (regs.status_addr) // bpw, nstat, 1)
    stat = np.asarray(WideStat(words=2 * slot, mark=0).serialize(word_bw=BUS_BITS), dtype=np.uint64)
    out.append(stat.reshape(-1, BUS_CHUNKS))
    span = lay.span
    if used < span:                                                   # 5
        add(0, 0, used // bpw, 2, 1)
        add(0, 0, span // bpw - 1, 1, 1)
        out.append(np.zeros((3, BUS_CHUNKS), dtype=np.uint64))
    return WideScenario(tuple(cmds), tuple(data), tuple(resp), np.concatenate(out), label="edges")


def write_scenario(root, sc: WideScenario) -> None:
    """``<root>/vectors/{cmd,data}``: one burst a command, one burst its payload (empty for none)."""
    from waveflow.utils.burst_io import write_burst_bundle

    v = Path(root) / "vectors"
    write_burst_bundle([np.asarray(c.serialize(word_bw=BUS_BITS), dtype=np.uint64) for c in sc.cmds],
                       v / "cmd", word_chunks=BUS_CHUNKS)
    write_burst_bundle([np.asarray(d, dtype=np.uint64) for d in sc.data if len(d)], v / "data",
                       word_chunks=WORD_CHUNKS)


def check_outputs(resp_words, out_words, sc: WideScenario, where: str = "") -> None:
    """The responses field by field, and every word the reader returned."""
    from examples.bram_ring.bram_ring import Scenario, check_outputs as ring_check

    ring_check(resp_words, out_words, Scenario(sc.cmds, sc.data, sc.want_resp, sc.want_out),
               N_BANKS, where=where)


# ---------------------------------------------------------------------------
# The system
# ---------------------------------------------------------------------------

def wide_ring_system(bank_words: int = 256, bram_leaf: str = "mm_bram_port_pipe",
                     scenario: str = "edges", n_cycles: int | None = None, port_widths: bool = True):
    """The writer's device (four windows and the register view in one adaptor), a ``MemRStream``
    reader and a 128-bit crossbar, as ``HwSystem(sim, dut)``; the command driver (128 bits), the
    sample driver (**512**), the response and data sinks (128) are the testbench."""
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink

    if scenario != "edges":
        raise ValueError(f"wide_ring_system: the scenario is 'edges', got {scenario!r}")
    sc = edges_scenario(bank_words, bram_leaf)
    w = BUS_BITS
    sim = Simulation()
    clk = Clock(freq=FREQ)
    k = wide_ring_writer(bank_words, bram_leaf, port_widths)(name="wr", sim=sim, clk=clk)
    dev = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=w, prefix="wr_")
    rd = MemRStream(name="rd", sim=sim, mem_dwidth=w, clk=clk)
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=1, nports_slave=1,
                           bitwidth=w, **XBAR)
    xbar.bind("master_0", rd.m_mem)
    slaves, ranges = dev.ranges(RING_BASE)
    for i, sl in enumerate(slaves):
        xbar.bind(f"slave_{i}", sl)
    assign_address_ranges(slaves, ranges)

    def link(name, master, slave, bw=w, depth=None):
        kw = {} if depth is None else {"depth": int(depth)}
        i = StreamIF(name=name, sim=sim, clk=clk, bitwidth=bw, **kw)
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)
        return i

    nmax = max(int(c.n) for c in sc.cmds)
    cmd_drv = StreamDriver(name="cmd_drv", sim=sim, bitwidth=w, in_bundle="vectors/cmd",
                           has_tlast=True)
    data_drv = StreamDriver(name="data_drv", sim=sim, bitwidth=WORD_BITS, in_bundle="vectors/data",
                            has_tlast=True)
    resp_snk = StreamSink(name="resp_snk", sim=sim, bitwidth=w, out_bundle="vectors/resp",
                          has_tlast=True)
    out_snk = StreamSink(name="out_snk", sim=sim, bitwidth=w, out_bundle="vectors/out",
                         queue_size=max(nmax, 64))
    link("cmd_if", cmd_drv.stream_ep, k.s_cmd, depth=8)
    link("data_if", data_drv.stream_ep, k.s_data, bw=WORD_BITS, depth=nmax)
    link("resp_if", k.m_resp, resp_snk.stream_ep)
    link("out_if", rd.m_out, out_snk.stream_ep)
    rd_link = link("k_rd", k.m_rd, rd.s_cmd, depth=8)          # kernel to kernel: a FIFO at RTL
    dut = DutTop.of(f"wide_ring_{bank_words}", sim, comps=[dev, rd], ifs=[xbar, rd_link])

    def words(sink, k_):
        return np.concatenate(sink.words) if sink.words else np.zeros((0, k_), dtype=np.uint64)

    def check(sysm):
        check_outputs(words(resp_snk, BUS_CHUNKS), words(out_snk, BUS_CHUNKS), sc, where="pysim: ")
        return sysm

    if n_cycles is None:          # the RTL run's bound: two cycles a word moved, and a margin
        n_cycles = 2 * sum(int(c.n) + int(c.rcount) * int(c.rlen) for c in sc.cmds) + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=lambda root: write_scenario(root, sc),
                    check=check,
                    fresh=lambda: wide_ring_system(bank_words, bram_leaf, scenario, n_cycles,
                                                   port_widths))
    sysm.clk, sysm.data_width = clk, w
    sysm.scenario, sysm.bank_words, sysm.bram_leaf = sc, bank_words, bram_leaf
    sysm.writer, sysm.device, sysm.reader, sysm.xbar = k, dev, rd, xbar
    sysm.resp_snk, sysm.out_snk = resp_snk, out_snk
    return sysm


def kernel_top_spec(bank_words: int):
    """The writer's csynth top (``composite_top_spec``), elaborated as the system top elaborates it: a
    fresh writer named for its top, its ring ports bound to twins of the windows a device of its own
    gives it (``bind_window_twins``: the ``latency=`` pragma is the window's), its streams free (a
    top's boundary carries no depth, and the register bank's links have one)."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.build.system_top import bind_window_twins
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation

    cls = wide_ring_writer(bank_words)
    held = cls(name=cls.cpp_kernel_name, sim=Simulation())
    build_mm_device(held, sim=held.sim, clk=held.clk, mem_dwidth=BUS_BITS)
    fresh = cls(name=cls.cpp_kernel_name, sim=Simulation())
    bind_window_twins(fresh, held)
    return composite_top_spec(fresh, width=BUS_BITS)


__all__ = ["BUS_BITS", "N_BANKS", "SCHEMA_CLASSES", "WideCfg", "WideCmd", "WideRingWriter",
           "WideScenario", "WideStat", "check_outputs", "edges_scenario", "kernel_top_spec", "lane",
           "payload", "wide_ring_system", "wide_ring_writer", "write_scenario"]
