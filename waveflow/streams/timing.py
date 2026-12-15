"""timing.py -- the stream blocks' decision cycles in pysim: a lookup per measured point on a platform.

``plans/stream_dispatch.md`` Stage 7.  Between consecutive frames (``StreamArbiter``) or jobs
(``StreamDispatch``) the HLS bodies spend idle cycles deciding: the ``empty()`` tests, the search, the
count or pointer update, entering the copy loop.  The pysim models decide at once.  A block given
``platform_dir`` -- a platform its decision cost was calibrated on -- adds the measured cycles to each
firing through :meth:`~waveflow.hw.hw_freerun.FreeRunMod.timed_delay`; a block given none stays untimed,
as before, so nothing that names no platform changes.

* **One model a block**, keyed by its task body on the platform (``components/<id>/``):
  ``stream_arbiter_task.decision`` on the basis ``(n, rr, w, fb)``, ``stream_dispatch_task.decision`` on
  ``(n, rr, kind)`` -- ``kind`` 0 a job sent, 1 a credit taken back, for a credit firing is a firing of
  its own -- and ``stream_demux_task.decision`` (``StreamDemux``, both its bodies) on ``(n, hdr, w, fb)``.
  ``n`` is the block's ports a side, ``rr`` 1 for round-robin, ``hdr`` 1 for a demux routed by a header
  field, ``w`` the width and ``fb`` the TLAST bursts a frame (``plans/osfb_pysim_fidelity.md``, causes E
  and F).
* **A lookup, not a law.**  The cost steps where Vitis reschedules the search (round-robin's gap at
  100 MHz goes 4, 5, 10, 20 from 2 to 16 workers), so between two measured points the truth can be
  anywhere: an unmeasured ``(n, rr)`` is ``UNCALIBRATED`` and :func:`attach` refuses it.
* **The residual framing** of :class:`~waveflow.calib.timing_model.TimingModel`: a span is the idle
  cycles between consecutive frames or jobs (or what one credit firing adds to them), and the model
  stores ``rtl - pysim + current``, so ``run_iter`` adds only what the channels do not already charge
  (the arbiter's frames are a cycle apart in pysim before any model; the dispatcher's, none).
* **The arbiter keyed by its width and frame too; the dispatcher by function.**  The calibration builds
  every block at 32 bits and 1-burst frames, and the arbiter also where a design needs it (at 4 inputs,
  128 bits and 2-burst frames: ``examples/os_filterbank``); the arbiter's basis carries ``w`` and ``fb``,
  so an arbiter at an unmeasured width or frame is refused, as an unmeasured ``n`` is -- a design
  calibrates at its own (``plans/stream_dispatch.md`` open question 7).  The dispatcher's basis has
  neither: the spot check (``--spot``, 4 ports) found every job gap one cycle longer at 128 bits and
  2-burst jobs, the credit firing unchanged, so a dispatcher at another width or frame is predicted to
  within about a cycle a job, and its model says so (``config_specific=False``).
* **Two contexts.**  Each block is calibrated alone, every port a top-level AXI-Stream port
  (``"ports"``, the component above).  Inside a composite its ports are FIFOs, and a firing can cost
  less: in the dispatcher pool at 250 MHz a job with a credit between took 5 cycles at 2 workers
  first-free and 9 at 4 round-robin, against the alone table's 3 + 4 and 5 + 5, so the timed pysim of
  that pool ran 6 to 15% long (``plans/stream_dispatch.md``, Stage 7).  A table measured in the block's
  calibration shell (``"internal"``, :mod:`waveflow.hw.shell`: every port an internal FIFO behind a
  ``StreamPass``) is filed beside it as ``<component>_internal``, and :func:`attach` uses it for a block
  inside a synthesized composite (:func:`~waveflow.calib.phases.phase_context`) wherever it holds every
  point the block fires at -- elsewhere the alone table, as before (``plans/ssr_fft_platform_ledger.md``
  Stage 10; timing-fidelity row 9).  Both shell tables are keyed by width and frame (:data:`BASIS_INTERNAL`):
  measured at 32 bits and 1-burst frames, they say nothing of another, which takes the alone table.

The cycles are the platform's clock's; :func:`attach` refuses a block on another clock, as ``VitisFft``
does.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from waveflow.calib.timing_model import RESIDUAL, TimingModel

#: The platform the blocks' decision cost is calibrated on: xczu48dr at 250 MHz, Vitis / Vivado 2025.1.
PLATFORM = "xczu48dr_250mhz_vitis2025_1"

#: Each block's component on the platform, and its basis.  The arbiter's carries its width (``w``, bits)
#: and frame (``fb``, TLAST bursts a frame) -- a design calibrates at its own (``plans/stream_dispatch.md``
#: open question 7; ``plans/osfb_pysim_fidelity.md`` cause E); the dispatcher's is still keyed by function.
COMPONENTS = {"arbiter": "stream_arbiter_task.decision", "dispatch": "stream_dispatch_task.decision",
              "demux": "stream_demux_task.decision"}
#: The demux's ``hdr``: 1 for ``route="header"`` (``stream_demux_hdr_task``), 0 by ``s_sel``.
BASIS = {"arbiter": ["n", "rr", "w", "fb"], "dispatch": ["n", "rr", "kind"], "demux": ["n", "hdr", "w", "fb"]}

#: The shell tables' bases: each block keyed by its width and frame too.  Measured at 32 bits and 1-burst
#: frames only, a shell table is not stretched to another width or frame before it is measured there (alone,
#: 2-burst frames at 128 bits made every job gap a cycle longer; 1-burst ones at 128 bits did not).
BASIS_INTERNAL = {"arbiter": ["n", "rr", "w", "fb"], "dispatch": ["n", "rr", "kind", "w", "fb"]}

#: The dispatcher's two firings.
JOB, CREDIT = 0, 1
#: Where a block's table was measured: alone (its ports the top's), or in its calibration shell.
CONTEXTS = ("ports", "internal")


def component(block: str, context: str = "ports") -> str:
    """The *block*'s component on a platform in *context*: ``<COMPONENTS[block]>`` alone, with
    ``_internal`` measured in its calibration shell."""
    if context not in CONTEXTS:
        raise ValueError(f"context must be one of {CONTEXTS}, got {context!r}")
    return COMPONENTS[block] + ("" if context == "ports" else "_internal")


def basis(block: str, context: str = "ports") -> list[str]:
    """The *block*'s table's basis in *context*."""
    return list(BASIS[block] if context == "ports" else BASIS_INTERNAL[block])


@dataclass
class StreamBlockTimingModel(TimingModel):
    """A :class:`TimingModel` whose residual is a lookup per measured point (``LookupCalibModel``)."""

    def __post_init__(self) -> None:
        super().__post_init__()
        from waveflow.calib.calib import LookupCalibModel

        # Seeded with an EMPTY table: a point never calibrated predicts no extra delay and reports
        # UNCALIBRATED -- what the fixture's first pysim pass needs, and what attach() refuses.
        self._model = LookupCalibModel(basis=list(self.features), target=RESIDUAL, name=self.component,
                                       path=self.calib_dir / "params.json",
                                       seed={"basis": list(self.features), "targets": [RESIDUAL],
                                             "table": []})


def model(block: str, platform_dir, clk=None, context: str = "ports") -> StreamBlockTimingModel:
    """The *block*'s (``"arbiter"``, ``"dispatch"`` or ``"demux"``) decision model on *platform_dir*, as
    measured in *context* (:data:`CONTEXTS`)."""
    from waveflow.calib.platform import PlatformCalib

    cid = component(block, context)
    return StreamBlockTimingModel(component=cid, calib_dir=PlatformCalib(platform_dir).component_dir(cid),
                                  features=basis(block, context), clk=clk, config_specific=False)


def features(n: int, round_robin: bool, kind: int | None = None, *, w: int | None = None,
             fb: int | None = None) -> dict[str, float]:
    """A firing's point on the basis: ``kind`` only for the dispatcher, ``w`` and ``fb`` (the width and the
    TLAST bursts a frame) for the arbiter, and for the dispatcher's shell table (a table ignores what its
    basis does not name)."""
    out = {"n": float(n), "rr": float(bool(round_robin))}
    if kind is not None:
        out["kind"] = float(kind)
    if w is not None:
        out["w"] = float(w)
    if fb is not None:
        out["fb"] = float(fb)
    return out


def demux_features(n: int, header: bool, w: int, fb: int) -> dict[str, float]:
    """A demux firing's point: its outputs, its route (``hdr``), width and frame."""
    return {"n": float(n), "hdr": float(bool(header)), "w": float(w), "fb": float(fb)}


