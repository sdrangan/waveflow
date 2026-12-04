"""search_unit.py -- the systolic unit on ``SystolicEngine`` (``plans/aoa_devices_rtl.md``, Part D, *Then the
unit itself*; ``plans/systolic_engine_fed.md``, *Then*).

The search of one channel's block (``AoaGolden.search``, ``plans/aoa_search_engine.md``) is two engine
commands and a dot product:

1. the Gram matrix ``conj(Q) = Aᴴ·A`` of the block as the ring holds it (``x[sample][antenna]``, ``A`` =
   ``k x m`` = 256 x 16): one ``GRAM`` command of one panel, rounded to ``q_shift`` and saturated to
   ``q_bits`` (16);
2. the scan ``conj(W) = conj(Q)·conj(U)`` (16 x 16 by 16 x 256, ``conj(U)`` the steering table): one ``MUL``,
   rounded to ``q_shift + w_shift`` and saturated to ``w_bits`` (24);
3. ``p_l = sum_i Re(U) Re(W) - Im(U) Im(W)`` per direction, requantized (``p_shift``, ``p_bits``), and the
   direction of the largest ``p_l / scale_l`` (``AoaGolden.p_scale``: ``norm2_l`` times a constant).

**One engine for both commands** (the plan's question, *one engine or two*): two 16 x 16 engines a unit
would put two units at about 4,200 of the part's 4,272 DSPs, where the study prices a unit at one array.
One engine needs the two commands to round at their own places -- ``q_shift`` 8 against
``q_shift + w_shift`` 11 relative to their stored products -- which one output format cannot do; the
engine's option ``c_gram`` does it (``GRAM`` rounds to its own register, the width of ``c``), and ``C``
travels in 32-bit lanes because ``W`` is 24 bits (``SystolicEngine.c_lane_bits``).  ``Q`` comes out at
24 bits rounded at ``q_shift`` and is saturated to 16 here: one rounding, then a saturation, as the
golden's ``requant``.

:class:`SearchSeq` is the unit's sequencer, one job a firing, as :class:`~examples.aoa_detect.units.SearchUnit`
is modelled (one job at a time): read the block, forwarding it to the engine as ``GRAM``'s operand as it
arrives; read the slot's header (a header naming another block: ``LATE``, no scan); read ``Q`` back and
send the scan -- ``conj(Q)`` saturated, then ``conj(U)`` from its table; fold ``W`` into ``p`` as it
arrives; answer the direction.  :class:`SearchDevice` is the device: the sequencer, its engine
(:class:`UnitEngine`) and its ``MemRStream``, one HLS top.  The ring at one 512-bit bank (16 antennas a
word: the engine's word).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from examples.aoa_detect.golden import AoaGolden, requant
from examples.aoa_detect.ring import CInt16, PoolLayout, RingLayout
from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, Kind, ReadStatus, SlotHeader
from examples.aoa_detect.units import MSG_BW
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import (
    FramedStreamIFMaster,
    FramedStreamIFSlave,
    StreamIFMaster,
    StreamIFSlave,
)
from waveflow.hw.mem_stream import KernelTask, MemRStream, MRCmd
from waveflow.linalg.matmul import MatmulOp
from waveflow.linalg.systolic_engine import (
    CTRL_BITS,
    EngineResp,
    EngineStatus,
    SystolicEngine,
    command,
)
from waveflow.linalg.lanes import from_words, to_words
from waveflow.utils.fixputils import Format, OMode, QMode


def reg(W: int, I: int) -> Format:  # noqa: E741 -- (width, integer bits), as Format names them
    return Format(W, I, True, QMode.AP_RND, OMode.AP_SAT)


def formats(golden: AoaGolden) -> dict:
    """The engine's formats for *golden*'s shifts: ``a = b`` the stored 16-bit integers (the ring's
    samples, ``Q``, ``conj(U)``); ``c`` the scan's ``W`` (``w_bits``, its LSB ``2^(q_shift + w_shift)`` of
    the stored ``Q·U`` -- ``Q`` stored at ``2^q_shift``, so ``2^w_shift`` in stored units); ``c_gram`` the Gram
    matrix's (``w_bits`` wide, its LSB ``2^q_shift``), saturated to ``q_bits`` after."""
    c = golden.cfg
    if c.w_bits is None:
        raise ValueError("the unit stores W as the engine does: GoldenConfig.w_bits must be set")
    X = reg(16, 16)
    return {"a": X, "b": X, "c": reg(c.w_bits, c.w_bits + golden.w_shift),
            "c_gram": reg(c.w_bits, c.w_bits + golden.q_shift)}


