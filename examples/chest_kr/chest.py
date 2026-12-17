"""chest.py -- the channel estimator as timed pysim (step C4, brief.md): two stages and the composite.

What the golden (``golden.py``) computes, as hardware: free-running kernels on streams, timed before any
RTL exists.  The equalizer is the next block and is not modelled here: ``rx`` passes the data symbols to
the boundary, so a run shows when they arrive against when the estimate is out::

    s_in  --> rx --tag--> fir --> m_out      Resp | H_hat (one burst a slot)
    s_sign -->   --p---->     --> m_status   Status (one a slot)
                 --> m_d          the data symbols, to the equalizer
              s_table --> fir     the host's Wiener table for the slot's user

* **rx** (one firing a slot): ``SlotCmd(tx_id, user)`` then the slot's 14 symbols, each one burst of
  3,276 words (a subcarrier, the 4 antennas), as the FFTs deliver them, a symbol every 35.7 us.  On the
  DMRS symbol it computes LS on the pilots (:func:`golden.ls_fixed`) and sends them to ``fir``; the
  other 13 go out on ``m_d``.  The pilot signs (``+-1 +-j``) come on ``s_sign``, a burst a slot -- in a
  receiver, a Gold-sequence generator; here, the host.
* **fir** (one firing a slot): the slot's tag, its table (``TableHdr(user)`` and the 130 distinct rows of
  65 complex taps, :func:`golden.compress`), the pilots; then ``H_hat`` (:func:`golden.fir_fixed`), a
  word a subcarrier, the 4 antennas.  ``P`` complex multiply-accumulates a cycle (``macs_per_cycle``):
  a word every ``ceil(4 x 65 / P)`` cycles.  A table for another user is fatal (``BAD_TABLE``).

**The timing is a plan, not a measurement.**  No RTL exists yet; each stage's phases are seeded from its
body's structure (a word a cycle on the links, ``ceil(4 T / P)`` cycles a word in the FIR, a pipeline
depth assumed) and labelled so (:data:`SEEDS`).  When the bodies are written, each stage is calibrated
alone in its own harness and the seeds are replaced by records (``waveflow-performance``).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
from functools import cache
from math import ceil
from typing import ClassVar

import numpy as np

from examples.chest_kr import golden as g
from examples.chest_kr import workload as wl
from waveflow.dsp.ssr_fft.types import EdgeType
from waveflow.hw.arrayutils import read_array, write_array
from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList, EnumField, IntField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import (
    FramedStreamIFMaster,
    FramedStreamIFSlave,
    StreamIF,
    StreamIFMaster,
    StreamIFSlave,
)
from waveflow.hw.timed_phase import TimedPhase
from waveflow.utils import complexutils as cx
from waveflow.utils.burst_io import StreamBurst

INCLUDE_DIR = "include"
CLOCK_HZ = 250e6

# ---------------------------------------------------------------------------
# 0. The numbers
# ---------------------------------------------------------------------------

N_RX = 4
N_SC, N_P, T = wl.N_SC, wl.PILOTS.size, g.T_WIENER
#: The words: a subcarrier's 4 antennas in (the FFTs' output) and out (the estimate), a pilot's LS, the
#: pilot signs 14 a word, the table's taps 5 a word (a row of 65 is 13 words).
E_RE = EdgeType("re", g.Y_FMT, N_RX)          # 128 bits
E_HP = EdgeType("hp", g.HP_FMT, N_RX)         # 152 bits
E_SIGN = EdgeType("sign", g.XQ_FMT, 14)       # 56 bits
E_TAP = EdgeType("tap", g.W_FMT, 5)           # 180 bits
E_H = EdgeType("h", g.H_FMT, N_RX)            # 128 bits
N_SIGN_W = N_P // E_SIGN.R                    # 117 words a slot
N_ROWS = g.table_rows()                       # 130
N_TAB_W = N_ROWS * T // E_TAP.R               # 1,690 words a table
W_TAG, W_ST = 64, 32


def symbol_cycles(sym: int) -> int:
    """One OFDM symbol, its cyclic prefix included, in cycles of the 250 MHz clock: 8,919 (9,049 for the
    first symbol of a slot, its prefix long)."""
    return round((wl.N_FFT + wl.cp_of(sym)) * CLOCK_HZ / wl.FS_HZ)


SLOT_CYCLES = sum(symbol_cycles(s) for s in range(wl.N_SYM))     #: 124,996: 0.5 ms

# ---------------------------------------------------------------------------
# 1. Schemas
# ---------------------------------------------------------------------------

U16 = IntField.specialize(bitwidth=16, signed=False, include_dir=INCLUDE_DIR)
U8 = IntField.specialize(bitwidth=8, signed=False, include_dir=INCLUDE_DIR)


class StatusCode(IntEnum):
    OK = 0
    BAD_TABLE = 1         # the slot's table is another user's: fatal


StatusCodeField = EnumField.specialize(enum_type=StatusCode)


class SlotCmd(DataList):
    """A slot on ``s_in``; its 14 symbols follow, a burst of 3,276 words each."""
    elements = {
        "tx_id": {"schema": U16, "description": "the sender's id, echoed in Resp and Status"},
        "user":  {"schema": U8, "description": "whose slot: names the table it is estimated with"},
    }


class TableHdr(DataList):
    """Heads a table on ``s_table``: 1,690 words follow, the 130 rows of 65 taps."""
    elements = {"user": {"schema": U8, "description": "whose profile the table was computed from"}}


class Tag(DataList):
    """``rx`` -> ``fir``: one a slot, before its pilots."""
    elements = {"tx_id": {"schema": U16, "description": "the slot's command"},
                "user":  {"schema": U8, "description": "the slot's user"}}


class Resp(DataList):
    """Heads the answer on ``m_out``: 3,276 words of ``H_hat`` follow (none after ``BAD_TABLE``)."""
    elements = {"tx_id": {"schema": U16, "description": "echo of the command's tx_id"},
                "user":  {"schema": U8, "description": "echo of the command's user"}}


class Status(DataList):
    """One a slot on ``m_status``, after its estimate."""
    elements = {"tx_id":  {"schema": U16, "description": "the slot it reports on"},
                "status": {"schema": StatusCodeField, "description": "OK or BAD_TABLE (fatal)"}}

# ---------------------------------------------------------------------------
# 2. Packing (the schemas' and the array utilities', never by hand)
# ---------------------------------------------------------------------------


def _chunks(bw: int) -> int:
    return -(-bw // 64)


def pack(v: np.ndarray, e: EdgeType) -> np.ndarray:
    """Stored complex samples ``[n, e.R]`` (a structured complex array) -> ``n`` words of edge *e*."""
    words = write_array(np.asarray(v).reshape(-1), elem_type=e.elem, word_bw=e.bitwidth)
    return np.asarray(words, dtype=np.uint64).reshape(-1, _chunks(e.bitwidth))


def unpack(words: np.ndarray, e: EdgeType) -> np.ndarray:
    """``n`` words of edge *e* -> stored complex samples ``[n, e.R]`` in *e*'s format."""
    words = np.asarray(words, dtype=np.uint64).reshape(-1, _chunks(e.bitwidth))
    n = words.shape[0]
    if words.shape[1] == 1:                       # a word of 64 bits or fewer is one integer
        words = words.reshape(-1)
    v = read_array(words, elem_type=e.elem, word_bw=e.bitwidth, shape=n * e.R).val
    re = np.asarray(v["re"], dtype=np.int64).reshape(-1, e.R)
    im = np.asarray(v["im"], dtype=np.int64).reshape(-1, e.R)
    return cx.make_complex(re, im, e.fmt)


