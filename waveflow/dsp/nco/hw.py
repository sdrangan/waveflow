"""The NCO kernels in pysim: ``SinCos`` and ``Nco`` (``plans/nco_cordic.md``, Stages 3 and 4).

Both are leaf ``FreeRunMod`` kernels on streams. Their arithmetic is :mod:`.model`, called whole from
``run_iter``, so a kernel's output is the golden's bit for bit.

**Lanes** (D7): ``s`` samples a cycle. Each port's word is ``s`` of its own elements: an angle is
``wa`` bits, a complex sample twice its component's width. ``word_widths()`` gives every port's width,
and the top is generated with those widths (``composite_top_spec(..., port_widths=...)``).

``SinCos`` -- a plain stream block (open question 5, as the plan leans): no command, no state, nothing
to report.  Each burst of angles on ``s_in`` gives one burst of ``(cos, sin)`` on ``m_out``, the same
number of words, TLAST where the input had it::

    s_in  : angle[0 .. k*s-1]                 (ap_ufixed<wa, 0>, s a word)
    m_out : (cos, sin)[0 .. k*s-1]            (complex out_fmt, s a word)

``Nco`` -- command-response (D8). Commands and data come from different places (a controller and a
sample stream), so they are two input streams; each command takes the next data burst::

    s_cmd    : NcoCmd(tx_id, flags, n, phase0, dphase)                       (32-bit words)
    s_data   : x[0 .. n-1]                       (mixer only: complex data_fmt, s a word, one burst)
    m_out    : NcoResp(tx_id, n) | y[0 .. n-1]                               (complex out_fmt, s a word)
    m_status : NcoStatus(tx_id, code)                                        (32-bit words)

``source=True`` drops ``s_data`` and writes the tone ``exp(j 2 pi phase)``. ``flags`` bit 0 is
``continue_phase``: start from the phase the last command left, not ``phase0``. **Errors are fatal**:
``n`` zero or not a multiple of ``s`` -> ``BAD_N`` (no results; nothing was done); a data burst that
ends early -> its results closed short, ``TLAST_EARLY``. Either way the status is written, then the
kernel stops taking commands.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import ClassVar

import numpy as np

from waveflow.hw.arrayutils import array, read_array, write_array
from waveflow.hw.clock import Clock
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import DataList, EnumField, IntField
from waveflow.hw.fixpoint import FixedField
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwParam
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave
from waveflow.hw.timed_phase import TimedPhase
from waveflow.utils import complexutils as cx
from waveflow.utils.burst_io import StreamBurst
from waveflow.utils.fixputils import Format, OMode, QMode

from . import model as m

__all__ = [
    "CMD_W",
    "Nco",
    "NcoCmd",
    "NcoCode",
    "NcoJob",
    "NcoResp",
    "NcoStatus",
    "SinCos",
    "angle_field",
    "nco_expected",
    "nco_stimulus",
    "sample_field",
    "sincos_expected",
]

#: The command and status streams' word width.
CMD_W = 32

# --------------------------------------------------------------------------- schemas
U16 = IntField.specialize(bitwidth=16, signed=False, include_dir="include")
U32 = IntField.specialize(bitwidth=32, signed=False, include_dir="include")


class NcoCode(IntEnum):
    """What a status reports about its command."""
    OK = 0
    TLAST_EARLY = 1          # the data burst ended before n samples: fatal
    BAD_N = 2                # n is zero or not a multiple of s: fatal, nothing done


NcoCodeField = EnumField.specialize(enum_type=NcoCode)

#: ``NcoCmd.flags`` bit 0: start from the phase the last command left.
CONTINUE_PHASE = 1


class NcoCmd(DataList):
    """One command: the samples to make or rotate and the phase to do it with."""
    elements: ClassVar[dict] = {
        "tx_id":  {"schema": U16, "description": "the sender's command id, echoed"},
        "flags":  {"schema": U16, "description": "bit 0: continue_phase (ignore phase0)"},
        "n":      {"schema": U32, "description": "samples, a positive multiple of s"},
        "phase0": {"schema": U32, "description": "the first sample's phase, turns * 2**wp"},
        "dphase": {"schema": U32, "description": "the phase step a sample, turns * 2**wp (wraps)"},
    }


class NcoResp(DataList):
    """The header of a command's results on ``m_out``."""
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "echo of the command's tx_id"},
        "n":     {"schema": U32, "description": "echo of the command's n: the samples that follow"},
    }


