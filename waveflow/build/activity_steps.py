"""activity_steps.py -- a system's activity, pysim beside RTL, as a build step (``plans/activity_trace.md``
Stage 2).

``add_activity_step(dag, xsi)`` adds ``<prefix>activity`` after a traced XSI run
(``add_system_steps(..., trace=True)``).  It runs the system in pysim with activity recorded, reads the
same lanes off the traced waveform -- every endpoint of every task of every kernel, framed into messages
as pysim logged them; every task's firings; every declared phase, pysim pairing and the RTL timing --
and writes:

* ``<work>/activity_pysim.json`` and ``<work>/activity_rtl.json`` (:class:`~waveflow.utils.activity.ActivityTrace`),
  the RTL aligned on the design's first input transfer;
* ``<work>/activity.svg``: each pysim lane above its RTL twin;
* ``<work>/activity.html``: the same, as the interactive timeline (:mod:`waveflow.viz.timeline`).

Nothing is named by hand: the lanes come from the kernel's own structure (its tasks' signatures and the
channels and ports codegen wired them to), the way :mod:`waveflow.build.phase_calib` reads a
calibration.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

from waveflow.build.build import BuildConfig
from waveflow.build.system_dag import _SystemStep


def _frame(beats, counts: list[int]) -> list[tuple] | None:
    """Beat cycles split into transfers of *counts* words: ``(index, first, last, nwords, False)``, or
    ``None`` when the totals differ (the two runs did not carry the same words)."""
    beats = [int(b) for b in beats]
    if sum(counts) != len(beats):
        return None
    rows, i = [], 0
    for k, n in enumerate(counts):
        if n > 0:
            rows.append((k, float(beats[i]), float(beats[i + n - 1]), int(n), False))
        i += n
    return rows


def kernel_rows(bound, kernel, spec, beat_cycles: dict | None = None) -> tuple[dict, dict, dict]:
    """The RTL side of every task of *kernel* (a :func:`~waveflow.build.composite_gen.composite_top_spec`
    *spec*, its trace manifest bound to the run as *bound*).  Returns ``(rows, unframed, firings)``:

    * ``rows`` -- ``{pysim endpoint name: [(index, first, last, nwords, stalled), ...]}``: each endpoint
      on an internal channel or a boundary AXI-Stream port, framed by the word counts pysim logged on it;
    * ``unframed`` -- ``{pysim endpoint name: beat cycles}`` for an endpoint whose word total differs
      from pysim's (the runs differ there: drawn, never joined);
    * ``firings`` -- ``{module path + ".firing": [(start, end), ...]}`` by ``component_firings``.

    An endpoint pysim recorded nothing on is skipped.  *beat_cycles*, a dict, is filled with each
    framed endpoint's beat cycles."""
    from waveflow.build.composite_gen import _kernel_task_of, kernel_tasks
    from waveflow.calib.phases import _is_output
    from waveflow.utils.activity import module_path

    chans = {c["id"]: c for c in bound.manifest["channels"]}
    ports = {p["id"]: p for p in bound.manifest["boundary"]}
    rows: dict = {}
    unframed: dict = {}
    firings: dict = {}
    beat_cycles = {} if beat_cycles is None else beat_cycles
    for sub, task in zip(kernel_tasks(kernel), spec.tasks):
        kt = _kernel_task_of(sub, kernel)
        phys = [p for attr in kt.signature for p in getattr(sub, attr).physical_endpoints()]
        for ep, arg in zip(phys, task.args):
            log = getattr(ep, "xfer_log", None)
            if log is None:
                continue
            if arg in chans:
                side = "write" if _is_output(ep) else "read"
                if chans[arg]["kind"] == "sob":
                    rows[ep.name] = [(k, float(a), float(r), 1, bool(held))
                                     for k, (a, r, held) in enumerate(bound.block_events(arg, side))]
                    continue
                beats = bound.fifo_beats(arg, side)
            elif arg in ports and ports[arg]["kind"] in ("axis_in", "axis_out"):
                sig = ports[arg]["signals"]
                beats = bound._handshakes(sig["tvalid"], sig["tready"])
            else:
                continue                      # an m_axi or bram port: not a message stream
            framed = _frame(beats, [int(r[3]) for r in log])
            if framed is None:
                unframed[ep.name] = np.asarray(beats)
            else:
                rows[ep.name] = framed
                beat_cycles[ep.name] = [int(b) for b in beats]
        if task.call:
            continue                          # a block call's tasks are a level down: no ap_done here
        try:
            fs = bound.component_firings(task.inst_name)
        except (KeyError, ValueError):
            continue                          # no observable input, or no ap_done pin bound
        firings[module_path(sub) + ".firing"] = [(float(f.start), float(f.end)) for f in fs]
    return rows, unframed, firings


