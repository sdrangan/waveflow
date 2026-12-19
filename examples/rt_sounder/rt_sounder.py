"""rt_sounder.py — a channel sounder in a ray-traced street canyon, built on the shot buffers.

The worked example for :mod:`waveflow.rfenv` (``plans/sionna_rt/sionna_rt.md``, M5).  A transmitter
20 m up over an open cross street and a receiver at street level in the canyon, 72.6 m apart, in
Sionna RT's ``simple_street_canyon`` at 3.5 GHz, traced once into a committed channel file; then the
classic sounding experiment, as a design would do it::

    host --[ShotTxHdr | ZC]--> RfShotTx --> Rfdc DAC --RFSampIF--> RtChannel (the street)
                                                                        |
    host <--[window | samples]-- RfShotRx <-- Rfdc ADC <--RFSampIF------+

* the **host** loads one period of a Zadoff-Chu sequence into the transmitter's memory, once;
* :class:`~waveflow.hw.rf_shot_tx.RfShotTx` plays it out of memory, round and round, at the
  converter's rate;
* :class:`~waveflow.rfenv.nodes.RtChannel` is the air: every ray-traced path with its delay and gain;
* :class:`~waveflow.hw.rf_shot_rx.RfShotRx` captures what arrives into memory and announces each
  region to the host as a window;
* the **host** deconvolves one period of the capture by the sequence it loaded: the estimate is the
  ray-traced channel's taps (AC7).

**Both buffers use absolute indexing**, so a memory index is a timestamp: the transmitter plays word
*j* of its memory at the DAC's word *j* (mod the depth) and the receiver writes the ADC's word *k* at
``mem[k mod depth]``, telling the host *k* in each window's header.  So the host knows which sample of
the sequence left the DAC when each captured sample arrived, with no correlator to find the start: the
same correspondence ``examples/rf_shot_loopback`` measures a pure delay with.  One ``Rfdc`` owns both
epochs, so the two counters share an origin.

**Why this scene and these positions** (step 14): five paths (sionna-rt 2.2.0, ``max_depth = 3``).
Four arrive within 13.2 ns -- the strongest (the line of sight) at 242.1 ns, one 10.5 ns later
3.3 dB down, two weaker ones at −17.2 and −19.4 dB -- and spread over lags 23 to 37 at 122.88 MSa/s
(8.14 ns a sample); the fifth, at 355.0 ns and 24.6 dB down, is a separate echo at lags 43-44,
112.9 ns (13.9 samples) after the first path and inside AC7's −30 dB window.  So the sounder must
resolve both a dense cluster and a distant tap.

**Why ``FILT_LEN = 256``.**  A path at a fractional delay spreads into sinc sidelobes, so a channel
has taps above −30 dB well away from its paths.  The node realizes each delay with a Kaiser-windowed
sinc; Sionna's taps use the exact sinc.  The window attenuates far sidelobes: with the default 64
taps this scene's taps above −30 dB differ from Sionna's by up to 1.49 dB, with 256 by 0.125 dB
(measured at step 14), which leaves AC7's 0.5 dB bound for the converters' quantization.  The cost is
a longer declared latency, D = 128 samples, which the sounder subtracts with the converter hop.

**Why the sequence is one buffer long.**  The transmitter repeats its memory, so what goes on the air
is periodic with the buffer's length; a Zadoff-Chu sequence of exactly that length
(:data:`NSAMP`) keeps the periodic autocorrelation ideal, and one period of the capture deconvolves
exactly.
"""

from __future__ import annotations

import math
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import numpy as np

from waveflow.build.composite_gen import RFSOC4X2_CLK_HZ
from waveflow.hw.arrayutils import array
from waveflow.hw.clock import Clock
from waveflow.hw.fixpoint import from_real, to_real
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import StreamIF
from waveflow.hw.rf_relayout import slots_per_word, to_dense, to_slots
from waveflow.hw.rf_sample_if import RFSampIF
from waveflow.hw.rf_shot_rx import (
    N_REGION,
    RfShotRx,
    split_windows,
    window_abs_index,
)
from waveflow.hw.rf_shot_tx import SHOT_LOADED, SHOT_LOOP, RfShotTx, shot_tx_schemas
from waveflow.hw.rfdc import Rfdc
from waveflow.hw.rfdc_samp_word import Rfsoc4x2SampWord, pack, unpack
from waveflow.rfenv.apply import taps
from waveflow.rfenv.cache import load_or_trace
from waveflow.rfenv.nodes import RtChannel
from waveflow.rfenv.noise import gain_db_for_dbfs
from waveflow.rfenv.paths import PathSet
from waveflow.rfenv.sionna_backend import DeviceSpec, SceneSpec, SolverSpec
from waveflow.rfenv.waveforms import ZadoffChu
from waveflow.simulation.simulation import Simulation
from waveflow.simulation.stream_tb import StreamDriver, StreamSink