#: The engine's sizes: the Gram matrix (``m = n = n_rx = 16``, ``kp = B = 256`` in one panel) and the scan
#: (``m = 16``, ``kp = 16``, ``n = L = 256``), on a 16 x 16 array at 16 lanes and 512-bit words -- or an 8 x 8
#: at 8 lanes and 256-bit words (an engine's word holds no more values than its ``C``), the ring's 512-bit
#: words re-worded by the sequencer.
ENGINES = {16: dict(Mmax=16, Kmax=256, Nmax=256, Pmax=1, R=16, C=16, L=16, word_bits=512, form=4),
           8: dict(Mmax=16, Kmax=256, Nmax=256, Pmax=1, R=8, C=8, L=8, word_bits=256, form=4)}
ENGINE = ENGINES[16]


def unit_engine(golden: AoaGolden | None = None) -> type[SystolicEngine]:
    """``SystolicEngine`` with ``GRAM``'s own output format (``c_gram``) for *golden*'s shifts."""
    g = golden or AoaGolden()
    key = (g.q_shift, g.w_shift, g.cfg.w_bits)
    if key not in _ENGINES:
        cg = formats(g)["c_gram"]

        class UnitEngine(SystolicEngine):
            c_gram: ClassVar[Format | None] = cg

        UnitEngine.__qualname__ = UnitEngine.__name__ = f"UnitEngine_q{key[0]}_w{key[1]}"
        _ENGINES[key] = UnitEngine
    return _ENGINES[key]


_ENGINES: dict = {}