class NcoStatus(DataList):
    """One per command, after its results."""
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "the command it reports on"},
        "code":  {"schema": NcoCodeField, "description": "OK, TLAST_EARLY or BAD_N (both fatal)"},
    }


SCHEMA_CLASSES = [NcoCodeField, NcoCmd, NcoResp, NcoStatus]


def angle_field(wa: int) -> type[FixedField]:
    """An angle: ``ap_ufixed<wa, 0>`` (turns)."""
    return FixedField.specialize(wa, 0, signed=False, include_dir="include")


def sample_field(fmt: Format) -> type[ComplexField]:
    """A complex sample on a stream: components ``ap_fixed<W, I>``. The stored bits are all a stream
    carries, so the element type has the default modes; the rounding and saturation of the output are
    the arithmetic's (:mod:`.model`), not the stream's. (One type per ``<W, I>`` also keeps one
    generated header per element.)"""
    return ComplexField.specialize(FixedField.specialize(fmt.W, fmt.int_bits, fmt.signed),
                                   include_dir="include")


def _out_format(w: int, i: int) -> Format:
    """An output format: rounded and saturating (D9's defaults)."""
    return Format(w, i, True, QMode.AP_RND, OMode.AP_SAT)


def _calib_dir():
    """Where the blocks' timed phases load their fits: the packaged platform's record store
    (Vitis / Vivado 2025.1, xczu48dr at 4 ns), a record per configuration measured there
    (``rtl.build_dag(..., calibrate=True)``, :mod:`waveflow.dsp.nco.timing`); the seeds elsewhere."""
    from waveflow.linalg.cost import platform_dir

    return platform_dir()