HERE = Path(__file__).resolve().parent
#: The committed channel file's stem (``.npz`` + ``.json``).
CHANNEL = HERE / "data" / "street_canyon"

#: The scene: Sionna RT's street canyon; a transmitter 20 m up over an open cross street, a receiver
#: at street level in the canyon.
SPEC = SceneSpec(
    scene="simple_street_canyon",
    frequency_hz=3.5e9,
    transmitters=(DeviceSpec("tx", (-30.0, 0.0, 20.0)),),
    receivers=(DeviceSpec("rx", (40.0, 5.0, 1.5)),),
    solver=SolverSpec(max_depth=3),
)

#: The grid: the plan's default test case, 122.88 MSa/s.
SAMP_RATE = 122.88e6
BLKSIZE = 256
#: The RFSoC 4x2's I/Q word: two complex samples (four 14-in-16 slots) a 64-bit beat.
WORD = Rfsoc4x2SampWord.specialize(samp_per_word=2, iq_mode=True)
WORD_BW = int(WORD.bitwidth)
#: Complex samples a word.
SPW = int(WORD.samp_per_word)
#: The converter's amplitude reference, both directions.
FULL_SCALE = 1.0
#: The interpolator length (see the module doc) and its declared delay.
FILT_LEN = 256

#: Memory depth in words, **the same on both ends**, so one modulus relates a sent address to an
#: arrived one.
DEPTH = 512
#: Complex samples in one buffer: the period of what the transmitter plays.
NSAMP = DEPTH * SPW
#: The receiver announces one region at a time.
REGION_WORDS = DEPTH // N_REGION
#: Words per converter block: the buffers' chunk and the RF grid's block are one quantum.
BLK_WORDS = BLKSIZE // SPW

#: The sounding sequence: one buffer long (see the module doc), root coprime with it.
ZC = ZadoffChu(length=NSAMP, root=25)
#: The DAC drives the sequence at half full scale; ``tx_gain_db = 0`` reads DAC units as sqrt(W).
ZC_AMPLITUDE = 0.5
#: Where AC7 puts the strongest tap at the ADC.
TARGET_DBFS = -10.0
#: Taps compared: every one within this many dB of the strongest.
TAP_WINDOW_DB = 30.0

#: Blocks each RF grid runs for: the load and the wait for a buffer boundary (under absolute
#: indexing a playout starts at the next one), the loop's startup, and two whole periods captured
#: after it.
N_BLK = 28

#: The header / response pair for this geometry (the buffers count 14-in-16 slots: two a sample).
HDR, RESP = shot_tx_schemas(DEPTH, slots_per_word(WORD))


def channel() -> PathSet:
    """The committed channel file, checked against :data:`SPEC` and never traced again here."""
    return load_or_trace(SPEC, CHANNEL, retrace="never")


def channel_taps(
    paths: PathSet, n_lags: int, samp_rate: float = SAMP_RATE
) -> np.ndarray:
    """Sionna's taps of ``paths`` at lags ``0 .. n_lags - 1`` (bandwidth = the sample rate), 1-D."""
    return taps(paths, samp_rate, 0, int(n_lags) - 1)[0, 0, 0]


def gain_for_target(paths: PathSet, samp_rate: float, tx_amplitude: float) -> float:
    """The receive gain (amplitude dB) that puts the strongest tap's share of a constant-envelope
    waveform of ``tx_amplitude`` (sqrt(W)) at :data:`TARGET_DBFS`."""
    n = math.ceil(paths.max_delay() * samp_rate) + 8
    h_max = float(np.abs(channel_taps(paths, n, samp_rate)).max())
    return gain_db_for_dbfs((h_max * tx_amplitude) ** 2, TARGET_DBFS, FULL_SCALE)


