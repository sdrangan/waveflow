"""calibrate.py -- measure one ``SsrFft`` configuration at RTL and file its timing record on a platform
(``plans/ssr_fft_platform_ledger.md`` Stage 2; the record is :mod:`.calib`'s).

Per configuration (``L``, the direction, ``inverse``, the commutator form, the reorder, the boundary): everything before csynth (:func:`.rtl.generate`), csynth if the RTL is missing or
stale, then a traced XSI run of two frames back to back.  From the waveform, every task's hop: each internal
channel's first write less the one before it, and the two boundary hops (:func:`read_task_hops`).  From
csynth's XML, the top's estimated clock and resources, and per task its estimate, every loop's II and depth
and its resources (:func:`csynth_report`).  Both go into one record under the FFT's key: the hops give the
task latencies (``pysim="tasks"`` / ``"flat"``) and the word chain's depths (``pysim="words"``).

Three ways to run it:

* ``python -m examples.ssr_fft.ssr_fft_calibrate --length 1024 [--inverse] [--direction runtime]``;
* :func:`calibrate` from Python;
* :class:`SsrFftCalibStep` on a build DAG -- fresh while the platform holds a record for the configuration.

**Build in a short directory**: csynth fails silently past the Windows path limit.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from waveflow.build.build import BuildConfig, BuildStep
from waveflow.build.composite_gen import RFSOC4X2_PART, RFSOC4X2_PERIOD_NS

from . import calib, rtl
from .hls import DEFAULT_COMMUTATOR, config_namespace

#: The reorder a calibration builds unless told otherwise (the one the examples use).
REORDER = "pingpong"
#: What the record names as the tool.
TOOL = "Vitis HLS / xsim 2025.1"


def fft_of(length: int, commutator: str = DEFAULT_COMMUTATOR, inverse: bool = False,
           direction: str = "fixed", reorder: str = REORDER, lanes: bool = False):
    """The ``SsrFft`` a calibration builds -- what its record is keyed by."""
    from waveflow.simulation.simulation import Simulation

    from .hw import SsrFft

    return SsrFft(name="ssr_fft", sim=Simulation(), L=length, reorder=reorder, commutator=commutator,
                  inverse=inverse, direction=direction, lanes=lanes)


def _num(xml: str, tag: str) -> float | None:
    m = re.search(rf"<{tag}>([\d.]+)</{tag}>", xml)
    return float(m.group(1)) if m else None


def _resources(xml: str) -> dict:
    block = xml[xml.index("<AreaEstimates>"):]
    block = block[block.index("<Resources>"):block.index("</Resources>")]
    return {k.lower(): int(_num(block, k) or 0) for k in ("BRAM_18K", "URAM", "DSP", "FF", "LUT")}


def _dut(root: Path):
    scen = json.loads((Path(root) / rtl.SCENARIO_JSON).read_text(encoding="utf-8"))
    return rtl.SsrFftSystem(**scen).tb.dut


def csynth_report(root: Path) -> dict:
    """The build at *root*: the top's estimated clock and resources, and per task its estimate, loops (II,
    depth) and resources -- csynth's own XML."""
    rep = Path(root) / f"{rtl.TOP}_proj" / "solution1" / "syn" / "report"
    top = (rep / "csynth.xml").read_text(encoding="utf-8")
    ns = config_namespace(_dut(root).geo)
    tasks = {}
    for f in sorted(rep.glob(f"{ns}_*_csynth.xml")):
        xml = f.read_text(encoding="utf-8")
        loops = re.findall(r"<PipelineII>(\d+)</PipelineII>\s*<PipelineDepth>(\d+)</PipelineDepth>", xml)
        tasks[f.name[len(ns) + 1:-len("_csynth.xml")]] = {
            "est_clock_ns": _num(xml, "EstimatedClockPeriod"),
            "loops": [{"ii": int(a), "depth": int(b)} for a, b in loops],
            **_resources(xml)}
    return {"est_clock_ns": _num(top, "EstimatedClockPeriod"), **_resources(top), "tasks": tasks}