def system_activity(sysm, vcd: Path, spec) -> tuple[Any, Any]:
    """Run *sysm* (un-run) in pysim with activity recorded, read the traced RTL run *vcd* of *spec* (the
    system top's :class:`~waveflow.build.system_top.SystemTopSpec`), and return ``(pysim, rtl)``
    :class:`~waveflow.utils.activity.ActivityTrace` s, the RTL aligned to pysim."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.build.hwcodegen import LoweringError
    from waveflow.calib.phases import rtl_xfers, stream_ports
    from waveflow.utils.activity import ActivityTrace, Lane, _runs, endpoint_path
    from waveflow.utils.trace import load_trace

    sysm.sim.record_activity()
    sysm.run()
    pysim = ActivityTrace.from_sim(sysm.sim)
    modules = [o for o in sysm.sim._sim_objs if hasattr(o, "endpoints")]
    rows: dict = {}
    unframed: dict = {}
    firings: dict = {}
    beats: dict = {}
    for k in spec.kernels:
        if k.hw is None:
            continue
        scope = spec.kernel_scope(k)
        width = max((int(p.width) for p in k.ports if getattr(p, "width", None)), default=64)
        try:
            top = composite_top_spec(k.hw, width=width)
            bound = load_trace(top.trace_manifest(), vcd, scope=scope)
        except LoweringError:
            # Not a free-running top (a host-launched kernel): its own stream ports, as cosim names them.
            rows.update(rtl_xfers(vcd, k.hw, scope, ports=stream_ports(k.hw), beats=beats))
            continue
        r, u, f = kernel_rows(bound, k.hw, top, beats)
        rows.update(r)
        unframed.update(u)
        firings.update(f)
    rtl = ActivityTrace.from_rtl_rows(modules, rows, clock_hz=pysim.clock_hz, firings=firings,
                                      beats=beats)
    by_name = {ep.name: ep for m in modules for ep in m.endpoints.values()}
    for name, cycles in unframed.items():
        rtl.add(Lane(endpoint_path(by_name[name]), "transfer", "rtl", _runs(cycles),
                     [{"unframed": True}], [int(c) for c in cycles]))
    return pysim, rtl.aligned_to(pysim)


def render_pair(pysim, rtl, out: Path, title: str = "") -> Path:
    """``out`` (SVG): each lane both traces have, pysim above RTL, the whole run in bands."""
    import matplotlib

    matplotlib.use("svg")
    matplotlib.rcParams["svg.hashsalt"] = "waveflow-activity"
    import matplotlib.pyplot as plt

    from waveflow.utils.activity import pair_lanes
    from waveflow.utils.timing import ActivityDiagram

    lanes = pair_lanes(pysim, rtl)
    if not lanes:
        raise ValueError("the pysim and RTL traces share no lane")
    hi = max((int(ev.max()) for _l, ev, _c in lanes if len(ev)), default=0) + 10
    fig, _ax, _ = ActivityDiagram(lanes).plot(
        mode="band", trange=(0, hi), title=title or "activity: pysim above RTL",
        fig_height=0.42 * len(lanes) + 1.2)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    return out


@dataclass(kw_only=True)
class ActivityStep(_SystemStep):
    """``<prefix>activity``: :func:`system_activity` on the system's traced XSI run.  Consumes the run's
    comparison (``compare``), so the two runs carried the same data before their timing is set side by
    side; produces the two traces and the paired figure."""

    description = "pysim and RTL activity of the system, lane for lane: two traces and a figure."
    step_name: ClassVar[str] = "activity"
    rtl: Any

    @property
    def consumes(self) -> list:  # type: ignore[override]
        return [self.a("report"), self.a("compare")]

    @property
    def produces(self) -> dict:  # type: ignore[override]
        return {self.a("activity_pysim"): self.work / "activity_pysim.json",
                self.a("activity_rtl"): self.work / "activity_rtl.json",
                self.a("activity_svg"): self.work / "activity.svg",
                self.a("activity_html"): self.work / "activity.html"}

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        work = self.work_dir(config)
        vcd = work / f"{self.rtl.spec.top}_trace.vcd"
        if not vcd.is_file():
            raise RuntimeError(f"{self.name}: no traced run at {vcd} -- add the system steps with "
                               f"trace=True")
        pysim, rtl = system_activity(self.sysm.fresh(), vcd, self.rtl.spec)
        out = {self.a("activity_pysim"): pysim.save(work / "activity_pysim.json"),
               self.a("activity_rtl"): rtl.save(work / "activity_rtl.json")}
        out[self.a("activity_svg")] = render_pair(pysim, rtl, work / "activity.svg",
                                                   title=f"{self.rtl.spec.top}: pysim above RTL")
        from waveflow.viz.timeline import write_timeline

        out[self.a("activity_html")] = write_timeline([pysim, rtl], work / "activity.html",
                                                      title=f"{self.rtl.spec.top}: pysim and RTL")
        return out


def add_activity_step(dag, xsi) -> ActivityStep:
    """Add ``<prefix>activity`` after *xsi*, the system's ``system_xsi`` step (what
    :func:`~waveflow.build.system_dag.add_system_steps` returns), which must trace its run."""
    if not getattr(xsi, "trace", False):
        raise ValueError("the activity step reads a traced run: add the system steps with trace=True")
    step = ActivityStep(sysm=xsi.sysm, work=xsi.work, prefix=xsi.prefix, rtl=xsi.rtl)
    dag.add(step)
    return step