def sounder_gain_db(paths: PathSet) -> float:
    """The receive gain: the DAC drives the ZC at :data:`ZC_AMPLITUDE` of full scale."""
    return gain_for_target(paths, SAMP_RATE, ZC_AMPLITUDE * FULL_SCALE)


# ---------------------------------------------------------------------------
# The samples, the memory and the frames
# ---------------------------------------------------------------------------


def _quantize(x: np.ndarray) -> np.ndarray:
    """Normalized complex samples -> the converter's stored integers (I and Q separately)."""
    st = WORD.samp_type()
    re = np.asarray(from_real(x.real, st), dtype=np.int64)
    im = np.asarray(from_real(x.imag, st), dtype=np.int64)
    return re + 1j * im


def _dequantize(stored: np.ndarray) -> np.ndarray:
    """The converter's stored integers -> normalized complex samples."""
    st = WORD.samp_type()
    re = to_real(array(st, np.real(stored).astype(np.int64)))
    im = to_real(array(st, np.imag(stored).astype(np.int64)))
    return re + 1j * im


def zc_stored() -> np.ndarray:
    """One period of the ZC at :data:`ZC_AMPLITUDE`, as the converter's stored integers."""
    return _quantize(ZC_AMPLITUDE * ZC.samples(0, NSAMP, SAMP_RATE))


def zc_buffer() -> np.ndarray:
    """What the transmitter plays, period after period: the loaded ZC as it leaves the DAC, sqrt(W)."""
    return _dequantize(zc_stored()) * FULL_SCALE


def zc_dense_words() -> np.ndarray:
    """The ZC as the **dense words a host loads** -- the transmitter's memory format.

    Through the converter word's packer and then the re-layout's own converter, so nothing here
    invents a layout.
    """
    slots = np.asarray(pack(WORD, zc_stored().reshape(1, -1)), dtype=np.uint64).ravel()
    return np.asarray(to_dense(WORD, slots), dtype=np.uint64).ravel()


def load_frame(tid: int = 0) -> np.ndarray:
    """The one command the host sends: load the ZC and loop it (``SHOT_LOOP``)."""
    h = HDR()
    h.opcode, h.tid, h.nrepeat = int(SHOT_LOOP), int(tid), 1
    return np.concatenate([np.asarray(h.serialize(word_bw=WORD_BW), dtype=np.uint64).ravel(),
                           zc_dense_words()])


def write_scenario(root, name: str = "cmd") -> None:
    """Materialize ``<root>/vectors/<name>``: the load frame the host's driver plays."""
    from waveflow.utils.burst_io import write_burst_bundle

    write_burst_bundle([load_frame()], Path(root) / "vectors" / name)


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------