@dataclass
class SearchSeq(FreeRunMod):
    """The unit's sequencer: one :class:`ArrivalJob` a firing, its search on the engine, one
    :class:`ArrivalResult` (``src/aoa_search_seq_task.h``)."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_search_seq"
    #: The loop-depth check's exemption (``waveflow/hw/loop_check.py``): the block is read a word a
    #: cycle as the body forwards it, and each engine reply is read in full before the request that
    #: waits on it -- the scan's operands after ``Q``, the result after ``W`` -- so neither link into the
    #: sequencer backs up its writer on the cycle.  The link into the engine (a 256-word burst through
    #: depth 2) stays flagged: the engine takes its whole input without waiting on its output (``A``'s
    #: FIFO holds a whole ``A``, each loader a free block), shown live at RTL (``search_system_build``).
    drains_inputs: ClassVar[bool] = True

    layout: RingLayout = field(default_factory=lambda: RingLayout(n_banks=1))
    bank_bases: tuple = ()
    hdr_base: int = 0
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: The engine's array side (:data:`ENGINES`).
    A: int = 16

    @property
    def ew(self) -> int:
        """The engine's word."""
        return int(ENGINES[int(self.A)]["word_bits"])

    def __post_init__(self) -> None:
        super().__post_init__()
        lay = self.layout
        if not (lay.n_banks == 1 or (lay.wpc == 2 and lay.n_banks in (2, 4))):
            raise ValueError(f"{self.name}: the unit reads the ring at one bank (a sample a word) or, two "
                             f"words a cycle, at 2 or 4 banks; got {lay.n_banks} banks, wpc = {lay.wpc}")
        if not self.bank_bases:
            self.bank_bases, self.hdr_base = lay.bus_map()
        dw, w = lay.bank_bits, self.ew
        self.fmt = formats(self.golden)
        self.s_job = FramedStreamIFSlave(name=f"{self.name}_s_job", sim=self.sim, bitwidth=MSG_BW)
        self.m_res = FramedStreamIFMaster(name=f"{self.name}_m_res", sim=self.sim, bitwidth=MSG_BW)
        self.m_rcmd = StreamIFMaster(name=f"{self.name}_m_rcmd", sim=self.sim, bitwidth=dw, has_tlast=False)
        self.s_data = StreamIFSlave(name=f"{self.name}_s_data", sim=self.sim, bitwidth=dw, has_tlast=False)
        self.m_eng = FramedStreamIFMaster(name=f"{self.name}_m_eng", sim=self.sim, bitwidth=w)
        self.s_eng = FramedStreamIFSlave(name=f"{self.name}_s_eng", sim=self.sim, bitwidth=w)
        self.s_est = FramedStreamIFSlave(name=f"{self.name}_s_est", sim=self.sim, bitwidth=CTRL_BITS)
        for ep in (self.s_job, self.m_res, self.m_rcmd, self.s_data, self.m_eng, self.s_eng, self.s_est):
            self.add_endpoint(ep)
        g = self.golden
        # conj(U), n_rx x L, as the scan's B; U's parts and norm2 for p and the largest
        self.ubar = (g.Ur.T.astype(np.int64), (-g.Ui.T).astype(np.int64))
        #: Per job: ``(tx_id, job taken, block read, result sent)``, in seconds.
        self.log: list[tuple[int, float, float, float]] = []

    # -- the words the sequencer sends the engine ----------------------------------------------------
    def gram_cmd(self, tx_id: int):
        lay = self.layout
        return command(tx_id, MatmulOp.GRAM, lay.n_rx, lay.B, lay.n_rx)

    def scan_cmd(self, tx_id: int):
        return command(tx_id, MatmulOp.MUL, self.layout.n_rx, self.layout.n_rx, self.golden.cfg.L)

    def b_words(self) -> np.ndarray:
        """``conj(U)``'s words: the scan's ``B``, the same for every job (the body's table)."""
        return np.asarray(to_words(*self.ubar, self.fmt["b"], 16, self.ew), np.uint64)

    def q_of(self, words) -> tuple[np.ndarray, np.ndarray]:
        """``conj(Q)`` from the engine's words: 24 bits rounded at ``q_shift``, saturated to ``q_bits``."""
        n, qb = self.layout.n_rx, self.golden.cfg.q_bits
        re, im = from_words(words, n * n, self.fmt["c_gram"], 32, self.ew)
        lo, hi = -(1 << (qb - 1)), (1 << (qb - 1)) - 1
        return np.clip(re, lo, hi).reshape(n, n), np.clip(im, lo, hi).reshape(n, n)

    def answer(self, tx_id: int, wre, wim) -> ArrivalResult:
        """``p`` from ``conj(W)``, then the direction of the largest ``p / scale`` (as the golden)."""
        g, c = self.golden, self.golden.cfg
        Ur, Ui = g.Ur.T, g.Ui.T
        p = requant((Ur * wre - Ui * wim).sum(axis=0), g.p_shift, c.p_bits, c.mode, c.fixed)
        ell = int(np.argmax(p / g.p_scale))
        return ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx_id, status=ReadStatus.OK, ell=ell, p=int(p[ell]))

    def block_words(self, ring_words) -> np.ndarray:
        """The block as ``GRAM``'s operand: the ring's words, or at a narrower engine word re-worded (the
        same 16-bit samples, a ring word's ``n_rx`` into ``ring / engine`` words)."""
        lay = self.layout
        if self.ew == lay.bank_bits:
            return np.asarray(ring_words, np.uint64)
        re, im = from_words(np.asarray(ring_words, np.uint64), lay.B * lay.n_rx, self.fmt["a"], 16, lay.bank_bits)
        return np.asarray(to_words(re, im, self.fmt["a"], 16, self.ew), np.uint64)

    def run_iter(self):
        lay, wb, period = self.layout, self.layout.word_bytes, self.clk.period
        w = self.ew
        job = yield from self.s_job.get_schema(ArrivalJob)
        t0 = self.env.now
        ch, slot, tx = int(job.channel), int(job.slot), int(job.tx_id)
        a = self.bank_bases[lay.bank_of(ch)] + lay.chan_addr(slot, ch) * wb
        yield from self.m_rcmd.write(MRCmd(addr=a // wb, len=lay.chan_words))
        yield from self.m_eng.write(np.asarray(self.gram_cmd(tx).serialize(word_bw=w), np.uint64))
        block = np.asarray((yield from self.s_data.get(nwords_max=lay.chan_words)), np.uint64)
        # forwarded a word a cycle as it arrives -- the burst's first word a burst's length ago -- or
        # re-worded, an engine word a cycle from the first ring word
        first = self.env.now - (len(block) - 1) * period
        ew_words = self.block_words(block)
        if self.ew > lay.bank_bits:
            # joined: an engine word once its last ring word is in (ew / bank_bits of them), the last a
            # cycle after the block's last ring word -- anchored there (the engine waits on its input)
            nwe = np.asarray(ew_words).reshape(-1, max(1, self.ew // 64)).shape[0]
            yield from self.m_eng.write_pipelined(ew_words, first + (len(block) - nwe + 1) * period)
        else:
            yield from self.m_eng.write_pipelined(ew_words, first + period)
        t_read = self.env.now
        if isinstance(lay, PoolLayout):        # the pool's: a held buffer is never overwritten, no header
            ok = True
        else:
            yield from self.m_rcmd.write(MRCmd(addr=(self.hdr_base + lay.header_addr(slot) * wb) // wb, len=1))
            hdr = yield from self.s_data.get_schema(SlotHeader)
            ok = int(hdr.block) == int(job.block)
        if ok:
            yield from self.m_eng.write(np.asarray(self.scan_cmd(tx).serialize(word_bw=w), np.uint64))
        yield from self.s_eng.get_schema(EngineResp)
        qw = yield from self.s_eng.get()
        yield from self.s_est.get_schema(EngineStatus)
        if not ok:
            res = ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx, status=ReadStatus.LATE, ell=0, p=0)
        else:
            qr, qi = self.q_of(np.asarray(qw, np.uint64))
            yield from self.m_eng.write(np.asarray(to_words(qr, qi, self.fmt["a"], 16, w), np.uint64))
            yield from self.m_eng.write(self.b_words())
            yield from self.s_eng.get_schema(EngineResp)
            ww = yield from self.s_eng.get()
            yield from self.s_est.get_schema(EngineStatus)
            n, L = lay.n_rx, self.golden.cfg.L
            wre, wim = from_words(np.asarray(ww, np.uint64), n * L, self.fmt["c"], 32, w)
            res = self.answer(tx, wre.reshape(n, L), wim.reshape(n, L))
        # the body's own time, measured: its loops' fills and drains, and for a scan the largest direction
        A = int(self.A)
        fx, tl = SEQ_C12_EXTRA_CYCLES[(lay.n_banks, A)] if lay.wpc == 2 else (0, 0)
        yield self.env.timeout((SEQ_FIXED_CYCLES[A] + fx + ((SEQ_TAIL_CYCLES[A] + tl) if ok else 0)) * period)
        yield from self.m_res.write(res)
        self.log.append((tx, t0, t_read, self.env.now))

    @property
    def io_traits(self):
        """The engine's message traits (its ``a_mem``, ``b_mem``, ``c_mem``), as the engine names them."""
        from waveflow.linalg.formats import systolic_io_traits

        f = self.fmt
        return systolic_io_traits(f["a"], f["b"], f["c"], 16, 32)

    def kernel_task(self) -> KernelTask:
        """``aoa_search_seq_task`` (one bank of a sample a word, C = 8) or ``aoa_search_seq_nb_task`` (the
        ring in ``n_banks`` banks of ``bank_bits``, C = 12), ``src/aoa_search_seq_task.h``."""
        lay, g = self.layout, self.golden
        wb = lay.word_bytes
        sig = ("s_job", "m_res", "m_rcmd", "s_data", "m_eng", "s_eng", "s_est")
        framed = ("s_job", "m_res", "m_eng", "s_eng", "s_est")
        tail = (g.cfg.q_bits, g.p_shift, g.cfg.p_bits, self.io_traits.id, self.ew)
        base, hdr = int(self.bank_bases[0]) // wb, int(self.hdr_base) // wb
        if lay.n_banks == 1 and lay.bank_bits == 32 * lay.n_rx:
            return KernelTask(task_fn="aoa_search_seq_task", header="aoa_search_seq_task.h", signature=sig,
                              template_args=(lay.n_rx, lay.B, g.cfg.L, lay.C, base, hdr) + tail,
                              framed=framed)
        stride = (int(self.bank_bases[1]) - int(self.bank_bases[0])) // wb if lay.n_banks > 1 else 0
        if isinstance(lay, PoolLayout):        # the buffer pool: the job's slot a buffer, no header read
            return KernelTask(task_fn="aoa_search_seq_nb_pool_task", header="aoa_search_seq_task.h",
                              signature=sig,
                              template_args=(lay.n_rx, lay.B, g.cfg.L, lay.C, lay.n_banks, lay.bank_bits, base,
                                             stride) + tail,
                              framed=framed)
        return KernelTask(task_fn="aoa_search_seq_nb_task", header="aoa_search_seq_task.h", signature=sig,
                          template_args=(lay.n_rx, lay.B, g.cfg.L, lay.C, lay.n_banks, lay.bank_bits, base,
                                         stride, hdr) + tail,
                          framed=framed)


DATA_DEPTH = 32
#: The sequencer's own cycles after ``W``'s last word and the scan's status, by the array's side: the
#: largest of the ``L`` directions, a direction a cycle (``ARGMAX``), and the eight running bests' last pass
#: (``BEST``) -- ``L + 8`` -- and the rest of the scan's path through the body's loops (their fills and
#: drains), measured.  16 x 16: at RTL (xsim 2025.1, ``search_system``'s ``late`` run, its job alone: 2,033
#: cycles from the job's acceptance to its result, pysim 1,994 without them, the engine's core calibrated
#: at the point) 18 more.
#: 8 x 8 (``late``, its job alone: 4,554 cycles at RTL; pysim 4,603 with the 16 x 16's constants, the
#: engine's core on its default model -- its phase fit at 8 x 8 is not filed, ``plans/aoa_devices_rtl.md``):
#: the scan's path and the body's fixed cycles together 49 fewer, all of them here (below).
#: **Since the engine's array is RTL** (``plans/systolic_core_v2.md``, Phase 2a, 2026-12-03; xsim 2025.1, the same
#: runs): 16 x 16 as above, every result's cycle pysim's back to back (a search alone 2,063); 8 x 8 8 fewer
#: (a search alone 4,574 at RTL, pysim 4,582 at the HLS core's 254).
SEQ_TAIL_CYCLES = {16: 256 + 8 + 18, 8: 256 + 8 + 18 + 21 - 49 - 8}
#: The body's fixed cycles on every job, ``LATE`` or not, by the array's side: its loops' fills and drains
#: on the block's and ``Q``'s path.  16 x 16, measured as above: a ``LATE`` job 670 cycles, pysim 649
#: without them.  8 x 8: none -- pysim's ``LATE`` jobs ran 40 cycles longer than the RTL's (1,707 against
#: 1,667 and 1,668) with the 16 x 16's 21, so at none they still run 19 long: an over-count of pysim's 8 x 8
#: path (the block re-worded, ``Q``'s 64 words), not traced further.  The engine alone at 8 x 8 is pysim-fast
#: by 23, as at 16 x 16 (``aoa_points``).
SEQ_FIXED_CYCLES = {16: 21, 8: 0}
#: At ``C = 12`` (the ring in 2 or 4 banks; ``plans/aoa_site_c12_rtl.md``, Part C), v4's unit
#: (``search_device(R, A, ("no_store",), n_banks, 12)``): what the body's fixed cycles and the scan's tail
#: take beyond the above, by ``(n_banks, A)``, measured (xsim 2025.1, ``late12`` / ``values12``: a job alone, a
#: ``LATE`` one, back to back).  16 x 16 at either bank count: 3 on every job and 6 more on a scan (the
#: engine's ``no_store`` stage and the banked address); 8 x 8 on 2 x 512 (re-worded, as at C = 8): 3 on a scan
#: (its ``LATE`` jobs still run 16 and 17 long, as C = 8's 18 and 19); 8 x 8 on 4 x 256 (forwarded): 24 and
#: 20, not traced.
#: **Since the engine's array is RTL** (``search_device(R, A, (), n_banks, 12)``; ``plans/systolic_core_v2.md``,
#: Phase 2a, 2026-12-03; xsim 2025.1): 16 x 16 at either bank count -1 on every job and 2 more on a scan (the
#: ``no_store`` stage gone; ``values12`` exact, ``late12`` within 1); 8 x 8 on 2 x 512 1 on a scan (its ``LATE``
#: jobs run 22 and 21 long, as C = 8's 23 and 22); 8 x 8 on 4 x 256 20 and 22 (``values12`` exact, ``late12``
#: within 1).  Before: ``(3, 6)``, ``(3, 6)``, ``(0, 3)``, ``(24, 20)``.
SEQ_C12_EXTRA_CYCLES = {(2, 16): (-1, 2), (4, 16): (-1, 2), (2, 8): (0, 1), (4, 8): (20, 22)}


@dataclass
class SearchDevice(FreeRunMod):
    """The systolic unit's device: :class:`SearchSeq`, its engine and its ``MemRStream``, one HLS top.
    Its ports: ``s_job`` and ``m_res`` (the pool's), ``m_mem`` (the reader's, on the crossbar)."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_srch"
    #: The engine's scaling options (``waveflow.linalg.systolic_engine.CORE_OPTIONS``), none by default:
    #: a class attribute, set by :func:`search_device`, so no existing device's identity moves.
    core_options: ClassVar[tuple[str, ...]] = ()
    endpoint_port_widths: ClassVar[bool] = True
    build_fields: ClassVar[tuple] = ("layout",)

    layout: RingLayout = field(default_factory=lambda: RingLayout(n_banks=1))
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: The engine's pysim (``SystolicEngine.pysim``): ``"tasks"`` or ``"flat"``.
    engine_pysim: str = "tasks"
    #: The engine's array side (:data:`ENGINES`): 16 x 16 at 512-bit words, or 8 x 8 at 256.
    A: int = 16

    def __post_init__(self) -> None:
        from waveflow.hw.interface import StreamIF

        super().__post_init__()
        lay, dw = self.layout, self.layout.bank_bits
        bank_bases, hdr_base = lay.bus_map()
        f = formats(self.golden)
        kw = dict(sim=self.sim, clk=self.clk)
        self.seq = SearchSeq(name=f"{self.name}_seq", layout=lay, bank_bases=tuple(bank_bases),
                             hdr_base=hdr_base, golden=self.golden, A=int(self.A), **kw)
        from waveflow.linalg.systolic_engine import with_core_options

        eng_cls = with_core_options(unit_engine(self.golden), *self.core_options)
        self.eng = eng_cls(name=f"{self.name}_eng", a=f["a"], b=f["b"], c=f["c"],
                           pysim=self.engine_pysim, **ENGINES[int(self.A)], **kw)
        rtl = self.eng.array_kind == "rtl"       # Pmax 1: the array is RTL (plans/systolic_core_v2.md)
        self.rd = MemRStream(name=f"{self.name}_rd", mem_dwidth=dw, **kw)
        for comp in (self.seq, self.eng, self.rd):
            self.add_comp(comp)
        w = self.seq.ew
        for nm, m, s, bits, framed, depth in (
                ("rcmd", self.seq.m_rcmd, self.rd.s_cmd, dw, False, 2),
                ("data", self.rd.m_out, self.seq.s_data, dw, False, DATA_DEPTH),
                ("eng_in", self.seq.m_eng, self.eng.s_in, w, True, 2),
                ("eng_out", self.eng.s_out, self.seq.s_eng, w, True, 2),
                ("eng_st", self.eng.m_status, self.seq.s_est, CTRL_BITS, True, 2)):
            link = StreamIF(name=f"{self.name}_{nm}_if", bitwidth=bits, depth=depth,
                            **({"framed": True} if framed else {"has_tlast": False}), **kw)
            link.bind("master", m)
            link.bind("slave", s)
            self.add_if(link)
        # with the RTL array the engine's array ports ("feed", "sums") are boundary ports of the HLS top,
        # joined to the array inside the device's wrapper (names in graph order)
        self.boundary = (["s_job", "m_res", "feed", "sums", "m_mem"] if rtl
                         else ["s_job", "m_res", "m_mem"])
        self.s_job, self.m_res, self.m_mem = self.seq.s_job, self.seq.m_res, self.rd.m_mem
        if rtl:
            self.feed, self.sums = self.eng.feed, self.eng.sums
        self.cmd_headers = ("arrival_job.h", "arrival_result.h", "m_r_cmd.h", "slot_header.h")
        self.extra_includes = ("streamutils_hls.h", "hls_streamofblocks.h")

    @property
    def log(self):
        return self.seq.log


_SEARCH_DEVICES: dict = {}


def unit_top(R: int = 8, A: int = 16, opts=(), n_banks: int = 1, C: int = 8, store: str = "ring") -> str:
    """The device's top: ``aoa_srch``, ``_a<A>`` for other than 16, ``_r<R>`` for other than 8 slots, and
    ``_o<OPT>`` with the engine's scaling options (``OPT`` the core's option bits); at ``C = 12`` (the ring
    in ``n_banks`` banks, two words a cycle) ``aoa_srch_c12_<n>b...``."""
    from waveflow.linalg.systolic_engine import CORE_OPTIONS

    bits = sum(CORE_OPTIONS[o] for o in set(opts))
    head = "aoa_srch" if int(C) == 8 else f"aoa_srch_c{int(C)}_{int(n_banks)}b"
    return (head + ("" if int(A) == 16 else f"_a{int(A)}") + ("" if int(R) == 8 else f"_r{int(R)}")
            + (f"_o{bits}" if bits else "") + ("_pool" if store == "pool" else ""))


def search_device(R: int = 8, A: int = 16, opts=(), n_banks: int = 1, C: int = 8,
                  store: str = "ring") -> type[SearchDevice]:
    """The device type for a ring of *R* slots at one 512-bit bank (``C = 8``) or, at ``C = 12``, in
    *n_banks* banks two words a cycle (``RingLayout(C=12, n_banks=..., wpc=2)``), and an *A* x *A* engine
    with the scaling options *opts* (its top :func:`unit_top`): its addresses the layout's ``bus_map()``,
    as the front end places its views.  On the buffer pool (*store* ``"pool"``, ``PoolLayout``, C = 12):
    the top ends ``_pool``, the sequencer reads by buffer and no header."""
    R, A, opts, nb, C = int(R), int(A), tuple(sorted(set(opts))), int(n_banks), int(C)
    pool = store == "pool"
    if C == 8 and nb != 1:
        raise ValueError("at C = 8 the unit reads the ring at one bank")
    if pool and C != 12:
        raise ValueError("the pool's units are built at C = 12")
    if (R, A, opts, nb, C) == (8, 16, (), 1, 8) and not pool:
        return SearchDevice
    if (R, A, opts, nb, C, store) not in _SEARCH_DEVICES:
        if pool:
            lay = PoolLayout(C=C, n_banks=nb, R=R, wpc=2)
        else:
            lay = RingLayout(n_banks=1, R=R) if C == 8 else RingLayout(C=C, n_banks=nb, R=R, wpc=2)
        top = unit_top(R, A, opts, nb, C, store)
        side = A

        @dataclass
        class _Dev(SearchDevice):
            cpp_kernel_name: ClassVar[str | None] = top
            core_options: ClassVar[tuple[str, ...]] = opts
            layout: RingLayout = field(default_factory=lambda: lay)
            A: int = side

            def __post_init__(self) -> None:
                if self.layout != lay or int(self.A) != side:
                    raise ValueError(f"{self.name}: {top} is built for {lay} and A = {side}")
                super().__post_init__()

        _Dev.__name__ = _Dev.__qualname__ = f"SearchDevice{top[8:].replace('_', '').upper() or ''}"
        _SEARCH_DEVICES[R, A, opts, nb, C, store] = _Dev
    return _SEARCH_DEVICES[R, A, opts, nb, C, store]
