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

**The timing.**  Each stage's phases were first seeded from its body's structure (a word a cycle on the
links, ``ceil(4 T / P)`` cycles a word in the FIR, pipeline depths assumed: :data:`SEEDS`).  Since the HLS
bodies exist (``src/``, step C6), each stage is calibrated alone at RTL in its calibration shell
(``chest_build.py``, ``<stage>_calib_phases``) and its phases load the record filed in :data:`CALIB`
under the stage's identity; a seed is only the fallback for a configuration with no record (a P other
than 8).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
from functools import cache
from math import ceil
from pathlib import Path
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
from waveflow.hw.mem_stream import KernelTask
from waveflow.hw.timed_phase import TimedPhase
from waveflow.utils import complexutils as cx
from waveflow.utils.burst_io import StreamBurst

HERE = Path(__file__).resolve().parent
INCLUDE_DIR = "include"
CLOCK_HZ = 250e6
#: The stages' calibration store: each stage's timed phases, fitted alone at RTL in its calibration shell,
#: one record under the stage's identity (``chest_build.py``, ``<stage>_calib_phases``).
CALIB = HERE / "calib"

# ---------------------------------------------------------------------------
# 0. The numbers
# ---------------------------------------------------------------------------

N_RX = 4
N_SC, N_P, T = wl.N_SC, wl.PILOTS.size, g.T_WIENER
#: The words: a subcarrier's 4 antennas in (the FFTs' output) and out (the estimate), a pilot's LS, the
#: pilot signs 14 a word, the table's taps 5 a word (a row of 65 is 13 words).
E_RE = EdgeType("re", g.Y_FMT, N_RX)          # 128 bits
E_HP = EdgeType("hp", g.HP_FMT, N_RX)         # 160 bits: <20,7>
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


#: In dependency order, each with the word widths it travels at (the C++ the bodies read and write them by).
SCHEMAS = [(StatusCodeField, [W_ST]), (SlotCmd, [E_RE.bitwidth]), (TableHdr, [E_TAP.bitwidth]),
           (Tag, [W_TAG]), (Resp, [E_H.bitwidth]), (Status, [W_ST])]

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
#: ``calib`` is what each stage's timed phases are fitted on, alone at RTL: three slots, the last with
#: another user's table (``BAD_TABLE``'s spans; fatal, so last), its inputs timed by :func:`calib_times`.
SCENARIOS = {"test": ("street_canyon", 20, 2), "stream": ("munich", 10, 4), "bad_table": ("street_canyon", 20, 3),
             "calib": ("street_canyon", 20, 3)}
#: Slots whose last carries another user's table.
BAD_LAST = ("bad_table", "calib")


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
        if kind in BAD_LAST and i == n - 1:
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


#: The calibration's input timing, in cycles: each stage alone needs only its own inputs, never late inside
#: a span, and each of a phase's leads must hold its event back in some slot (the fit takes a lead's lower
#: envelope: a lead that never binds is fitted to the gap it happened to see).  rx: a slot's command and
#: signs, its first symbol ``CAL_RX_ENTER`` later (the signs read, the tag out), then the symbols
#: ``CAL_RX_GAP`` apart -- not a symbol time: the body's loop waits on its input either way, and a short gap
#: keeps the run short; in slot 1 the signs come ``CAL_RX_SIGNS_LATE`` after the command.  fir: a slot's tag
#: and table, its pilots ``CAL_FIR_PILOTS`` later (the table read); in slot 1 the other way round, the
#: pilots first and the table ``CAL_FIR_PILOTS`` later (the table's lead binds); the next slot
#: ``CAL_FIR_SLOT`` later (the estimate out).
CAL_RX_ENTER, CAL_RX_GAP, CAL_RX_SLOT, CAL_RX_SIGNS_LATE = 400, 64, 48_000, 200
CAL_FIR_PILOTS, CAL_FIR_SLOT = 2_500, 115_000


def _at(bursts: list[StreamBurst], times: list[int]) -> list[StreamBurst]:
    """Each burst starting at its absolute cycle in *times*: the gaps the driver waits between them."""
    out, end = [], 0
    for b, t in zip(bursts, times):
        out.append(replace(b, gap_before=max(int(t) - end, 0)))
        end = max(int(t), end) + np.asarray(b.words).reshape(len(b.words), -1).shape[0]
    return out