@dataclass
class RtSounderTB(FreeRunMod):
    """The host's two ends, the two shot buffers, one converter, and the street between its edges.

    The design is the two buffers; the host is a driver (the load) and two sinks (the response and
    the windows); the air is :class:`~waveflow.rfenv.nodes.RtChannel`, on the node between the DAC
    edge and the ADC edge, never on either edge.
    """

    #: Blocks each RF grid runs for.
    n_blk: int = N_BLK
    #: The bundle the host's driver plays (see :func:`write_scenario`).
    in_bundle: str = "vectors/cmd"
    #: The channel's receive gain; ``None``: :func:`sounder_gain_db` (the strongest tap at -10 dBFS).
    gain_db: float | None = None
    #: The channel's noise figure; ``None`` (AC7) turns thermal noise off.
    noise_figure_db: float | None = None
    axis_clk: Clock = field(default_factory=lambda: Clock(freq=RFSOC4X2_CLK_HZ))

    potential_targets: ClassVar[frozenset[str]] = frozenset()

    def __post_init__(self) -> None:
        super().__post_init__()
        self.axis_clk = Clock(name=f"{self.name}_axis_clk", freq=RFSOC4X2_CLK_HZ)
        self.samp_clk = Clock(name=f"{self.name}_samp_clk", freq=SAMP_RATE)
        self.blk_period = BLKSIZE / SAMP_RATE
        #: The channel applied (the committed file).
        self.paths = channel()
        if self.gain_db is None:
            self.gain_db = sounder_gain_db(self.paths)

        # ONE converter, both directions: it owns both epochs, so a DAC word index and an ADC word
        # index are on one clock.
        self.rfdc = Rfdc(name=f"{self.name}_rfdc", sim=self.sim, n_rx=1, n_tx=1, word=WORD,
                         full_scale=FULL_SCALE, t0_rx=0.0, t0_tx=0.0)  # fmt: skip
        # Both buffers absolute: a memory index is a timestamp at both ends.
        self.tx = RfShotTx.for_word(WORD, depth=DEPTH, sim=self.sim, name=f"{self.name}_tx",
                                    clk=self.axis_clk, blk_words=BLK_WORDS, absolute_index=1)
        self.rx = RfShotRx.for_word(WORD, depth=DEPTH, sim=self.sim, name=f"{self.name}_rx",
                                    clk=self.axis_clk, blk_words=BLK_WORDS, absolute_index=1)
        self.chan = RtChannel(name=f"{self.name}_chan", sim=self.sim, pathset=self.paths,
                              filt_len=FILT_LEN, gain_db=float(self.gain_db),
                              noise_figure_db=self.noise_figure_db)  # fmt: skip

        w = self.rfdc.axis_bitwidth
        self.drv = StreamDriver(sim=self.sim, name=f"{self.name}_drv", bitwidth=w,
                                in_bundle=str(self.in_bundle), has_tlast=True)  # fmt: skip
        self.resp_snk = StreamSink(sim=self.sim, name=f"{self.name}_resp_snk", bitwidth=w,
                                   out_bundle="vectors/resp", has_tlast=True)  # fmt: skip
        # A host that keeps up: a sink that stalled mid-window would make the receiver drop, which
        # would be measuring the testbench.
        self.win_snk = StreamSink(sim=self.sim, name=f"{self.name}_win_snk", bitwidth=w,
                                  out_bundle="vectors/win", has_tlast=True,
                                  queue_size=4 * (REGION_WORDS + 1))  # fmt: skip
        for c in (self.tx, self.rx, self.chan, self.rfdc, self.drv, self.resp_snk, self.win_snk):
            self.add_comp(c)

        # --- the RF domain: two edges and the street between them ------------------------------
        self.dac_if = RFSampIF(name=f"{self.name}_dac_if", sim=self.sim, samp_clk=self.samp_clk,
                               n_ch=1, blksize=BLKSIZE, n_blk=int(self.n_blk),
                               complex_samp=True)  # fmt: skip
        self.dac_if.bind("tx", self.rfdc.tx_rf)
        self.dac_if.bind("rx", self.chan.rf_in)
        self.add_if(self.dac_if)
        self.adc_if = RFSampIF(name=f"{self.name}_adc_if", sim=self.sim, samp_clk=self.samp_clk,
                               n_ch=1, blksize=BLKSIZE, n_blk=int(self.n_blk),
                               complex_samp=True)  # fmt: skip
        self.adc_if.bind("tx", self.chan.rf_out)
        self.adc_if.bind("rx", self.rfdc.rx_rf)
        self.add_if(self.adc_if)

        # --- the PL domain ----------------------------------------------------------------------
        cmd_words = DEPTH + 1                     # one ShotTxHdr, then the payload
        for nm, master, slave, depth in (
                ("cmd", self.drv.stream_ep, self.tx.s_in, 2 * cmd_words),
                ("resp", self.tx.resp_out, self.resp_snk.stream_ep, None),
                ("dac", self.tx.samp_out, self.rfdc.tx_streams[0], 2 * BLK_WORDS),
                ("adc", self.rfdc.rx_streams[0], self.rx.samp_in, None),
                ("win", self.rx.w_out, self.win_snk.stream_ep, None)):
            kw = {} if depth is None else {"depth": int(depth)}
            ifc = StreamIF(name=f"{self.name}_{nm}_axis", sim=self.sim, clk=self.axis_clk,
                           bitwidth=w, **kw)  # fmt: skip
            ifc.bind("master", master)
            ifc.bind("slave", slave)
            self.add_if(ifc)
            setattr(self, f"{nm}_axis", ifc)

    @property
    def loop_blk_latency(self) -> int:
        """Block periods from the DAC's grid to the ADC's: one converter hop (a block exists at its
        grid tick and is transmitted across the following period) plus what the channel node
        declares.  Declared, not fitted."""
        return 1 + int(self.chan.blk_latency)

    @property
    def loop_latency_samp(self) -> int:
        """Samples from a DAC index to the ADC index of a zero-delay path: the hop and the
        channel's interpolator delay D, each counted once.  What :func:`estimate_taps` subtracts."""
        return int(self.loop_blk_latency) * BLKSIZE + int(self.chan.latency_samp)

    @property
    def run_until(self) -> float:
        """The grids' own length plus a two-block tail: both converters are free-running event
        sources, so the run needs a horizon."""
        return (int(self.n_blk) + 2) * self.blk_period