def require_points(mod, block: str, points: list[dict]) -> None:
    """Refuse any of *points* -- the firings *mod* will make -- that ``mod.platform_dir`` has not measured:
    a lookup does not extrapolate.  At construction, so a design learns it at once."""
    from waveflow.calib.confidence import ConfidenceLevel

    tm = model(block, mod.platform_dir)
    for p in points:
        if tm.confidence_feat(p).level == ConfidenceLevel.UNCALIBRATED:
            raise ValueError(
                f"{mod.name}: {tm.component} has no measurement at {p} on {mod.platform_dir} -- the "
                f"decision cost is a lookup per measured point, not an extrapolation.  Calibrate it: "
                f"python -m waveflow.calib.fixtures.stream_blocks --work <short dir>")


def measured(tm: StreamBlockTimingModel, points: list[dict]) -> bool:
    """Does *tm*'s table hold every one of *points*?"""
    from waveflow.calib.confidence import ConfidenceLevel

    return all(tm.confidence_feat(p).level != ConfidenceLevel.UNCALIBRATED for p in points)


def attach(mod, block: str, points: list[dict]) -> StreamBlockTimingModel:
    """Attach the *block*'s model on ``mod.platform_dir`` to *mod* -- from its ``pre_sim``, so a structural
    copy that never simulates (a codegen rebuild at the class's default clock) needs no clock to agree,
    and its parent is known.  Inside a synthesized composite, the table measured in the block's
    calibration shell where it holds all of *points*; else the alone table.  Refuses a block whose clock
    is not the platform's (the model is in its cycles) and an unmeasured point (:func:`require_points`)."""
    pdir = Path(mod.platform_dir)
    pj = pdir / "platform.json"
    want = float(json.loads(pj.read_text(encoding="utf-8")).get("clk_freq_hz", 0) or 0) if pj.is_file() else 0.0
    if want and abs(want - float(mod.clk.freq)) > 1e-6 * want:
        raise ValueError(f"{mod.name}: platform {pdir.name} is calibrated at {want / 1e6:g} MHz, but this "
                         f"block's clock is {mod.clk.freq / 1e6:g} MHz")
    from waveflow.calib.phases import phase_context

    tm = None
    if block in BASIS_INTERNAL and phase_context(mod) == "internal":  # the demux has no shell table
        tm = model(block, pdir, mod.clk, context="internal")
        if not measured(tm, points):
            tm = None
    if tm is None:
        require_points(mod, block, points)
        tm = model(block, pdir, mod.clk)
    mod.add_timing_model(tm)
    return tm


def decide(mod, feats: dict):
    """The firing's decision cycles, as a ``timeout`` -- nothing at all (not even a zero timeout, which
    would reorder same-time events) on an untimed block."""
    if mod.timing_model is not None:
        dly = mod.timed_delay(feats)
        if dly > 0:
            yield mod.timeout(dly)