def calib_rx(kind: str = "calib") -> dict[str, list[StreamBurst]]:
    """``rx``'s calibration inputs: per slot the command and the signs at the slot's start (slot 1's signs
    :data:`CAL_RX_SIGNS_LATE` later), then the 14 symbols (:data:`CAL_RX_ENTER`, :data:`CAL_RX_GAP`)."""
    s_in, t_in, sg, t_sg = [], [], [], []
    for i, sl in enumerate(scenario(kind)):
        t0 = i * CAL_RX_SLOT
        s_in.append(StreamBurst(hdr(SlotCmd(tx_id=sl.tx_id, user=sl.user), E_RE.bitwidth), True))
        t_in.append(t0)
        for sym in range(wl.N_SYM):
            s_in.append(StreamBurst(pack(sl.yq[sym], E_RE), True))
            t_in.append(t0 + CAL_RX_ENTER + sym * (N_SC + CAL_RX_GAP))
        sg.append(StreamBurst(pack(sl.xq.reshape(-1, E_SIGN.R), E_SIGN), False))
        t_sg.append(t0 + (CAL_RX_SIGNS_LATE if i == 1 else 0))
    return {"s_in": _at(s_in, t_in), "s_sign": _at(sg, t_sg)}


def calib_fir(kind: str = "calib") -> dict[str, list[StreamBurst]]:
    """``fir``'s calibration inputs: per slot the tag and the table at the slot's start, the pilots
    :data:`CAL_FIR_PILOTS` later -- slot 1 the other way round, its pilots first; slots :data:`CAL_FIR_SLOT`
    apart."""
    tag, t_tag, tab, t_tab, p, t_p = [], [], [], [], [], []
    for i, s in enumerate(scenario(kind)):
        t0 = i * CAL_FIR_SLOT
        tag.append(StreamBurst(hdr(Tag(tx_id=s.tx_id, user=s.user), W_TAG), True))
        t_tag.append(t0)
        tab += [StreamBurst(hdr(TableHdr(user=s.table_user), E_TAP.bitwidth), True),
                StreamBurst(pack(s.table.reshape(-1, E_TAP.R), E_TAP), True)]
        t_late = 1 if i != 1 else CAL_FIR_PILOTS               # slot 1: the table after the pilots
        t_tab += [t0 + t_late - 1, t0 + t_late]
        p.append(StreamBurst(ls_words(s), False))
        t_p.append(t0 + (CAL_FIR_PILOTS if i != 1 else 1))
    return {"s_tag": _at(tag, t_tag), "s_table": _at(tab, t_tab), "s_p": _at(p, t_p)}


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

#: The phases' seeds: from the bodies' structure, each one labelled -- what a phase predicts when no record
#: exists for its stage (``waveflow-performance``).  The records in :data:`CALIB` replace them.
SEEDS = {
    "rx.tag": 2,               # assumed: the signs read, the tag out
    "rx.lat": 2,               # assumed: a symbol's word in to its word out, the loop's depth
    "fir.resp": 2,             # assumed: the last pilot in to the Resp out
    "fir.depth": 16,           # assumed: the MAC tree's and the table read's pipeline depth
    "fir.status": 2,           # assumed: the estimate's last word to the Status
}