def hdr(m, bw: int) -> np.ndarray:
    """A message as one *bw*-bit word."""
    return np.asarray(m.serialize(word_bw=bw), dtype=np.uint64).reshape(-1, _chunks(bw))

# ---------------------------------------------------------------------------
# 3. The scenarios and what each output must carry
# ---------------------------------------------------------------------------


@dataclass
class Slot:
    """One slot as the design sees it: the FFTs' output (stored, ``[symbol, subcarrier, rx]``), the pilot
    signs, and the table the host loads with it (for ``table_user``, normally the slot's own)."""
    tx_id: int
    user: int
    yq: np.ndarray
    xq: np.ndarray
    table: np.ndarray
    table_user: int


#: The scenarios: an environment, an SNR, slots; ``bad_table`` loads its last slot with another user's table.
SCENARIOS = {"test": ("street_canyon", 20, 2), "stream": ("munich", 10, 4), "bad_table": ("street_canyon", 20, 3)}


@cache
def scenario(kind: str = "test") -> tuple[Slot, ...]:
    env, snr, n = SCENARIOS[kind]
    s = wl.make_scenario(env=env, snr_db=snr, n_slots=n)
    tables = [g.quantize_taps(g.compress(w)) for _, w in g.host_taps(s, g.history(env, snr, n))]
    yq = g.quantize_y(np.transpose(s.y, (0, 2, 3, 1)))                 # [slot, sym, k, rx]
    xq = g.pilot_signs(s.pilots_tx())
    slots = []
    for i in range(n):
        tu = s.users[i]
        if kind == "bad_table" and i == n - 1:
            tu = s.users[0]                                             # another user's table
            assert tu != s.users[i]
        slots.append(Slot(i + 1, s.users[i], yq[i], xq[i], tables[i], tu))
    return tuple(slots)