def run_sounder(root=None, **kw) -> RtSounderTB:
    """Build the graph, run it to the grids' horizon, return the testbench."""
    tb = RtSounderTB(name="tb", sim=Simulation(), **kw)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(root or tmp)
        write_scenario(base, name=Path(tb.in_bundle).name)
        for snk in (tb.drv, tb.resp_snk, tb.win_snk):
            snk.root = base
        tb.sim.run_sim(until=tb.run_until)
    return tb


# ---------------------------------------------------------------------------
# What the host reads back
# ---------------------------------------------------------------------------


def responses(tb: RtSounderTB) -> list[tuple[int, int]]:
    """``(tid, status)`` off the transmitter's response stream, in arrival order."""
    words = np.concatenate([np.asarray(b, dtype=np.uint64).ravel() for b in tb.resp_snk.words])
    n = RESP.nwords_per_inst(WORD_BW)
    out = []
    for i in range(0, words.size - n + 1, n):
        r = RESP().deserialize(words[i:i + n], word_bw=WORD_BW)
        out.append((int(r.tid), int(r.status)))
    return out


def captured(tb: RtSounderTB) -> dict[int, complex]:
    """``{ADC sample index: sample}``, normalized, from every announced window.

    Where each window sits comes from its header alone (:func:`window_abs_index`); its samples come
    back through the re-layout's own converter and the word's unpacker.
    """
    frames = [np.asarray(b, dtype=np.uint64).ravel() for b in tb.win_snk.words]
    out: dict[int, complex] = {}
    for w, (hdr, dense) in enumerate(split_windows(frames, WORD_BW)):
        k0 = window_abs_index(w, int(hdr.n_dropped), REGION_WORDS) * SPW
        slots = np.asarray(to_slots(WORD, dense), dtype=np.uint64).reshape(1, -1)
        samples = _dequantize(unpack(WORD, slots))[0] * FULL_SCALE
        for i, v in enumerate(samples.tolist()):
            out[k0 + i] = v
    return out


def n_dropped(tb: RtSounderTB) -> int:
    """Words the receiver could not place, from the last window's cumulative count."""
    frames = [np.asarray(b, dtype=np.uint64).ravel() for b in tb.win_snk.words]
    wins = split_windows(frames, WORD_BW)
    return int(wins[-1][0].n_dropped) if wins else 0


def sounding_lags(paths: PathSet) -> np.ndarray:
    """The lags one ZC period resolves, as the circle maps them: from the last lag the
    interpolator can reach (the longest path plus ``FILT_LEN / 2``) back round to negative lags.
    """
    n = ZC.length
    hi = math.ceil(paths.max_delay() * SAMP_RATE) + FILT_LEN // 2
    lags = np.arange(n)
    return np.where(lags <= hi, lags, lags - n)


def capture_window(tb: RtSounderTB) -> tuple[int, np.ndarray]:
    """``(k0, y)``: the **last** whole period of contiguous captured samples, past the startup.

    Past the startup means every sample in it saw a steady, periodic input: the first sample the
    transmitter played reached the ADC no later than its first non-zero capture, and the window
    starts at least the interpolator's span and the longest path after that.
    """
    cap = captured(tb)
    if not cap:
        raise AssertionError("the host received no window: nothing was captured.")
    ks = sorted(cap)
    nz = [k for k in ks if abs(cap[k]) > 0]
    if not nz:
        raise AssertionError("every captured sample is zero: the transmitter played nothing.")
    settle = nz[0] + FILT_LEN + math.ceil(tb.paths.max_delay() * SAMP_RATE)
    k0 = ks[-1] + 1 - NSAMP
    if k0 < settle:
        raise AssertionError(
            f"the capture ends at sample {ks[-1]}; a settled period needs it past "
            f"{settle + NSAMP - 1}. Raise n_blk.")
    missing = [k for k in range(k0, k0 + NSAMP) if k not in cap]
    if missing:
        raise AssertionError(f"the last period has {len(missing)} samples the host never got, "
                             f"the first at {missing[0]}.")
    return k0, np.array([cap[k] for k in range(k0, k0 + NSAMP)])