# --------------------------------------------------------------------------- SinCos
@dataclass
class SinCos(FreeRunMod):
    """Angles in, ``(cos, sin)`` out, ``s`` a cycle: a plain stream block on :func:`model.sincos`.

    Build parameters: ``s``; ``impl`` (``"cordic"`` / ``"lut"``); ``wa``; the output's ``out_w`` /
    ``out_i`` (rounded, saturating); ``n_iter`` (CORDIC); ``lut_addr`` (the table)."""

    cpp_kernel_name: ClassVar[str | None] = "nco_sincos"
    hls_stateless: ClassVar[bool] = True
    endpoint_port_widths: ClassVar[bool] = True
    #: Its phases have no feature, so nothing is held out of their fit.
    calib_holdout: ClassVar[dict] = {}
    build_fields: ClassVar[tuple[str, ...]] = ("impl",)

    s: HwParam[int] = 1
    wa: HwParam[int] = 18
    out_w: HwParam[int] = 16
    out_i: HwParam[int] = 1
    n_iter: HwParam[int] = 16
    lut_addr: HwParam[int] = 10
    impl: str = "cordic"
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))   # the RFSoC fabric clock (4 ns)

    def __post_init__(self) -> None:
        super().__post_init__()
        if int(self.s) < 1:
            raise ValueError(f"{self.name}: s must be at least 1, got {self.s}")
        self.cfg = m.SinCosConfig(impl=self.impl, wa=int(self.wa),
                                  out_fmt=_out_format(int(self.out_w), int(self.out_i)),
                                  n_iter=int(self.n_iter), lut_addr=int(self.lut_addr))
        self.angle_t = angle_field(int(self.wa))
        self.out_t = sample_field(self.cfg.out_fmt)
        w = self.word_widths()
        self.s_in = FramedStreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=w["s_in"])
        self.m_out = FramedStreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=w["m_out"])
        for ep in (self.s_in, self.m_out):
            self.add_endpoint(ep)
        # Its timing: the HLS body is a free-running element loop (a word in, a word out, TLAST passed
        # through), so a burst's results end its latency after its last angle, and the burst's length is
        # never known up front -- no feature. The fill is 0, and fixed, not fitted (TimedPhase.fixed): the
        # input paces the output (the pipeline's tail rule, L.last + latency), so a fit of the measured
        # fill -- the burst's length, 49 cycles on the calib bursts -- would only delay short ones. Seeds from the body's structure, placeholders until Stage 6b: the
        # CORDIC's n_iter stages plus a few for the quadrant and the requantize; the table's read and adds.
        depth = self._depth()
        self.samp_phase = TimedPhase(
            "samples", spans={"latency": (self.s_in.first, self.m_out.first),
                              "fill_time": (self.m_out.first, self.m_out.last)},
            seed={"latency": {"intercept": float(depth)}, "fill_time": {"intercept": 0.0}},
            calib_dir=_calib_dir(), fixed=("fill_time",))
        self.add_timing_phase(self.samp_phase)

    def _depth(self) -> int:
        """The seed's depth: the CORDIC's n_iter stages plus a few for the quadrant and the requantize;
        the table's read and adds."""
        return int(self.n_iter) + 4 if self.impl == "cordic" else 6

    def _overlap(self) -> int:
        """Bursts in flight in ``run_iter``: at RTL a one-word burst occupies the loop for its latency,
        so up to that many are in it at once (the lab, 6b: overlap 2 held the gate's 1- and 2-word
        bursts back 7 cycles; 4 matched RTL within a cycle).  The seed's depth bounds it.  Computed,
        not stored: an attribute would be hashed into the module's identity and move its record."""
        return max(2, self._depth())

    def word_widths(self) -> dict[str, int]:
        """Every port's word: ``s`` of its elements."""
        s = int(self.s)
        return {"s_in": s * int(self.wa), "m_out": s * 2 * int(self.out_w)}

    def compute_words(self, words) -> np.ndarray:
        """One burst of angle words -> the burst of ``(cos, sin)`` words (every lane is a sample)."""
        s, w = int(self.s), self.word_widths()
        n = len(words) * s
        a = read_array(np.asarray(words, dtype=np.uint64), self.angle_t, w["s_in"], n).val
        c, sn = m.sincos(np.asarray(a, dtype=np.uint64), self.cfg)
        return np.asarray(write_array(cx.make_complex(c, sn, self.cfg.out_fmt), elem_type=self.out_t,
                                      word_bw=w["m_out"]), dtype=np.uint64)

    def run_iter(self):
        """One burst in, its results out: the element loop, the next burst read while this one's
        results leave (``overlap``: as many bursts in flight as the pipeline holds, so a run of short
        bursts is not throttled), as the free-running body does."""
        yield from self.samp_phase.pipeline(self.compute_words, load=self.s_in.get(),
                                            store=self.m_out.write(), overlap=self._overlap())

    #: The configuration struct its body is instantiated on (``hls.render_cfg``), and its header.
    cfg_struct: ClassVar[str] = "nco_sincos_cfg"

    @property
    def cmd_headers(self) -> tuple[str, ...]:
        """Headers the generated top includes before the body: the configuration."""
        return (f"{self.cfg_struct}.h",)

    def nco_config(self) -> m.NcoConfig:
        """The configuration as an :class:`~.model.NcoConfig` (what ``hls.render_cfg`` writes)."""
        return m.NcoConfig(sincos=self.cfg, out_fmt=self.cfg.out_fmt)

    @classmethod
    def get_rm(cls, platform):
        """The block's resources (its top's csynth estimate, Vitis HLS 2025.1, xczu48dr at 4 ns):
        measured where ``nco_resources``' ledger has the configuration, fitted where not
        (:mod:`waveflow.dsp.nco.calib`)."""
        from .calib import resource_model

        return resource_model(platform)

    def kernel_task(self):
        from waveflow.hw.mem_stream import KernelTask
        w = self.word_widths()
        return KernelTask("nco_sincos_task", "nco_sincos_task.h", ("s_in", "m_out"),
                          template_args=(self.cfg_struct, w["s_in"], w["m_out"]),
                          framed=("s_in", "m_out"))

    def angles(self, kind: str = "test") -> list[np.ndarray]:
        """The scenario's angle bursts: quadrant edges, then random bursts of 1 to 9 words."""
        rng = np.random.default_rng(3)
        s, wa = int(self.s), int(self.wa)
        q = 1 << (wa - 2)
        edges = np.array([0, q, 2 * q, 3 * q, q // 2, q - 1, q + 1, (1 << wa) - 1], dtype=np.uint64)
        edges = np.resize(edges, -(-len(edges) // s) * s)
        lengths = (1, 4, 9, 2) if kind == "test" else (8, 16, 32, 48, 64, 96, 128)
        return [edges] + [rng.integers(0, 1 << wa, n * s, dtype=np.uint64) for n in lengths]

    def workload(self, kind: str = "test") -> dict:
        w = self.word_widths()["s_in"]
        return {"s_in": [StreamBurst(np.asarray(write_array(a, elem_type=self.angle_t, word_bw=w),
                                                dtype=np.uint64), True)
                         for a in self.angles(kind)]}

    def golden(self, kind: str = "test") -> dict:
        return {"m_out": sincos_expected(self, self.angles(kind))}


def sincos_expected(blk: SinCos, angles: list[np.ndarray]) -> list[np.ndarray]:
    """``m_out``'s bursts for these angle bursts, from the model."""
    w = blk.word_widths()["m_out"]
    out = []
    for a in angles:
        c, s = m.sincos(a, blk.cfg)
        out.append(np.asarray(write_array(cx.make_complex(c, s, blk.cfg.out_fmt), elem_type=blk.out_t,
                                          word_bw=w), dtype=np.uint64))
    return out


# --------------------------------------------------------------------------- Nco
#: The idle cycles before a late data burst in the mixer's ``calib`` workload, counted from the driver's
#: previous data burst -- which, back to back, the driver sends well ahead of the body: so long enough
#: for the body to finish the commands queued before it (the 200-sample one included, at the slowest
#: swept configuration) and wait for the data.  256 left the first late command's data early at
#: n_iter = 18 in pysim.
LATE_DATA_GAP = 512


@dataclass(frozen=True)
class NcoJob:
    """One command as intended: its fields and, for the mixer, its data (a structured complex array
    in ``data_fmt``) and how many samples are actually sent (fewer is a burst that ends early)."""
    tx_id: int
    n: int
    phase0: int = 0
    dphase: int = 0
    cont: bool = False
    data: np.ndarray | None = None
    sent: int | None = None
    #: Idle cycles before this command's data burst (the mixer): data that comes after the body is
    #: ready for it, so the first sample waits for the data, not the command.
    data_gap: int = 0

    @property
    def n_sent(self) -> int:
        return self.n if self.sent is None else int(self.sent)

    def cmd(self) -> NcoCmd:
        return NcoCmd(tx_id=self.tx_id, flags=CONTINUE_PHASE if self.cont else 0, n=self.n,
                      phase0=self.phase0, dphase=self.dphase)


@dataclass
class Nco(FreeRunMod):
    """The NCO: a tone generator (``source=True``) or a mixer, ``s`` samples a cycle.

    Build parameters: ``s``, ``wp`` (at most 32: the command's phase fields), the sincos core's
    (``impl``, ``wa``, ``n_iter``, ``lut_addr``; the tone's format is the output's), and for the mixer
    ``datapath`` (``"cordic"`` / ``"multiply"``), ``gain_comp``, ``data_w`` / ``data_i``, ``shift``.
    The phase the last command left is state: it survives between commands (``continue_phase``)."""

    cpp_kernel_name: ClassVar[str | None] = "nco"
    endpoint_port_widths: ClassVar[bool] = True
    build_fields: ClassVar[tuple[str, ...]] = ("impl", "datapath")
    calib_holdout: ClassVar[dict] = {"nwords": (48, 200)}

    s: HwParam[int] = 1
    wp: HwParam[int] = 32
    wa: HwParam[int] = 18
    n_iter: HwParam[int] = 16
    lut_addr: HwParam[int] = 10
    out_w: HwParam[int] = 16
    out_i: HwParam[int] = 1
    data_w: HwParam[int] = 16
    data_i: HwParam[int] = 1
    shift: HwParam[int] = 0
    source: HwParam[int] = 0
    gain_comp: HwParam[int] = 1
    impl: str = "cordic"
    datapath: str = "cordic"
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))   # the RFSoC fabric clock (4 ns)

    def __post_init__(self) -> None:
        super().__post_init__()
        if int(self.s) < 1:
            raise ValueError(f"{self.name}: s must be at least 1, got {self.s}")
        if not int(self.wa) <= int(self.wp) <= 32:
            raise ValueError(f"{self.name}: wp must be wa..32 (the command's phase fields are 32 bits)")
        out = _out_format(int(self.out_w), int(self.out_i))
        sc = m.SinCosConfig(impl=self.impl, wa=int(self.wa), out_fmt=out, n_iter=int(self.n_iter),
                            lut_addr=int(self.lut_addr))
        self.cfg = m.NcoConfig(wp=int(self.wp), sincos=sc, datapath=self.datapath,
                               gain_comp=bool(int(self.gain_comp)),
                               data_fmt=Format(int(self.data_w), int(self.data_i)), out_fmt=out,
                               shift=int(self.shift))
        self.is_source = bool(int(self.source))
        self.data_t = sample_field(self.cfg.data_fmt)
        self.out_t = sample_field(out)
        self._phase = 0                              # the phase the last command left
        w = self.word_widths()
        self.s_cmd = FramedStreamIFSlave(name=f"{self.name}_s_cmd", sim=self.sim, bitwidth=CMD_W)
        self.m_out = FramedStreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=w["m_out"])
        self.m_status = FramedStreamIFMaster(name=f"{self.name}_m_status", sim=self.sim, bitwidth=CMD_W)
        eps = [self.s_cmd, self.m_out, self.m_status]
        if not self.is_source:
            self.s_data = FramedStreamIFSlave(name=f"{self.name}_s_data", sim=self.sim,
                                              bitwidth=w["s_data"])
            eps.insert(1, self.s_data)
        for ep in eps:
            self.add_endpoint(ep)
        # Seeds from the body's structure, placeholders until Stage 6b: the datapath's depth (the
        # sincos core's, a CORDIC rotation's, or the core's plus a complex multiply's) and a word a
        # cycle after it.
        core = int(self.n_iter) + 4 if (self.impl == "cordic" or
                                        (not self.is_source and self.datapath == "cordic")) else 6
        depth = core + (4 if (not self.is_source and self.datapath == "multiply") else 0)
        # The mixer's first sample waits for two things, each a lower bound (TimedPhase.lower_bounds):
        # its data (``latency``, from the data's first word) and its command (``start``, from the
        # command's last word: the body reads the command, writes the response, then the data).  Both
        # are needed at RTL: each input port has HLS's two-word register slice, so when commands come
        # back to back the next data's first words are taken while the body is still on the previous
        # command, and ``latency`` alone would stretch with that wait (plans/nco_cordic.md, 6b).
        fill = {"fill_time": (self.m_out.first, self.m_out.last)}
        start = {"start": (self.s_cmd.last, self.m_out.first)}
        seed = {"start": {"intercept": float(depth if self.is_source else depth + 5), "nwords": 0.0},
                "fill_time": {"intercept": -1.0, "nwords": 1.0}}
        if self.is_source:
            spans = {**start, **fill}
        else:
            spans = {"latency": (self.s_data.first, self.m_out.first), **start, **fill}
            seed["latency"] = {"intercept": float(depth), "nwords": 0.0}
        self.samp_phase = TimedPhase(
            "samples", spans=spans, features=("nwords",), seed=seed, calib_dir=_calib_dir())
        self.status_phase = TimedPhase(
            "status", spans={"status_time": (self.m_out.last, self.m_status.first)},
            seed={"status_time": {"intercept": 1.0}}, calib_dir=_calib_dir())
        for ph in (self.samp_phase, self.status_phase):
            self.add_timing_phase(ph)

    @property
    def ports(self) -> tuple[str, ...]:
        return ("s_cmd", "m_out", "m_status") if self.is_source else ("s_cmd", "s_data", "m_out", "m_status")

    def word_widths(self) -> dict[str, int]:
        s = int(self.s)
        w = {"s_cmd": CMD_W, "m_out": s * 2 * int(self.out_w), "m_status": CMD_W}
        if not self.is_source:
            w["s_data"] = s * 2 * int(self.data_w)
        return w

    cfg_struct: ClassVar[str] = "nco_cfg"

    @property
    def cmd_headers(self) -> tuple[str, ...]:
        """Headers the generated top includes before the body: the configuration and the messages."""
        return (f"{self.cfg_struct}.h", "nco_cmd.h", "nco_resp.h", "nco_status.h")

    def nco_config(self) -> m.NcoConfig:
        return self.cfg

    @classmethod
    def get_rm(cls, platform):
        """The block's resources (its top's csynth estimate, Vitis HLS 2025.1, xczu48dr at 4 ns):
        measured where ``nco_resources``' ledger has the configuration, fitted where not
        (:mod:`waveflow.dsp.nco.calib`)."""
        from .calib import resource_model

        return resource_model(platform)

    def kernel_task(self):
        """``nco_task`` (the mixer) or ``nco_src_task`` (the source), in ``nco_task.h``."""
        from waveflow.hw.mem_stream import KernelTask
        w = self.word_widths()
        if self.is_source:
            return KernelTask("nco_src_task", "nco_task.h", self.ports,
                              template_args=(self.cfg_struct, w["m_out"]), framed=self.ports)
        return KernelTask("nco_task", "nco_task.h", self.ports,
                          template_args=(self.cfg_struct, w["s_data"], w["m_out"]), framed=self.ports)

    def run_iter(self):
        """One firing = one command."""
        cmd = yield from self.s_cmd.get_schema(NcoCmd)
        n, tx = int(cmd.n), int(cmd.tx_id)
        if n == 0 or n % int(self.s):
            yield from self.m_status.write(NcoStatus(tx_id=tx, code=NcoCode.BAD_N))
            yield self.event()                       # fatal: never triggered
        p0 = self._phase if int(cmd.flags) & CONTINUE_PHASE else int(cmd.phase0)
        dp = int(cmd.dphase)
        yield from self.m_out.write(NcoResp(tx_id=tx, n=n))
        nw = n // int(self.s)
        if self.is_source:
            y, self._phase = m.tone(p0, dp, n, self.cfg)
            yield from self.samp_phase.produce(self.m_out, array(self.out_t, y), nwords=nw)
            got = n
        else:
            load = self.s_data.get_array(self.data_t, n)
            store = self.m_out.write_array(self.out_t, n)
            state = {}

            def compute(x):
                y, state["next"] = m.rotate(np.asarray(x.val), p0, dp, self.cfg)
                return array(self.out_t, y)

            r = yield from self.samp_phase.pipeline(compute, load=load, store=store, nwords=nw)
            got = len(r.y.val)
            self._phase = state["next"]
        code = NcoCode.OK if got == n else NcoCode.TLAST_EARLY
        yield self.status_phase.timeout()
        yield from self.m_status.write(NcoStatus(tx_id=tx, code=code))
        if code != NcoCode.OK:
            yield self.event()                       # fatal

    # ----------------------------------------------------------------- scenarios
    def jobs(self, kind: str = "test") -> list[NcoJob]:
        """The test scenario: lengths 1..12 words, a command that continues the phase, then (the
        mixer) a burst that ends early -- fatal, so the command after it is never answered; (the
        source) a bad ``n``, fatal the same way."""
        s = int(self.s)
        rng = np.random.default_rng(11)
        dfmt = self.cfg.data_fmt
        lim = 1 << (dfmt.W - 2)

        def data(n):
            return cx.make_complex(rng.integers(-lim, lim, n), rng.integers(-lim, lim, n), dfmt)

        gaps: dict[int, int] = {}
        if kind == "calib":
            # Back to back (the command's lead holds the first sample: the data is already there), then,
            # for the mixer, three whose data comes LATE_DATA_GAP cycles after the data before it, when
            # the body is waiting for it (the data's latency holds it):
            # each bound needs rows where it is the one that binds.
            lengths = (8, 16, 32, 48, 64, 96, 128, 160, 200)
            late = () if self.is_source else (16, 64, 128)
            spec = [(100 + i, n * s, 0x01000000 * (i + 1), 0x00A3D70A * (i + 1), False, None)
                    for i, n in enumerate(lengths + late)]
            gaps = {100 + len(lengths) + i: LATE_DATA_GAP for i in range(len(late))}
        else:
            spec = [(1, 4 * s, 0x10000000, 0x0147AE14, False, None),
                    (2, 1 * s, 0, 0x7FFFFFFF, False, None),
                    (3, 12 * s, 0, 0x0147AE14, True, None),           # continues command 2's phase
                    (4, 6 * s, 0xC0000000, 0xFFFF0000, False, None)]
            spec += [(5, 8 * s, 0, 0x01000000, False, 3 * s if s > 1 else 3)] if not self.is_source \
                else [(5, s + 1 if s > 1 else 0, 0, 1, False, None)]
            spec += [(6, 2 * s, 0, 0x02000000, False, None)]           # never answered
        return [NcoJob(tx, n, p0, dp, c, None if self.is_source else data(n), sent, gaps.get(tx, 0))
                for tx, n, p0, dp, c, sent in spec]

    def workload(self, kind: str = "test") -> dict:
        return nco_stimulus(self, self.jobs(kind))

    def golden(self, kind: str = "test") -> dict:
        return nco_expected(self, self.jobs(kind))


def nco_stimulus(blk: Nco, jobs: list[NcoJob]) -> dict:
    """The input streams for these jobs: a command burst each on ``s_cmd``; for the mixer, a data
    burst each on ``s_data`` (cut at ``n_sent``)."""
    cmds = [StreamBurst(np.asarray(j.cmd().serialize(word_bw=CMD_W), dtype=np.uint64), True) for j in jobs]
    if blk.is_source:
        return {"s_cmd": cmds}
    w = blk.word_widths()["s_data"]
    data = [StreamBurst(np.asarray(write_array(j.data[: j.n_sent], elem_type=blk.data_t, word_bw=w),
                                   dtype=np.uint64), True, gap_before=j.data_gap)
            for j in jobs if j.n_sent > 0]
    return {"s_cmd": cmds, "s_data": data}


def nco_expected(blk: Nco, jobs: list[NcoJob]) -> dict:
    """What each output records for these jobs, from the model: per command a ``NcoResp`` and its
    results on ``m_out``, a status on ``m_status``; nothing after the first error."""
    w = blk.word_widths()["m_out"]
    out, status, phase = [], [], 0
    for j in jobs:
        if j.n == 0 or j.n % int(blk.s):
            status.append(np.asarray(NcoStatus(tx_id=j.tx_id, code=NcoCode.BAD_N).serialize(word_bw=CMD_W),
                                     dtype=np.uint64))
            break
        p0 = phase if j.cont else j.phase0
        if blk.is_source:
            y, phase = m.tone(p0, j.dphase, j.n, blk.cfg)
        else:
            y, phase = m.rotate(j.data[: j.n_sent], p0, j.dphase, blk.cfg)
        out.append(np.asarray(NcoResp(tx_id=j.tx_id, n=j.n).serialize(word_bw=w), dtype=np.uint64))
        out.append(np.asarray(write_array(y, elem_type=blk.out_t, word_bw=w), dtype=np.uint64))
        code = NcoCode.OK if j.n_sent == j.n else NcoCode.TLAST_EARLY
        status.append(np.asarray(NcoStatus(tx_id=j.tx_id, code=code).serialize(word_bw=CMD_W),
                                 dtype=np.uint64))
        if code != NcoCode.OK:
            break
    return {"m_out": out, "m_status": status}