def ls_words(sl: Slot) -> np.ndarray:
    """``rx``'s pilots for the slot: LS, a pilot a word."""
    return pack(g.ls_fixed(sl.yq[wl.DMRS_SYM, wl.PILOTS], sl.xq[:, None]), E_HP)


def h_words(sl: Slot) -> np.ndarray:
    """``fir``'s estimate for the slot: a subcarrier a word."""
    hp = np.ascontiguousarray(unpack(ls_words(sl), E_HP).T)            # [rx, pilot]
    return pack(np.ascontiguousarray(g.fir_fixed(hp, g.window(), g.expand(sl.table)).T), E_H)


def data_symbols() -> list[int]:
    return [s for s in range(wl.N_SYM) if s != wl.DMRS_SYM]


def answered(kind: str) -> list[Slot]:
    """The slots ``fir`` answers: up to and including the first error, which is fatal."""
    out = []
    for sl in scenario(kind):
        out.append(sl)
        if sl.table_user != sl.user:
            break
    return out


def _gapped(bursts: list[StreamBurst], gaps: list[int]) -> list[StreamBurst]:
    return [replace(b, gap_before=max(int(gap), 0)) for b, gap in zip(bursts, gaps)]


def stim_in(kind: str) -> list[StreamBurst]:
    """``s_in``: per slot the command, then each symbol's burst as the FFT delivers it: the symbol's last
    3,276 cycles, so a slot takes :data:`SLOT_CYCLES`."""
    out, gaps = [], []
    for sl in scenario(kind):
        out.append(StreamBurst(hdr(SlotCmd(tx_id=sl.tx_id, user=sl.user), E_RE.bitwidth), True))
        gaps.append(0)
        for sym in range(wl.N_SYM):
            out.append(StreamBurst(pack(sl.yq[sym], E_RE), True))
            gaps.append(symbol_cycles(sym) - N_SC - (1 if sym == 0 else 0))
    return _gapped(out, gaps)


def stim_sign(kind: str) -> list[StreamBurst]:
    """``s_sign``: a burst a slot, at the slot's start."""
    sl = scenario(kind)
    return _gapped([StreamBurst(pack(s.xq.reshape(-1, E_SIGN.R), E_SIGN), False) for s in sl],
                   [0] + [SLOT_CYCLES - N_SIGN_W] * (len(sl) - 1))