def read_task_hops(root: Path) -> list[tuple[str, str, int]]:
    """Every task's hop from the traced run at *root*, in dataflow order: ``[(inst, kind, cycles)]``, the
    task that writes each channel -- its first write less the one before.  The input task's hop is from
    ``s_in``'s first beat; the last entry, ``("out", "out", c)``, is the last channel's write to ``m_out``'s
    first beat (the output task, which writes no channel)."""
    from vcdvcd import VCDVCD  # type: ignore[import-untyped]

    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.utils.trace import load_trace
    from waveflow.utils.vcd import handshake_cycles

    root = Path(root)
    dut = _dut(root)
    kind = {t.task.inst: t.task.kind for t in dut.tasks}
    widths = {n: int(ep.bitwidth) for n, ep in dut.boundary}
    man = composite_top_spec(dut, width=next(iter(widths.values())), port_widths=widths).trace_manifest()
    (vcd,) = sorted((root / rtl.SYSTEM_DIR / rtl.SYSTEM_TOP).glob("*_trace.vcd"))
    net = man["channels"][0]["write"]["full_n"]
    names = [s for s in VCDVCD(str(vcd), only_sigs=True).signals if s.endswith("." + net)]
    bt = load_trace(man, vcd, scope=names[0].rsplit(".", 1)[0])
    first = {c["producer"]: int(bt.fifo_beats(c["id"], "write")[0]) for c in man["channels"]
             if c["kind"] != "sob"}
    order = list(first)
    pre = f"{config_namespace(dut.geo)}_"
    from .testbench import port_names

    ins, outs = port_names(bool(dut.lanes))          # lanes: lane 0 (the lanes move together)
    port = handshake_cycles(vcd, {"in": (f"{ins[0]}_TVALID", f"{ins[0]}_TREADY"),
                                  "out": (f"{outs[0]}_TVALID", f"{outs[0]}_TREADY")})
    out = [(order[0].removeprefix(pre).removesuffix("_U0"), "in", first[order[0]] - int(port["in"][0]))]
    for prev, cur in zip(order, order[1:]):
        inst = cur.removeprefix(pre).removesuffix("_U0")
        out.append((inst, kind.get(inst, "?"), first[cur] - first[prev]))
    out.append(("out", "out", int(port["out"][0]) - first[order[-1]]))
    return out


def trace(root: Path, length: int, commutator: str = DEFAULT_COMMUTATOR, inverse: bool = False,
          direction: str = "fixed", reorder: str = REORDER, lanes: bool = False) -> list[tuple[str, str, int]]:
    """Build the configuration at *root* (csynth only if its RTL is missing or stale), run two frames back
    to back traced, and read the hops."""
    from waveflow.build.trace_steps import rtl_staleness

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    kw = dict(reorder=reorder, lanes=lanes, commutator=commutator, inverse=inverse, direction=direction)
    rtl.generate(root, length, n_frames=2, burst_gaps=[0], **kw)
    if not (root / f"{rtl.TOP}_proj").is_dir() or rtl_staleness(root, rtl.TOP) is not None:
        rtl.synth(root)
    rtl.run_xsi(root, trace=True)
    return read_task_hops(root)


def calibrate(root: Path, length: int, commutator: str = DEFAULT_COMMUTATOR, inverse: bool = False,
              direction: str = "fixed", platform_dir: Path | None = None, reuse: bool = False,
              reorder: str = REORDER, lanes: bool = False):
    """Measure one configuration in *root* and file its record on *platform_dir* (default: the packaged
    platform).  *reuse*: read the traced run already at *root* instead of running XSI.  Returns the records
    file it appended to."""
    platform_dir = Path(platform_dir or calib.default_platform())
    root = Path(root).resolve()
    t = time.time()
    if reuse and any((root / rtl.SYSTEM_DIR).glob("*/*_trace.vcd")):
        hops = read_task_hops(root)
    else:
        hops = trace(root, length, commutator, inverse, direction, reorder, lanes)
    fft = fft_of(length, commutator, inverse, direction, reorder, lanes)
    return calib.write_record(platform_dir, fft, hops, part=RFSOC4X2_PART, period_ns=RFSOC4X2_PERIOD_NS,
                              tool=TOOL, csynth=csynth_report(root), cost_seconds=round(time.time() - t))


@dataclass(kw_only=True)
class SsrFftCalibStep(BuildStep):
    """``ssr_fft_calib``: one ``SsrFft`` configuration measured at RTL and filed on a platform
    (:func:`calibrate`).  Fresh while *platform_dir* holds a record for the configuration -- a configuration
    is measured once; force the step to measure it again.  *work*: its build directory (short: csynth fails
    silently past the Windows path limit), relative to the root or absolute."""

    description = "SsrFft measured at RTL (csynth, a traced XSI run) and filed as a platform record."
    params: ClassVar[dict] = {}

    length: int
    work: Path
    commutator: str = DEFAULT_COMMUTATOR
    inverse: bool = False
    direction: str = "fixed"
    reorder: str = REORDER
    lanes: bool = False
    platform_dir: Path | None = None

    def _default_name(self) -> str:
        return "ssr_fft_calib"

    @property
    def produces(self) -> dict:  # type: ignore[override]
        return {f"{self.name}_record": None}

    def _platform(self) -> Path:
        return Path(self.platform_dir or calib.default_platform())

    def _fft(self):
        return fft_of(self.length, self.commutator, self.inverse, self.direction, self.reorder, self.lanes)

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        try:
            calib.task_latency(self._fft(), self._platform())
        except LookupError:
            return False
        return True

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        work = Path(self.work)
        root = work if work.is_absolute() else Path(config.root_dir) / work
        rec = calibrate(root, self.length, self.commutator, self.inverse, self.direction, self._platform(),
                        reorder=self.reorder, lanes=self.lanes)
        return {f"{self.name}_record": rec}


__all__ = ["REORDER", "SsrFftCalibStep", "calibrate", "csynth_report", "fft_of", "read_task_hops", "trace"]
