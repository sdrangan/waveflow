"""units.py -- the two unit types, in pysim (``docs/examples/aoa_detect/arch.md``, *The units*).

Each unit is a kernel beside its own memory reader (a ``MemRStream`` on the crossbar): it takes a job,
sends the reader the channel's block in its bank, then the slot's header in the header memory, and
answers one result.  The computation is the golden's (:class:`~examples.aoa_detect.golden.AoaGolden`),
so a unit's result is the golden's bit for bit; what the unit adds is the time.

* :class:`SearchUnit` -- the **systolic unit**, one arrival job: the Gram matrix and the direction
  scan (a.2, a.3), returning the best direction and its stored power.
* :class:`CheckUnit` -- the **vector unit**, one departure job: the power in the tracked direction
  (b.2), returning the stored departure statistic.

**Ports** (both units):

========== =========================================== ==========================================
port       stream                                      outside the kernel
========== =========================================== ==========================================
s_job      in: :class:`ArrivalJob` / :class:`DepartureJob`   the pool's dispatcher
m_res      out: :class:`ArrivalResult` / :class:`DepartureResult`  the pool's arbiter
m_rcmd     out: ``MRCmd``                              its ``MemRStream``'s ``s_cmd``
s_data     in: the ring's words                        its ``MemRStream``'s ``m_out``
========== =========================================== ==========================================

**The ring's contract** (``arch.md``): the header is read after the block's last word has arrived, and
a header that no longer says the job's block makes the result ``LATE``.

**Timing.**  The read is the reader's and the crossbar's and the window's, all calibrated or measured
(``timing.md``); the unit adds its computation:

* systolic, an ``A x A`` array, **analytic** until its HLS body is synthesized: the Gram matrix's upper
  tiles, ``B + 2A + 1`` cycles each, then the scan ``W = Q U``, ``n_rx`` cycles a tile of ``A x A``
  outputs plus ``2A + 1`` of fill, then :data:`TAIL_CYCLES` for the largest -- 1,880 cycles at
  ``A = 8``, 598 at ``A = 16``;
* vector, **measured** (``plans/aoa_devices_rtl.md``, Part B): hidden behind the read (16 lanes, a
  sample a cycle), then :data:`CHECK_TAIL_CYCLES` after the last word -- the header's read, its check,
  the requantization and the result.

The header read overlaps the computation; the result leaves when both are done.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import numpy as np

from examples.aoa_detect.golden import AoaGolden
from examples.aoa_detect.ring import CInt16, PoolLayout, RingLayout
from examples.aoa_detect.schemas import (
    ArrivalJob,
    ArrivalResult,
    DepartureJob,
    DepartureResult,
    Kind,
    ReadStatus,
    SlotHeader,
)
from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import (
    FramedStreamIFMaster,
    FramedStreamIFSlave,
    StreamIFMaster,
    StreamIFSlave,
)
from waveflow.hw.mem_stream import KernelTask, MemRStream, MRCmd

#: The platform the ring's windows are timed from (their leaf's records).
PLATFORM = (Path(__file__).resolve().parents[2] / "waveflow" / "calib" / "platforms"
            / "xczu48dr_250mhz_vitis2025_1")
#: The message streams' word width.
MSG_BW = 128
#: The systolic pipeline's tail after the last product (analytic).
TAIL_CYCLES = 20
#: The vector unit's tail, from its block's last word to its result: the header's 1-word read (issued
#: after the block), its check, ``pb``'s requantization, the result's write.  Measured at one bank
#: (``tests/examples/test_aoa_check_xsi.py``, xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at 4 ns): a job
#: alone takes 356 cycles from its word's acceptance to its result at RTL, pysim's read of the block 316
#: of them; the trace puts 39.5 between the block's last beat at the reader's port and the result.  It
#: was ``TAIL_CYCLES`` (20, analytic).  A constant with its source, not a platform record: the gate pins
#: the time exactly (``WANT_ALONE``), so a body that changes it fails there and is re-measured.
CHECK_TAIL_CYCLES = 39
#: At ``C = 12`` (the ring in 2 or 4 banks, ``plans/aoa_site_c12_rtl.md``, Part C; xsim 2025.1): one more -- a
#: job alone 357 cycles at 2 x 512 (661 at 4 x 256) against pysim's 356 (660) on 39, and every result of 24
#: back to back a cycle later a job; the banked address before the block's read.
CHECK_TAIL_CYCLES_C12 = 40
#: **On the buffer pool** the units read no header (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole
#: DUT*; xsim 2025.1): a check job alone ends 24 cycles sooner than the ring's (333 against 357 at 2 x 512,
#: 637 against 661 at 4 x 256, the header's round trip over the crossbar), a search job 1 cycle sooner.
#: Charged from cache v7 (the user's decision, 2026-12-01); v6 charged the pool the ring's.
POOL_CHECK_SAVED_CYCLES = 24
POOL_SEARCH_SAVED_CYCLES = 1


#: A search on ``SystolicEngine`` **as built**, measured back to back at RTL (xsim 2025.1,
#: ``plans/aoa_devices_rtl.md`` Part D, ``examples/systolic/aoa_points.json``): the Gram matrix and the
#: scan at ``n_rx = 16``, ``B = L = 256``, bound by the engine's input (128-bit words, both operands of the
#: Gram matrix streamed, 16-row panels), by the array's side.
ENGINE_AS_BUILT_CYCLES = {8: 5912, 16: 5160}
#: A search on the systolic unit as built on the **fed** engine (``search_unit.py``, ``SearchDevice``: one
#: ``SystolicEngine`` at 16 x 16 -- 512-bit words, ``GRAM``, ``Kmax`` 256 -- and its sequencer), measured at
#: RTL (xsim 2025.1, ``search_system.py``'s ``late`` run, a job alone): from the block's last word to the
#: result, one job at a time.  The engine alone runs the search's two commands in 612 cycles back to back
#: (``examples/systolic/aoa_points.json``, ``r16c16l16_fed``); the unit adds the Gram matrix's return to the
#: engine, the scan's 512 words of ``W`` and the largest of 256 directions.  **8 x 8** (``SearchDevice`` at
#: ``A = 8``: 256-bit words, ``GRAM``, ``Kmax`` 256, the ring's 512-bit words re-worded by the sequencer;
#: the same run, recorded 2026-11-29): a search alone 4,554 cycles from its job's acceptance, the block's
#: last word in the engine 574 cycles in (half the ring's rate, :data:`FED_WORD_BITS`), then 3,980 to
#: the result.  Back to back one every 4,554: the unit is latency-bound, a job at a time, at both sides.
ENGINE_FED_CYCLES = {16: 1715, 8: 3980}
#: The same with the engine's scaling options (``waveflow.linalg.systolic_engine.CORE_OPTIONS``; the unit
#: ``search_unit.search_device(R, A, opts)``), by option set and side, measured the same way (xsim 2025.1,
#: ``examples/systolic/engine_scale.json``, 2026-11-29): ``no_store`` +2 (one pipeline stage more, a command),
#: ``systolic_drain`` +32 at 16 x 16 and +14 at 8 x 8 (the run-out ``R`` steps longer, a command; one stage less
#: at 8 x 8), ``free_run`` -2, all three as the drain.  ``SearchUnit(engine="fed:<set>")``.
ENGINE_FED_OPT_CYCLES = {
    "no_store": {16: 1717, 8: 3982},
    "systolic_drain": {16: 1747, 8: 3994},
    "free_run": {16: 1713, 8: 3978},
    "all": {16: 1747, 8: 3994},
}
#: At ``C = 12`` (the ring in 2 or 4 banks, two words a cycle; ``plans/aoa_site_c12_rtl.md``, Part C): a search
#: alone on v4's unit (``search_device(R, A, ("no_store",), n_banks, 12)``) at RTL (xsim 2025.1) against this
#: model's, by ``(n_banks, A)``: 2,036 / 2,035 at 2 x 512 and 16 x 16, 4,557 / 4,556 at 2 x 512 and 8 x 8,
#: 2,340 / 2,339 at 4 x 256 and 16 x 16 (the block's 512 ring words joined two to an engine word) -- a
#: cycle a job, the banked address, as the check unit's (``CHECK_TAIL_CYCLES_C12``) -- and 4,646 / 4,604 at
#: 4 x 256 and 8 x 8 (the ring's word the engine's, forwarded): 42, measured, not traced.  Added to the
#: compute.
FED_C12_EXTRA_CYCLES = {(2, 16): 1, (2, 8): 1, (4, 16): 1, (4, 8): 42}
#: The fed engine's word by the array's side (``search_unit.ENGINES``): the block enters the engine a
#: word a cycle, so where its word is narrower than the ring's the block's last word is in the engine
#: after the reader has delivered it (8 x 8: 512 words of 256 bits against the bank's 256 of 512).
FED_WORD_BITS = {16: 512, 8: 256}


def systolic_cycles(n_rx: int, B: int, L: int, A: int, lanes: int | None = None) -> int:
    """A search's computation on an ``A x A`` array, after the block is read (analytic).

    A tile takes ``max(k, A*A/lanes, lanes)`` cycles -- its ``k`` inner steps, or the drain of its
    ``A x A`` outputs at ``lanes`` a cycle -- the period rule of ``SystolicEngine``
    (``waveflow.linalg.systolic_engine.period``), plus ``2A + 1`` of fill.  ``lanes`` defaults to ``A``,
    where the drain never binds; ``SystolicEngine`` is characterized up to 8 lanes
    (``plans/aoa_search_engine.md``), so a 16 x 16 array at ``lanes=8`` is the calibrated-range case."""
    if n_rx % A or L % A:
        raise ValueError(f"the array side {A} must divide n_rx = {n_rx} and L = {L}")
    lanes = int(lanes or A)
    t = n_rx // A

    def per(k: int) -> int:
        return max(k, A * A // lanes, lanes)

    gram = t * (t + 1) // 2 * (per(B) + 2 * A + 1)
    scan = t * (L // A) * per(n_rx) + 2 * A + 1
    return gram + scan + TAIL_CYCLES


@dataclass
class _Unit(FreeRunMod):
    """What both units share: the ring's layout and bus map, the reader's two streams, the read."""

    layout: RingLayout = field(default_factory=RingLayout)
    bank_bases: tuple = ()          # bytes, from RingLayout.bus_map()
    hdr_base: int = 0
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: A factor on the analytic compute cycles (1: as modelled; a study may perturb it).
    compute_scale: float = 1.0

    Job: ClassVar[type] = ArrivalJob
    Res: ClassVar[type] = ArrivalResult

    def __post_init__(self) -> None:
        super().__post_init__()
        lay = self.layout
        if not self.bank_bases:
            self.bank_bases, self.hdr_base = lay.bus_map()
        if len(self.bank_bases) != lay.n_banks:
            raise ValueError(f"{self.name}: {len(self.bank_bases)} bank bases for {lay.n_banks} banks")
        dw = lay.bank_bits
        # framed, a message a burst: what a pool's StreamDispatch and StreamArbiter carry
        self.s_job = FramedStreamIFSlave(name=f"{self.name}_s_job", sim=self.sim, bitwidth=MSG_BW)
        self.m_res = FramedStreamIFMaster(name=f"{self.name}_m_res", sim=self.sim, bitwidth=MSG_BW)
        # the reader's streams are packet-less, as MemRStream's are
        self.m_rcmd = StreamIFMaster(name=f"{self.name}_m_rcmd", sim=self.sim, bitwidth=dw,
                                     has_tlast=False)
        self.s_data = StreamIFSlave(name=f"{self.name}_s_data", sim=self.sim, bitwidth=dw,
                                    has_tlast=False)
        for ep in (self.s_job, self.m_res, self.m_rcmd, self.s_data):
            self.add_endpoint(ep)
        #: Per job: ``(tx_id, job taken, block read, result sent)``, in seconds.
        self.log: list[tuple[int, float, float, float]] = []

    def _read(self, job):
        """The channel's block, then the slot's header: ``((B, n_rx) re, im, intact)``."""
        lay, wb = self.layout, self.layout.word_bytes
        ch, slot = int(job.channel), int(job.slot)
        a = self.bank_bases[lay.bank_of(ch)] + lay.chan_addr(slot, ch) * wb
        yield from self.m_rcmd.write(MRCmd(addr=a // wb, len=lay.chan_words))
        x = yield from self.s_data.get_array(CInt16, lay.B * lay.n_rx)
        v = x.val.reshape(lay.B, lay.n_rx)
        return v["re"].astype(np.int64), v["im"].astype(np.int64)

    def _header_ok(self, job):
        lay, wb = self.layout, self.layout.word_bytes
        a = self.hdr_base + lay.header_addr(int(job.slot)) * wb
        yield from self.m_rcmd.write(MRCmd(addr=a // wb, len=1))
        hdr = yield from self.s_data.get_schema(SlotHeader)
        return int(hdr.block) == int(job.block)

    def compute_cycles(self) -> int:
        raise NotImplementedError

    def done_at(self, t0: float, t_read: float) -> float:
        """When the result is ready: the compute after the block is read."""
        return t_read + self.compute_scale * self.compute_cycles() * self.clk.period

    def late_done_at(self, t0: float):
        """When a ``LATE`` result is sent, the job taken at *t0*: ``None``, as a whole job (the vector unit's
        tail is short; no measurement says otherwise)."""
        return None

    def result(self, job, re, im):
        raise NotImplementedError

    def run_iter(self):
        job = yield from self.s_job.get_schema(self.Job)
        t0 = self.env.now
        re, im = yield from self._read(job)
        t_read = self.env.now
        if isinstance(self.layout, PoolLayout):     # a held buffer is never overwritten: no header
            ok = True
        else:
            ok = yield from self._header_ok(job)     # issued after the block's last word
        late_at = None if ok else self.late_done_at(t0)
        rest = (self.done_at(t0, t_read) if late_at is None else late_at) - self.env.now
        if rest > 0:
            yield self.env.timeout(rest)
        res = self.result(job, re, im) if ok else self.Res(kind=self.KIND, tx_id=job.tx_id,
                                                          status=ReadStatus.LATE)
        yield from self.m_res.write(res)
        self.log.append((int(job.tx_id), t0, t_read, self.env.now))


@dataclass
class SearchUnit(_Unit):
    """The systolic unit: one arrival job, a.2 and a.3 on an ``A x A`` array."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_search_unit"
    Job: ClassVar[type] = ArrivalJob
    Res: ClassVar[type] = ArrivalResult
    KIND: ClassVar[Kind] = Kind.ARRIVAL

    A: int = 8
    lanes: int | None = None        # the array's output lanes (None: A, the drain never binds)
    #: ``"analytic"``: the array's tiles (:func:`systolic_cycles`), what an engine fed at the ring's rate
    #: would take; ``"as_built"``: ``SystolicEngine`` as measured (:data:`ENGINE_AS_BUILT_CYCLES`);
    #: ``"fed"``: the unit built on the fed engine, as measured (:data:`ENGINE_FED_CYCLES`); ``"fed:<set>"``
    #: with the engine's scaling options (:data:`ENGINE_FED_OPT_CYCLES`).
    engine: str = "analytic"

    def compute_cycles(self) -> int:
        lay = self.layout
        if self.engine.startswith("fed:"):
            opt = self.engine.split(":", 1)[1]
            if opt not in ENGINE_FED_OPT_CYCLES:
                raise ValueError(f"{self.name}: no measured option set {opt!r} (have {sorted(ENGINE_FED_OPT_CYCLES)})")
            table = ENGINE_FED_OPT_CYCLES[opt]
            if (lay.n_rx, lay.B, self.golden.cfg.L) != (16, 256, 256) or self.A not in table:
                raise ValueError(f"{self.name}: the engine {self.engine} is measured at n_rx = 16, "
                                 f"B = L = 256 and A in {sorted(table)}")
            return table[self.A] + self._c12_extra()
        if self.engine in ("as_built", "fed"):
            table = ENGINE_AS_BUILT_CYCLES if self.engine == "as_built" else ENGINE_FED_CYCLES
            if (lay.n_rx, lay.B, self.golden.cfg.L) != (16, 256, 256) or self.A not in table:
                raise ValueError(f"{self.name}: the engine {self.engine} is measured at n_rx = 16, "
                                 f"B = L = 256 and A in {sorted(table)}")
            return table[self.A] + (self._c12_extra() if self.engine == "fed" else 0)
        if self.engine != "analytic":
            raise ValueError(f"{self.name}: engine must be 'analytic', 'as_built' or 'fed', got {self.engine!r}")
        return systolic_cycles(lay.n_rx, lay.B, self.golden.cfg.L, self.A, self.lanes)

    def _c12_extra(self) -> int:
        """At two words a cycle (``C = 12``), :data:`FED_C12_EXTRA_CYCLES`; none at C = 8."""
        lay = self.layout
        if lay.wpc != 2:
            return 0
        return FED_C12_EXTRA_CYCLES[(lay.n_banks, int(self.A))]

    def intake_cycles(self) -> int:
        """On the fed engine, the cycles from the reader's last word of the block to the engine's: the
        engine's words beyond the ring's (0 at 16 x 16; 256 at 8 x 8 on one 512-bit bank).  The model's
        reader is free after its own last word, the device's only after the engine's: a bank shared
        by several units is held longer at 8 x 8 than this model holds it."""
        if not self.engine.startswith("fed"):
            return 0
        lay = self.layout
        return max(0, lay.B * lay.n_rx * 32 // FED_WORD_BITS[self.A] - lay.chan_words)

    def done_at(self, t0: float, t_read: float) -> float:
        """When the result is ready: the block's last word in the engine (:meth:`intake_cycles` after the
        read), then the compute."""
        saved = POOL_SEARCH_SAVED_CYCLES if isinstance(self.layout, PoolLayout) else 0
        return (t_read + (self.intake_cycles() - saved) * self.clk.period
                + self.compute_scale * self.compute_cycles() * self.clk.period)

    #: **A late search skips the scan** (``plans/aoa_site_c12_rtl.md``, Part D; xsim 2025.1): the unit reads
    #: the block and the header, finds the header changed and answers ``LATE`` without the compute.  From
    #: taking the job to the result, measured at RTL, by ``(n_banks, A)`` at ``C = 8`` and ``(n_banks, A, 2)``
    #: at ``C = 12`` (two words a cycle).  Until 2026-11-30 the study charged a late search the whole search
    #: (the user's decision to apply it, from the v6 site records; the v3 and v4 / v5 records were made
    #: before it): at ``R = 2`` with one search unit the late reads fed each other, 139 against the RTL's 87.
    LATE_CYCLES = {(1, 16): 670, (1, 8): 1668, (4, 16): 670, (4, 8): 1668,
                   (2, 16, 2): 670, (2, 8, 2): 1686, (4, 16, 2): 974, (4, 8, 2): 1758}

    def late_done_at(self, t0: float):
        lay = self.layout
        k = (lay.n_banks, int(self.A), 2) if lay.wpc == 2 else (lay.n_banks, int(self.A))
        if k not in self.LATE_CYCLES:
            return None             # unmeasured: a whole search, as before
        return t0 + self.LATE_CYCLES[k] * self.clk.period

    def result(self, job, re, im):
        g = self.golden
        p = g.search(re, im)
        ell = int(np.argmax(p / g.p_scale))          # a.3, as the golden
        return ArrivalResult(kind=Kind.ARRIVAL, tx_id=job.tx_id, status=ReadStatus.OK, ell=ell,
                             p=int(p[ell]))


@dataclass
class CheckUnit(_Unit):
    """The vector unit: one departure job, b.2 in the tracked direction."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_check_unit"
    #: Its reader's words are taken as they come: after the read is issued the body waits on nothing
    #: but ``s_data`` (the data loop at II=1, a word a cycle), so the reader feeding it never stalls
    #: for want of a deeper link (``waveflow.hw.loop_check``; the RTL gates run the loop live).
    drains_inputs: ClassVar[bool] = True
    Job: ClassVar[type] = DepartureJob
    Res: ClassVar[type] = DepartureResult
    KIND: ClassVar[Kind] = Kind.DEPARTURE

    #: Complex multiply-accumulates a cycle: 16 lanes, a sample a cycle at 16 antennas, a sample every
    #: ``n_rx / 16`` cycles beyond.
    lanes: int = 16

    def compute_cycles(self) -> int:
        if self.layout.wpc != 2:
            return CHECK_TAIL_CYCLES
        return CHECK_TAIL_CYCLES_C12 - (POOL_CHECK_SAVED_CYCLES if isinstance(self.layout, PoolLayout) else 0)

    def done_at(self, t0: float, t_read: float) -> float:
        """The computation follows the words as they arrive, a sample every ``n_rx / lanes`` cycles, so
        it ends ``B * n_rx / lanes`` cycles after the read began at the earliest, then the tail."""
        lay = self.layout
        stream = t0 + lay.B * max(1, lay.n_rx // self.lanes) * self.clk.period
        return max(t_read, stream) + self.compute_scale * self.compute_cycles() * self.clk.period

    def result(self, job, re, im):
        pb = self.golden.depart_stat(re, im, int(job.ell))
        return DepartureResult(kind=Kind.DEPARTURE, tx_id=job.tx_id, status=ReadStatus.OK,
                               pb=int(pb))

    def address_map(self) -> tuple[int, int, int]:
        """``(bank 0's base, the banks' stride, the header memory's base)`` in bus words, as the body
        is built for: the banks evenly spaced (``RingLayout.bus_map``)."""
        wb = self.layout.word_bytes
        bases = [int(b) for b in self.bank_bases]
        stride = bases[1] - bases[0] if len(bases) > 1 else 0
        if any(b - bases[0] != i * stride for i, b in enumerate(bases)) or any(
                v % wb for v in (*bases, stride, self.hdr_base)):
            raise ValueError(f"{self.name}: the body takes evenly spaced, word-aligned banks, got "
                             f"{bases} and the header at {self.hdr_base}")
        return bases[0] // wb, stride // wb, int(self.hdr_base) // wb

    def _check_hls(self) -> None:
        from examples.aoa_detect.golden import GoldenConfig

        import dataclasses

        lay, c = self.layout, self.golden.cfg
        banks = (1, 4) if lay.wpc == 1 else (2, 4)        # a word a cycle (C = 8), or two (C = 12)
        if lay.n_rx != 16 or lay.n_banks not in banks or lay.B > 512:
            raise ValueError(f"{self.name}: the HLS body is built for n_rx = 16, {banks} banks and "
                             f"B <= 512, got n_rx = {lay.n_rx}, {lay.n_banks} banks, B = {lay.B}")
        if not c.fixed or c.mode != "saturate":
            raise ValueError(f"{self.name}: the HLS body is the fixed-point golden, saturating")
        # the steering table is the default golden's: a channel count or the sector gate does not move it
        if dataclasses.replace(c, C=8, n_sect=1, gate_shift=None) != GoldenConfig():
            raise ValueError(f"{self.name}: the steering table (check_build.steer_table) is the default "
                             f"golden's; this unit's golden is configured otherwise")

    def kernel_task(self) -> KernelTask:
        """``aoa_check_unit_task`` (``src/aoa_check_unit_task.h``): templated on the sizes, the bus
        width, the address map (bus words) and the golden's shifts and widths.  On the buffer pool
        (a :class:`PoolLayout`) ``aoa_check_unit_pool_task``: the job's slot a buffer, no header read, so
        no header address."""
        self._check_hls()
        lay, g, c = self.layout, self.golden, self.golden.cfg
        base, stride, hdr = self.address_map()
        if isinstance(lay, PoolLayout):
            return KernelTask(task_fn="aoa_check_unit_pool_task", header="aoa_check_unit_task.h",
                              signature=("s_job", "m_res", "m_rcmd", "s_data"),
                              template_args=(lay.n_rx, lay.B, lay.C, lay.n_banks, lay.bank_bits, base,
                                             stride, int(g.y_shift), int(g.pb_shift), int(c.y_bits),
                                             int(c.pb_bits)),
                              framed=("s_job", "m_res"))
        return KernelTask(task_fn="aoa_check_unit_task", header="aoa_check_unit_task.h",
                          signature=("s_job", "m_res", "m_rcmd", "s_data"),
                          template_args=(lay.n_rx, lay.B, lay.C, lay.n_banks, lay.bank_bits, base,
                                         stride, hdr, int(g.y_shift), int(g.pb_shift), int(c.y_bits),
                                         int(c.pb_bits)),
                          framed=("s_job", "m_res"))


#: The device's link from the reader to the unit, in words: the unit takes a word a cycle and the
#: reader gives at most one, so a word or two is ever queued; two of the reader's 16-beat bursts.
DATA_DEPTH = 32


@dataclass
class CheckDevice(FreeRunMod):
    """The vector unit's device (``arch.md``, *The DUT and its devices*): :class:`CheckUnit` and its
    ``MemRStream``, one HLS top.  Its ports: ``s_job`` and ``m_res`` (the pool's), ``m_mem`` (the
    reader's, on the crossbar).  A type a bank count (:func:`check_device`)."""

    cpp_kernel_name: ClassVar[str | None] = "aoa_check"
    #: Each stream port its endpoint's width in the csynth top: the messages 128 bits.
    endpoint_port_widths: ClassVar[bool] = True
    build_fields: ClassVar[tuple] = ("layout",)

    layout: RingLayout = field(default_factory=RingLayout)
    golden: AoaGolden = field(default_factory=AoaGolden)
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))

    def __post_init__(self) -> None:
        from waveflow.hw.interface import StreamIF

        super().__post_init__()
        lay, dw = self.layout, self.layout.bank_bits
        bank_bases, hdr_base = lay.bus_map()
        self.unit = CheckUnit(name=f"{self.name}_unit", sim=self.sim, layout=lay,
                              bank_bases=tuple(bank_bases), hdr_base=hdr_base, golden=self.golden,
                              clk=self.clk)
        self.rd = MemRStream(name=f"{self.name}_rd", sim=self.sim, mem_dwidth=dw, clk=self.clk)
        self.add_comp(self.unit)
        self.add_comp(self.rd)
        for nm, m, s, depth in (("rcmd", self.unit.m_rcmd, self.rd.s_cmd, 2),
                                ("data", self.rd.m_out, self.unit.s_data, DATA_DEPTH)):
            link = StreamIF(name=f"{self.name}_{nm}_if", sim=self.sim, clk=self.clk, bitwidth=dw,
                            has_tlast=False, depth=depth)
            link.bind("master", m)
            link.bind("slave", s)
            self.add_if(link)
        self.boundary = ["s_job", "m_res", "m_mem"]
        self.s_job, self.m_res, self.m_mem = self.unit.s_job, self.unit.m_res, self.rd.m_mem
        self.cmd_headers = ("departure_job.h", "departure_result.h", "m_r_cmd.h", "slot_header.h")
        self.extra_includes = ("streamutils_hls.h",)

    @property
    def log(self):
        return self.unit.log


_CHECK_DEVICES: dict = {}


def check_device(n_banks: int = 1, R: int = 8, C: int = 8, store: str = "ring") -> type[CheckDevice]:
    """The device type of *n_banks* banks and *R* slots (its top ``aoa_check_<n>b``, ``_r<R>`` for other
    than 8; at ``C = 12``, two words a cycle, ``aoa_check_c12_<n>b``): its layout the design's ring
    (``RingLayout(n_banks=..., R=...)``), its address map that layout's ``bus_map()`` -- the front end's
    views at base 0 (``layout_of`` of the capture kernel gives the same bases).  On the buffer pool
    (*store* ``"pool"``, ``PoolLayout``, C = 12): the top ends ``_pool``, the unit reads by buffer and no
    header."""
    nb, R, C = int(n_banks), int(R), int(C)
    pool = store == "pool"
    if pool and C != 12:
        raise ValueError("the pool's units are built at C = 12")
    if (nb, R, C, store) not in _CHECK_DEVICES:
        if pool:
            lay = PoolLayout(C=C, n_banks=nb, R=R, wpc=2)
        else:
            lay = RingLayout(n_banks=nb, R=R) if C == 8 else RingLayout(C=C, n_banks=nb, R=R, wpc=2)
        top = (("aoa_check_" if C == 8 else f"aoa_check_c{C}_") + f"{nb}b" + ("" if R == 8 else f"_r{R}")
               + ("_pool" if pool else ""))

        @dataclass
        class _Dev(CheckDevice):
            cpp_kernel_name: ClassVar[str | None] = top
            layout: RingLayout = field(default_factory=lambda: lay)

            def __post_init__(self) -> None:
                if self.layout != lay:
                    raise ValueError(f"{self.name}: {top} is built for {lay}, got {self.layout}")
                super().__post_init__()

        _Dev.__name__ = _Dev.__qualname__ = (f"CheckDevice{'' if C == 8 else f'C{C}'}{nb}b"
                                             + ("" if R == 8 else f"R{R}") + ("Pool" if pool else ""))
        _CHECK_DEVICES[nb, R, C, store] = _Dev
    return _CHECK_DEVICES[nb, R, C, store]


def check_top_spec(n_banks: int = 1, R: int = 8, C: int = 8, store: str = "ring"):
    """The device's csynth top (``composite_top_spec``) on a fresh instance: the unit's task and the
    reader's, the two links between them, the ``m_axi`` the reader's."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.simulation.simulation import Simulation

    cls = check_device(n_banks, R, C, store)
    dev = cls(name=cls.cpp_kernel_name, sim=Simulation())
    return composite_top_spec(dev, width=dev.layout.bank_bits)


# --- a bench: units alone on the ring, over the crossbar ------------------------------------------


@dataclass
class UnitBench:
    """Units, each with its ``MemRStream``, on a crossbar in front of the ring's windows (timed from
    the platform's records), the ring filled directly, a driver per unit's jobs and a sink per result.

    ``units``: a list of ``("search", kw)`` / ``("check", kw)``.  ``calib``: the platform directory the
    windows load their leaf's timing from (``None``: untimed memory).  The crossbar runs at its
    measured settings at 250 MHz (``waveflow.calib.fixtures.bram_window_contention.XBAR_SETTINGS``).
    """

    units: list = field(default_factory=lambda: [("search", {})])
    layout: RingLayout = field(default_factory=RingLayout)
    golden: AoaGolden = field(default_factory=AoaGolden)
    calib: object = "platform"

    def __post_init__(self) -> None:
        from examples.aoa_detect.ring import ring_memories
        from waveflow.calib.fixtures.bram_window_contention import XBAR_SETTINGS
        from waveflow.hw.interface import StreamIF
        from waveflow.hw.mem_stream import MemRStream
        from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
        from waveflow.simulation.simulation import Simulation

        if self.calib == "platform":
            self.calib = PLATFORM
        self.sim = sim = Simulation()
        self.clk = clk = Clock(freq=250e6)
        lay, dw = self.layout, self.layout.bank_bits
        self.banks, self.hdr = ring_memories(sim, lay, clk, calib_dir=self.calib)
        mems = [*self.banks, self.hdr]
        bank_bases, hdr_base = lay.bus_map()

        def link(name, m, s, bw, depth=64, tlast=True):
            i = StreamIF(name=name, sim=sim, bitwidth=bw, clk=clk, depth=depth, has_tlast=tlast)
            i.bind("master", m)
            i.bind("slave", s)

        self.xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=len(self.units),
                                    nports_slave=len(mems), bitwidth=dw,
                                    latency_init=XBAR_SETTINGS["xbar_latency"],
                                    latency_travel=XBAR_SETTINGS["xbar_travel"],
                                    latency_read_return=XBAR_SETTINGS["xbar_return"])
        self.k, self.jobs, self.results = [], [], []
        for u, (kind, kw) in enumerate(self.units):
            cls = {"search": SearchUnit, "check": CheckUnit}[kind]
            k = cls(name=f"u{u}", sim=sim, layout=lay, bank_bases=tuple(bank_bases),
                    hdr_base=hdr_base, golden=self.golden, clk=clk, **kw)
            rd = MemRStream(name=f"rd{u}", sim=sim, mem_dwidth=dw, clk=clk)
            src = FramedStreamIFMaster(name=f"job{u}", sim=sim, bitwidth=MSG_BW)
            snk = FramedStreamIFSlave(name=f"res{u}", sim=sim, bitwidth=MSG_BW)
            link(f"l_job{u}", src, k.s_job, MSG_BW)
            link(f"l_res{u}", k.m_res, snk, MSG_BW)
            link(f"l_rcmd{u}", k.m_rcmd, rd.s_cmd, dw, tlast=False)
            link(f"l_data{u}", rd.m_out, k.s_data, dw, depth=lay.chan_words, tlast=False)
            self.xbar.bind(f"master_{u}", rd.m_mem)
            self.k.append(k)
            self.jobs.append(src)
            self.results.append(snk)
        for i, m in enumerate(mems):
            self.xbar.bind(f"slave_{i}", m.s_mem)
        assign_address_ranges([m.s_mem for m in mems],
                              [*((b, lay.bank_bytes) for b in bank_bases), (hdr_base, lay.header_bytes)])

    def fill(self, block: int, re, im) -> None:
        from examples.aoa_detect.ring import fill_slot

        fill_slot(self.layout, self.banks, self.hdr, block, re, im)

    def run(self, jobs, until_cycles: int = 200_000, events=()):
        """*jobs*: per unit, a list of ``(start_cycle, job)``.  *events*: ``(cycle, fn)`` called then
        (an overwrite in the middle of a read).  Returns the results, per unit, as
        ``(result, cycle received)``."""
        sim, clk = self.sim, self.clk
        got = [[] for _ in self.units]

        def driver(u):
            for t, job in sorted(jobs[u], key=lambda x: x[0]):
                wait = t * clk.period - sim.env.now
                if wait > 0:
                    yield sim.env.timeout(wait)
                yield from self.jobs[u].write(job)

        def sink(u):
            Res = self.k[u].Res
            while True:
                r = yield from self.results[u].get_schema(Res)
                got[u].append((r, sim.env.now * clk.freq))

        def at(t, fn):
            yield sim.env.timeout(t * clk.period)
            fn()

        for u in range(len(self.units)):
            sim.env.process(driver(u))
            sim.env.process(sink(u))
        for t, fn in events:
            sim.env.process(at(t, fn))
        sim.run_sim(until=until_cycles * clk.period)
        return got


__all__ = ["CHECK_TAIL_CYCLES", "CHECK_TAIL_CYCLES_C12", "POOL_CHECK_SAVED_CYCLES", "POOL_SEARCH_SAVED_CYCLES", "FED_C12_EXTRA_CYCLES", "DATA_DEPTH", "TAIL_CYCLES", "CheckDevice", "CheckUnit", "SearchUnit", "UnitBench",
           "check_device", "check_top_spec", "systolic_cycles"]