def stim_table(kind: str) -> list[StreamBurst]:
    """``s_table``: the host loads each slot's table at the slot's start (the users alternate, so a table
    every slot)."""
    out, gaps = [], []
    for i, s in enumerate(scenario(kind)):
        out += [StreamBurst(hdr(TableHdr(user=s.table_user), E_TAP.bitwidth), True),
                StreamBurst(pack(s.table.reshape(-1, E_TAP.R), E_TAP), True)]
        gaps += [0 if i == 0 else SLOT_CYCLES - N_TAB_W - 1, 0]
    return _gapped(out, gaps)


def expected(kind: str) -> dict[str, list[np.ndarray]]:
    out, st = [], []
    for sl in answered(kind):
        out.append(hdr(Resp(tx_id=sl.tx_id, user=sl.user), E_H.bitwidth))
        ok = sl.table_user == sl.user
        if ok:
            out.append(h_words(sl))
        st.append(hdr(Status(tx_id=sl.tx_id, status=StatusCode.OK if ok else StatusCode.BAD_TABLE), W_ST))
    return {"m_out": out, "m_status": st}

# ---------------------------------------------------------------------------
# 4. The stages
# ---------------------------------------------------------------------------

#: The phases' seeds, before any RTL: from the bodies' structure, each one labelled.  Calibration in each
#: stage's own harness replaces them (``waveflow-performance``); until then the timing is a plan.
SEEDS = {
    "rx.enter": 2,             # assumed: the command read, the symbol loop entered
    "fir.depth": 16,           # assumed: the MAC tree's and the table read's pipeline depth
}


def _ep(cls, owner, name: str, bw: int):
    ep = cls(name=f"{owner.name}_{name}", sim=owner.sim, bitwidth=bw)
    setattr(owner, name, ep)
    owner.add_endpoint(ep)
    return ep


def _until(mod, t: float):
    if t > mod.env.now:
        yield mod.env.timeout(t - mod.env.now)


def _rest(ep, bw: int, n: int, have=None):
    """Read until *n* words of a burst are in (a write may arrive in pieces)."""
    parts = [] if have is None else [have]
    got_n = 0 if have is None else have.shape[0]
    while got_n < n:
        got = np.asarray((yield from ep.get(nwords_max=n - got_n)), dtype=np.uint64).reshape(-1, _chunks(bw))
        if got.shape[0] == 0:
            raise RuntimeError(f"{ep.name}: the link stopped mid-burst")
        parts.append(got)
        got_n += got.shape[0]
    return np.concatenate(parts)