def _phase(mod, name: str, seed: float, **spans) -> TimedPhase:
    """A timed phase of *mod* (``docs/guide/timing_model/timed_phases.md``): *spans* ``{span: (start,
    end)}``, each an endpoint's ``.first`` or ``.last``; several ending at one event are leads, each a lower
    bound.  Registered and returned; its numbers load from :data:`CALIB` when a record exists, else
    *seed*."""
    ph = TimedPhase(name, spans=spans, seed={s: {"intercept": float(seed)} for s in spans}, calib_dir=CALIB)
    mod.add_timing_phase(ph)
    return ph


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
    pilot every other word), the others to ``m_d``.  Its body is ``src/dmrs_ls_task.h``."""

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
        #: The body's steps beyond its link's rate.  The tag waits for the command and the signs (two
        #: leads); a symbol's first word out -- on ``m_d``, or on ``m_p`` for the DMRS symbol -- comes the
        #: loop's depth after its first word in (``data``, ``pilots``); after it a word a cycle, as the
        #: input comes -- the link's own rate, nothing to fit.
        self.tag_phase = _phase(self, "tag", SEEDS["rx.tag"], cmd=(self.s_in.last, self.m_tag.first),
                                signs=(self.s_sign.last, self.m_tag.first))
        self.data_phase = _phase(self, "data", SEEDS["rx.lat"], lat=(self.s_in.first, self.m_d.first))
        self.pilot_phase = _phase(self, "pilots", SEEDS["rx.lat"], lat=(self.s_in.first, self.m_p.first))

    def kernel_task(self) -> KernelTask:
        return KernelTask("dmrs_ls_task", "dmrs_ls_task.h", ("s_in", "s_sign", "m_tag", "m_p", "m_d"),
                          framed=("s_in", "m_tag", "m_d"))

    def run_iter(self):
        cmd = yield from self.s_in.get_schema(SlotCmd)
        signs = yield from _rest(self.s_sign, E_SIGN.bitwidth, N_SIGN_W)
        xq = unpack(signs, E_SIGN).reshape(-1)
        yield self.tag_phase.timeout()
        yield from self.m_tag.write(Tag(tx_id=cmd.tx_id, user=cmd.user))
        per = self.clk.period
        for sym in range(wl.N_SYM):
            # Cut through, as the body's WORDS loop: the symbol's words out the loop's depth after its first
            # word in, then as they come -- on m_d a word a cycle, on m_p a pilot every other cycle, the last
            # pilot (subcarrier PILOTS[-1]) a cycle before the symbol's last word.
            xin = yield from self.s_in.begin_read(pending_ok=True)
            words = np.asarray(xin.data, dtype=np.uint64).reshape(-1, _chunks(E_RE.bitwidth))
            if sym == wl.DMRS_SYM:
                yq = unpack(words, E_RE)                                   # [k, rx]
                out, data, span = self.m_p, pack(g.ls_fixed(yq[wl.PILOTS], xq[:, None]), E_HP), self.pilot_phase
                fill = int(wl.PILOTS[-1] - wl.PILOTS[0])
            else:
                out, data, span, fill = self.m_d, words, self.data_phase, words.shape[0] - 1
            yield span.timeout()
            w = yield from out.begin(data)
            yield from self.s_in.end_read(xin, charge_beats=True)    # the input taken as it comes
            yield from _until(self, w.first + fill * per)
            yield from out.end(w)                                    # the output trails it

    def workload(self, kind: str = "test") -> dict:
        if kind == "calib":
            return calib_rx(kind)
        return {"s_in": stim_in(kind), "s_sign": stim_sign(kind)}

    def golden(self, kind: str = "test") -> dict:
        sl = scenario(kind)
        return {"m_tag": [hdr(Tag(tx_id=s.tx_id, user=s.user), W_TAG) for s in sl],
                "m_p": [ls_words(s) for s in sl],
                "m_d": [pack(s.yq[sym], E_RE) for s in sl for sym in data_symbols()]}


@dataclass
class WienerFir(FreeRunMod):
    """The back: one firing a slot.  The tag, the table, the pilots; then ``Resp``, ``H_hat`` a word every
    ``ceil(4 T / P)`` cycles, and the ``Status``.  A table for another user: ``Resp``, ``BAD_TABLE``, stop.
    Its body is ``src/wiener_fir_task.h``, templated on P."""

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
        #: The Resp a span after the last pilot (the pilot loop drained).
        self.resp_phase = _phase(self, "resp", SEEDS["fir.resp"], pilots=(self.s_p.last, self.m_out.first))
        #: Pattern 3 (produce): H's first word a subcarrier's MACs and the pipeline's depth after both the
        #: pilots and the table are in (two leads), then a word every ``ii`` cycles (the fill).
        self.fir_phase = TimedPhase(
            "fir", spans={"pilots": (self.s_p.last, self.m_out.first),
                          "table": (self.s_table.last, self.m_out.first),
                          "fill": (self.m_out.first, self.m_out.last)},
            seed={"pilots": {"intercept": lat}, "table": {"intercept": lat},
                  "fill": {"intercept": float((N_SC - 1) * self.ii)}}, calib_dir=CALIB)
        self.add_timing_phase(self.fir_phase)
        #: The Status a span after the estimate's last word (the loop drained); for BAD_TABLE, after the Resp.
        self.status_phase = _phase(self, "status", SEEDS["fir.status"], status=(self.m_out.last, self.m_status.first))
        self.bad_phase = _phase(self, "bad", SEEDS["fir.status"], bad=(self.m_out.first, self.m_status.first))

    def kernel_task(self) -> KernelTask:
        """The body is templated on P (``template_args``): one body for every size."""
        return KernelTask("wiener_fir_task", "wiener_fir_task.h", ("s_tag", "s_table", "s_p", "m_out", "m_status"),
                          template_args=(self.macs_per_cycle,), framed=("s_tag", "s_table", "m_out", "m_status"))

    def run_iter(self):
        if self.halted:
            yield self.event()
        tag = yield from self.s_tag.get_schema(Tag)
        th = yield from self.s_table.get_schema(TableHdr)
        tab = yield from _rest(self.s_table, E_TAP.bitwidth, N_TAB_W)
        hp = yield from _rest(self.s_p, E_HP.bitwidth, N_P)
        yield self.resp_phase.timeout()
        yield from self.m_out.write(Resp(tx_id=tag.tx_id, user=tag.user))
        if int(th.user) != int(tag.user):
            yield self.bad_phase.timeout()
            yield from self.m_status.write(Status(tx_id=tag.tx_id, status=StatusCode.BAD_TABLE))
            self.halted = True
            yield self.event()               # fatal: only a reset brings it back
        table = unpack(tab, E_TAP).reshape(N_ROWS, T)
        h = g.fir_fixed(np.ascontiguousarray(unpack(hp, E_HP).T), g.window(), g.expand(table))
        yield from self.fir_phase.produce(self.m_out, pack(np.ascontiguousarray(h.T), E_H))
        yield self.status_phase.timeout()
        yield from self.m_status.write(Status(tx_id=tag.tx_id, status=StatusCode.OK))

    def workload(self, kind: str = "test") -> dict:
        if kind == "calib":
            return calib_fir(kind)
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