def estimate_taps(tb: RtSounderTB) -> np.ndarray:
    """The channel's taps at :func:`sounding_lags`, from the capture, in sqrt(W) per sqrt(W).

    One period of the capture, deconvolved circularly by the period the transmitter played.  Under
    absolute indexing the DAC played buffer sample ``s mod NSAMP`` at its sample ``s``, so ADC
    sample ``k`` over a zero-delay path carries buffer sample ``(k - loop latency) mod NSAMP``: the
    reference is the loaded buffer, rolled by that much.  Divided by the receive gain.  Entry ``i``
    is lag ``sounding_lags(...)[i]``.
    """
    k0, y = capture_window(tb)
    x = np.roll(zc_buffer(), -((k0 - tb.loop_latency_samp) % NSAMP))
    h_circ = np.fft.ifft(np.fft.fft(y) / np.fft.fft(x))
    return h_circ / (10.0 ** (float(tb.gain_db) / 20.0))


# ---------------------------------------------------------------------------
# AC7: the estimate against Sionna's taps
# ---------------------------------------------------------------------------


@dataclass
class TapComparison:
    """AC7's comparison.  Levels are dB relative to Sionna's strongest tap."""

    #: ``(lag, Sionna dB, estimate dB, estimate - Sionna dB)`` for every Sionna tap within
    #: :data:`TAP_WINDOW_DB` of the strongest.
    rows: list[tuple[int, float, float, float]]
    #: The strongest estimated tap at a lag where Sionna's is below the window: ``(lag, dB)``.
    spurious: tuple[int, float]
    #: Sionna's strongest lag and the estimate's.
    peak_lags: tuple[int, int]

    @property
    def worst_db(self) -> float:
        return max(abs(r[3]) for r in self.rows)

    def table(self) -> str:
        head = "lag   Sionna    sounder   diff (dB, re Sionna's strongest tap)"
        body = [
            f"{lag:3d}  {w:7.2f}  {g:8.2f}  {d:+7.3f}" for lag, w, g, d in self.rows
        ]
        tail = (
            f"worst |diff| {self.worst_db:.3f} dB; strongest lag Sionna {self.peak_lags[0]}, "
            f"sounder {self.peak_lags[1]}; strongest tap off Sionna's set: lag "
            f"{self.spurious[0]} at {self.spurious[1]:.2f} dB"
        )
        return "\n".join([head, *body, tail])


def compare_taps(paths: PathSet, h_est: np.ndarray) -> TapComparison:
    """Compare an estimate at :func:`sounding_lags` with ``rfenv.taps`` at the same lags."""
    lags = sounding_lags(paths)
    order = np.argsort(lags)
    want = np.empty(lags.size)
    want[order] = (
        np.abs(taps(paths, SAMP_RATE, int(lags.min()), int(lags.max()))[0, 0, 0]) ** 2
    )
    got = np.abs(np.asarray(h_est)) ** 2
    ref = want.max()
    w_db = 10 * np.log10(want / ref)
    g_db = 10 * np.log10(np.maximum(got, 1e-300) / ref)
    inside = w_db > -TAP_WINDOW_DB
    rows = [
        (int(lags[i]), float(w_db[i]), float(g_db[i]), float(g_db[i] - w_db[i]))
        for i in sorted(np.flatnonzero(inside), key=lambda i: lags[i])
    ]
    out = np.flatnonzero(~inside)
    j = out[np.argmax(g_db[out])]
    return TapComparison(
        rows=rows,
        spurious=(int(lags[j]), float(g_db[j])),
        peak_lags=(int(lags[np.argmax(want)]), int(lags[np.argmax(got)])),
    )


def main() -> None:
    """Sound the street canyon and print AC7's table."""
    tb = run_sounder()
    print(
        f"{SPEC.scene}, {SPEC.frequency_hz / 1e9:g} GHz, {SAMP_RATE / 1e6:g} MSa/s; gain_db "
        f"{tb.gain_db:.2f}; loop latency {tb.loop_latency_samp} samples; responses "
        f"{responses(tb)}; words dropped {n_dropped(tb)}"
    )
    print(compare_taps(tb.paths, estimate_taps(tb)).table())


if __name__ == "__main__":
    main()