@dataclass
class DmrsLs(FreeRunMod):
    """The front: one firing a slot.  The command, the slot's pilot signs, the tag to ``fir``; then each
    symbol as it comes, cut through at the link's rate -- the DMRS symbol's pilots, LS'd, to ``fir`` (a
    pilot every other word), the others to ``m_d``."""

    cpp_kernel_name: ClassVar[str | None] = "dmrs_ls"
    endpoint_port_widths: ClassVar[bool] = True
    calib_holdout: ClassVar[dict] = {}
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_in", E_RE.bitwidth)
        _ep(StreamIFSlave, self, "s_sign", E_SIGN.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_tag", W_TAG)
        _ep(StreamIFMaster, self, "m_p", E_HP.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_d", E_RE.bitwidth)
        #: The command to the first data word out: the loop entered.  After it a word a cycle -- the
        #: link's own rate, nothing to fit.
        self.enter_phase = TimedPhase("enter", spans={"cmd": (self.s_in.first, self.m_d.first)},
                                      seed={"cmd": {"intercept": float(SEEDS["rx.enter"])}})
        self.add_timing_phase(self.enter_phase)

    def run_iter(self):
        cmd = yield from self.s_in.get_schema(SlotCmd)
        signs = yield from _rest(self.s_sign, E_SIGN.bitwidth, N_SIGN_W)
        xq = unpack(signs, E_SIGN).reshape(-1)
        yield from self.m_tag.write(Tag(tx_id=cmd.tx_id, user=cmd.user))
        yield self.enter_phase.timeout()
        per = self.clk.period
        for sym in range(wl.N_SYM):
            xin = yield from self.s_in.begin_read(pending_ok=True)
            words = np.asarray(xin.data, dtype=np.uint64).reshape(-1, _chunks(E_RE.bitwidth))
            t0 = max(self.env.now, xin.first)
            yield from _until(self, t0)
            if sym == wl.DMRS_SYM:
                yq = unpack(words, E_RE)                                   # [k, rx]
                w = yield from self.m_p.begin(pack(g.ls_fixed(yq[wl.PILOTS], xq[:, None]), E_HP))
                out = self.m_p
            else:
                w = yield from self.m_d.begin(words)
                out = self.m_d
            yield from _until(self, t0 + (words.shape[0] - 1) * per)
            yield from out.end(w)
            yield from self.s_in.end_read(xin, charge_beats=True)

    def workload(self, kind: str = "test") -> dict:
        return {"s_in": stim_in(kind), "s_sign": stim_sign(kind)}

    def golden(self, kind: str = "test") -> dict:
        sl = scenario(kind)
        return {"m_tag": [hdr(Tag(tx_id=s.tx_id, user=s.user), W_TAG) for s in sl],
                "m_p": [ls_words(s) for s in sl],
                "m_d": [pack(s.yq[sym], E_RE) for s in sl for sym in data_symbols()]}


@dataclass
class WienerFir(FreeRunMod):
    """The back: one firing a slot.  The tag, the table, the pilots; then ``Resp``, ``H_hat`` a word every
    ``ceil(4 T / P)`` cycles, and the ``Status``.  A table for another user: ``Resp``, ``BAD_TABLE``, stop."""

    cpp_kernel_name: ClassVar[str | None] = "wiener_fir"
    endpoint_port_widths: ClassVar[bool] = True
    calib_holdout: ClassVar[dict] = {}
    build_fields: ClassVar[tuple[str, ...]] = ("macs_per_cycle",)
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    #: P: complex multiply-accumulates a cycle, the design's knob (``brief.md``: about 7 meet a slot).
    macs_per_cycle: int = 8

    @property
    def ii(self) -> int:
        """Cycles a subcarrier: its 4 antennas' 65 taps on P multipliers."""
        return ceil(N_RX * T / self.macs_per_cycle)

    def __post_init__(self) -> None:
        super().__post_init__()
        _ep(FramedStreamIFSlave, self, "s_tag", W_TAG)
        _ep(FramedStreamIFSlave, self, "s_table", E_TAP.bitwidth)
        _ep(StreamIFSlave, self, "s_p", E_HP.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_out", E_H.bitwidth)
        _ep(FramedStreamIFMaster, self, "m_status", W_ST)
        self.halted = False
        lat = float(self.ii + SEEDS["fir.depth"])
        #: Pattern 3 (produce): H's first word a subcarrier's MACs and the pipeline's depth after both the
        #: pilots and the table are in (two leads), then a word every ``ii`` cycles.  Seeded, not measured.
        self.fir_phase = TimedPhase(
            "fir", spans={"pilots": (self.s_p.last, self.m_out.first),
                          "table": (self.s_table.last, self.m_out.first),
                          "fill": (self.m_out.first, self.m_out.last)},
            seed={"pilots": {"intercept": lat}, "table": {"intercept": lat},
                  "fill": {"intercept": float((N_SC - 1) * self.ii)}})
        self.add_timing_phase(self.fir_phase)

    def run_iter(self):
        if self.halted:
            yield self.event()
        tag = yield from self.s_tag.get_schema(Tag)
        th = yield from self.s_table.get_schema(TableHdr)
        tab = yield from _rest(self.s_table, E_TAP.bitwidth, N_TAB_W)
        hp = yield from _rest(self.s_p, E_HP.bitwidth, N_P)
        yield from self.m_out.write(Resp(tx_id=tag.tx_id, user=tag.user))
        if int(th.user) != int(tag.user):
            yield from self.m_status.write(Status(tx_id=tag.tx_id, status=StatusCode.BAD_TABLE))
            self.halted = True
            yield self.event()               # fatal: only a reset brings it back
        table = unpack(tab, E_TAP).reshape(N_ROWS, T)
        h = g.fir_fixed(np.ascontiguousarray(unpack(hp, E_HP).T), g.window(), g.expand(table))
        yield from self.fir_phase.produce(self.m_out, pack(np.ascontiguousarray(h.T), E_H))
        yield from self.m_status.write(Status(tx_id=tag.tx_id, status=StatusCode.OK))

    def workload(self, kind: str = "test") -> dict:
        sl = scenario(kind)
        return {"s_tag": [StreamBurst(hdr(Tag(tx_id=s.tx_id, user=s.user), W_TAG), True) for s in sl],
                "s_table": stim_table(kind),
                "s_p": [StreamBurst(ls_words(s), False) for s in sl]}

    def golden(self, kind: str = "test") -> dict:
        return expected(kind)

# ---------------------------------------------------------------------------
# 5. The composite
# ---------------------------------------------------------------------------

#: Link depths, in words.  ``p``: a slot's pilots arrive over one symbol and the FIR takes them at once, so a
#: few words of slack; when the FIR falls behind (P too small) rx waits here and the FFTs behind it with it.
DEPTH = {"tag": 4, "p": 4}


@dataclass
class ChestEst(FreeRunMod):
    """The estimator: ``rx`` then ``fir``; boundary ``s_in``, ``s_sign``, ``m_d``, ``s_table``, ``m_out``,
    ``m_status``."""

    cpp_kernel_name: ClassVar[str | None] = "chest_est"
    endpoint_port_widths: ClassVar[bool] = True
    build_fields: ClassVar[tuple[str, ...]] = ("macs_per_cycle",)
    clk: Clock = field(default_factory=lambda: Clock(freq=CLOCK_HZ))
    macs_per_cycle: int = 8

    def __post_init__(self) -> None:
        super().__post_init__()
        n = self.name
        self.rx = DmrsLs(name=f"{n}_rx", sim=self.sim, clk=self.clk)
        self.fir = WienerFir(name=f"{n}_fir", sim=self.sim, clk=self.clk, macs_per_cycle=self.macs_per_cycle)
        for c in (self.rx, self.fir):
            self.add_comp(c)

        def link(name, master, slave, bw, framed=False):
            iface = StreamIF(name=f"{n}_{name}_if", sim=self.sim, clk=self.clk, bitwidth=bw, framed=framed,
                             depth=DEPTH[name])
            iface.bind("master", master)
            iface.bind("slave", slave)
            self.add_if(iface)

        link("tag", self.rx.m_tag, self.fir.s_tag, W_TAG, framed=True)
        link("p", self.rx.m_p, self.fir.s_p, E_HP.bitwidth)
        self.s_in, self.s_sign, self.m_d = self.rx.s_in, self.rx.s_sign, self.rx.m_d
        self.s_table, self.m_out, self.m_status = self.fir.s_table, self.fir.m_out, self.fir.m_status
        self.boundary = ["s_in", "s_sign", "m_d", "s_table", "m_out", "m_status"]   # the children's order

    def workload(self, kind: str = "test") -> dict:
        return {"s_in": stim_in(kind), "s_sign": stim_sign(kind), "s_table": stim_table(kind)}

    def golden(self, kind: str = "test") -> dict:
        sl = scenario(kind)
        return {"m_d": [pack(s.yq[sym], E_RE) for s in sl for sym in data_symbols()], **expected(kind)}
