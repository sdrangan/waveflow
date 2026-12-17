"""activity.py -- what each part of a design was doing, cycle by cycle, from pysim or from RTL.

An :class:`ActivityTrace` is a set of **lanes** on one cycle axis, each named by a unique hierarchical
path (``top.fir.s_in``).  There are only two kinds of lane, and both are defined by the framework so
that a pysim lane and an RTL lane of the same name measure the same thing:

* ``"transfer"`` -- the transfers on one endpoint (pysim: its transfer log, a span per message from its
  first beat to its last; RTL: the cycles its handshake fired, a span per run of consecutive beats).
* ``"firing"`` -- the firings of one leaf kernel, by the one rule :func:`firing_windows` applies to
  both: a firing starts at its first input transfer after the previous firing ended, and ends where
  the firing completes (pysim: ``run_iter`` returns; RTL: the task's ``ap_done``).

* ``"phase"`` -- a declared timed phase's spans (:class:`~waveflow.hw.timed_phase.TimedPhase`), each
  between two endpoint events, as the phase already records them: no second log.  pysim only for now;
  at RTL a span is the same two events, which the calibration flow joins on ``(endpoint, index)``.

A model author annotates nothing beyond what a timed phase already declares.  There is deliberately no way to log an arbitrary "busy" span from a
body: a span that only Python defines has nothing at RTL to be checked against, and a figure that
mixes the two would show a model's opinion as if it were a measurement.

Record a pysim run with :meth:`~waveflow.simulation.simulation.Simulation.record_activity` before it
runs, then :meth:`ActivityTrace.from_sim`.  Read an RTL run with :meth:`ActivityTrace.from_bound_trace`.
Draw either with :meth:`ActivityTrace.lanes_for` and :class:`~waveflow.utils.timing.ActivityDiagram`
(``plans/activity_trace.md``).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

KINDS = ("transfer", "firing", "phase")
SOURCES = ("pysim", "rtl")
FORMAT_VERSION = 1


def firing_windows(arrivals, ends, step: float = 1.0) -> list[tuple[float, float]]:
    """The window of each firing, by the rule pysim and RTL share: a firing starts at its own first
    input transfer and ends where it completes; a firing with no input transfer of its own (its input
    was already taken) starts *step* after the previous one ended (the first: at 0).

    Which transfers are a firing's own is the only thing the two sources find out differently.
    *arrivals* is either

    * a flat list of input-transfer times (RTL): a transfer belongs to the first firing that ends at
      or after it, which is exact at RTL because a cycle always separates a task's ``ap_done`` from
      its next firing's first read -- this is
      :meth:`~waveflow.utils.trace.BoundTrace.component_firings`; or
    * one list per firing (pysim): the transfers each ``run_iter`` call made, known exactly.  In
      pysim the next firing can read in the very instant the previous one returned, so attribution
      by time would hand that read to the wrong firing."""
    ends = [float(e) for e in np.asarray(ends, dtype=float)]
    if len(arrivals) == len(ends) and all(np.ndim(a) == 1 for a in arrivals) and arrivals \
            and not np.isscalar(arrivals[0]):
        groups = [np.asarray(a, dtype=float) for a in arrivals]
    else:
        arr = np.unique(np.asarray(arrivals, dtype=float))
        groups, prev = [], -np.inf
        for end in ends:
            groups.append(arr[(arr > prev) & (arr <= end)])
            prev = end
    out: list[tuple[float, float]] = []
    prev = -float(step)
    for g, end in zip(groups, ends):
        start = float(g.min()) if len(g) else min(prev + step, end)
        out.append((start, end))
        prev = end
    return out


def module_path(obj) -> str:
    """The instance path of a module: its own name after each parent's, from the root
    (``top.dev1.fft``).  Two instances of one class under different parents get different paths, which
    the bare ``name`` does not guarantee."""
    names = []
    seen = set()
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        names.append(str(obj.name))
        obj = getattr(obj, "parent", None)
    return ".".join(reversed(names))


def endpoint_path(ep) -> str:
    """An endpoint's path: its module's path, then the endpoint's name with the module's own name
    prefix dropped (``dut_s_in`` on ``top.dut`` is ``top.dut.s_in``).  An endpoint no module owns (a
    testbench's bare driver) is its own name."""
    comp = getattr(ep, "comp", None)
    name = str(ep.name)
    if comp is None:
        return name
    prefix = f"{comp.name}_"
    short = name[len(prefix):] if name.startswith(prefix) and len(name) > len(prefix) else name
    return f"{module_path(comp)}.{short}"


def _runs(cycles: np.ndarray) -> list[tuple[float, float]]:
    """Consecutive cycles collapsed into inclusive ``(first, last)`` spans."""
    c = np.unique(np.asarray(cycles, dtype=np.int64))
    if not len(c):
        return []
    breaks = np.nonzero(np.diff(c) > 1)[0]
    starts = np.concatenate(([c[0]], c[breaks + 1]))
    ends = np.concatenate((c[breaks], [c[-1]]))
    return [(float(s), float(e)) for s, e in zip(starts, ends)]


@dataclass
class Lane:
    """One lane: its path, its kind, where it was measured, and its spans in cycles (inclusive
    ``(first, last)``).  ``info`` holds one dict per span (a transfer's ``index``, ``nwords``,
    ``stalled``), or is empty."""

    path: str
    kind: str
    source: str
    spans: list[tuple[float, float]] = field(default_factory=list)
    info: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"lane {self.path!r}: kind must be one of {KINDS}, got {self.kind!r}")
        if self.source not in SOURCES:
            raise ValueError(f"lane {self.path!r}: source must be one of {SOURCES}, got {self.source!r}")
        self.spans = [(float(a), float(b)) for a, b in self.spans]

    def cycles(self) -> np.ndarray:
        """Every whole cycle a span covers, sorted: the event list
        :class:`~waveflow.utils.timing.ActivityDiagram` draws.  A pysim transfer becomes one beat a
        cycle from its first to its last, which is what a transfer without stalls looks like at RTL."""
        parts = [np.arange(int(np.floor(a)), int(np.floor(b)) + 1) for a, b in self.spans]
        return np.unique(np.concatenate(parts)) if parts else np.zeros(0, dtype=int)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"path": self.path, "kind": self.kind, "source": self.source,
                             "spans": [list(s) for s in self.spans]}
        if self.info:
            d["info"] = self.info
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Lane":
        return cls(path=d["path"], kind=d["kind"], source=d["source"],
                   spans=[tuple(s) for s in d["spans"]], info=list(d.get("info", [])))


@dataclass
class ActivityTrace:
    """A run's lanes on one cycle axis (``clock_hz``), from one source (pysim or RTL)."""

    source: str
    clock_hz: float
    lanes: dict[str, Lane] = field(default_factory=dict)

    # -- lookup ------------------------------------------------------------------------------------
    @property
    def paths(self) -> list[str]:
        return list(self.lanes)

    def lane(self, path: str) -> Lane:
        """The lane at *path*, or the one lane whose path ends with ``.<path>`` (so ``fir.s_in`` finds
        ``top.fir.s_in``).  An ambiguous or missing suffix raises, naming what there is."""
        if path in self.lanes:
            return self.lanes[path]
        hits = [p for p in self.lanes if p.endswith("." + path)]
        if len(hits) == 1:
            return self.lanes[hits[0]]
        what = "is ambiguous: it matches " + repr(hits) if hits else "names no lane"
        raise KeyError(f"{path!r} {what}; the {self.source} trace has {self.paths}")

    def add(self, lane: Lane) -> None:
        if lane.path in self.lanes:
            raise ValueError(f"two lanes share the path {lane.path!r}: name the instances apart "
                             f"(a module's path is its name after its parents')")
        if lane.source != self.source:
            raise ValueError(f"lane {lane.path!r} is from {lane.source}, the trace from {self.source}")
        self.lanes[lane.path] = lane

    def shifted(self, cycles: float) -> "ActivityTrace":
        """The same trace with every span moved by *cycles*: to line an RTL run (which starts after
        reset) up with a pysim run (which starts at 0)."""
        out = ActivityTrace(self.source, self.clock_hz)
        for ln in self.lanes.values():
            out.add(Lane(ln.path, ln.kind, ln.source,
                         [(a + cycles, b + cycles) for a, b in ln.spans], list(ln.info)))
        return out

    def lanes_for(self, spec: Iterable[tuple[str, str, str]] | None = None) -> list[tuple]:
        """``(label, event_cycles, colour)`` triples for :class:`~waveflow.utils.timing.ActivityDiagram`.
        *spec* is ``(label, path, colour)`` per lane, in drawing order; ``None`` draws every lane, in
        the trace's order, labelled by path, in the categorical palette."""
        if spec is None:
            pal = ["#4C78A8", "#E45756", "#F58518", "#54A24B", "#B279A2", "#9D755D", "#72B7B2"]
            spec = [(p, p, pal[i % len(pal)]) for i, p in enumerate(self.lanes)]
        return [(label, self.lane(path).cycles(), colour) for label, path, colour in spec]

    # -- file --------------------------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"format": "waveflow-activity", "version": FORMAT_VERSION, "source": self.source,
                "clock_hz": self.clock_hz, "lanes": [ln.to_dict() for ln in self.lanes.values()]}

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=1) + "\n", encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, d: dict) -> "ActivityTrace":
        if d.get("format") != "waveflow-activity" or d.get("version") != FORMAT_VERSION:
            raise ValueError(f"not a waveflow-activity v{FORMAT_VERSION} file: "
                             f"format={d.get('format')!r}, version={d.get('version')!r}")
        tr = cls(d["source"], float(d["clock_hz"]))
        for ld in d["lanes"]:
            tr.add(Lane.from_dict(ld))
        return tr

    @classmethod
    def load(cls, path: str | Path) -> "ActivityTrace":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    # -- from a pysim run --------------------------------------------------------------------------
    @classmethod
    def from_sim(cls, sim, clock_hz: float | None = None) -> "ActivityTrace":
        """The lanes a recorded pysim run kept (:meth:`Simulation.record_activity`).

        Times become cycles of *clock_hz*; ``None`` takes the clock of the first kernel that has one
        (each module's ``clk``), and refuses if kernels disagree -- name the clock then."""
        from waveflow.hw.hw_freerun import FreeRunMod
        
        if not getattr(sim, "_activity_on", False):
            raise RuntimeError("this simulation recorded no activity: call sim.record_activity() "
                               "before it runs")
        objs = list(sim._sim_objs)
        kernels = [o for o in objs if isinstance(o, FreeRunMod) and o._firing_ends is not None]
        if clock_hz is None:
            freqs = {float(o.clk.freq) for o in kernels if getattr(o, "clk", None) is not None}
            if len(freqs) > 1:
                raise ValueError(f"the kernels run on {sorted(freqs)} Hz: pass clock_hz to choose "
                                 f"the axis")
            if not freqs:
                raise ValueError("no kernel has a clk: pass clock_hz")
            clock_hz = freqs.pop()
        tr = cls("pysim", float(clock_hz))

        def cyc(t: float) -> float:
            return round(float(t) * tr.clock_hz, 9)

        lanes: list[Lane] = []
        for o in objs:
            log = getattr(o, "xfer_log", None)
            if log is None or not hasattr(o, "comp"):
                continue
            lanes.append(Lane(endpoint_path(o), "transfer", "pysim",
                              [(cyc(f), cyc(l)) for _i, f, l, _n, _s in log],
                              [{"index": int(i), "nwords": int(n), "stalled": bool(s)}
                               for i, _f, _l, n, s in log]))
        for o in objs:
            for ph in (getattr(o, "timing_phases", None) or {}).values():
                by_span: dict[str, list] = {}
                for r in ph.records:
                    if r.end is not None:
                        by_span.setdefault(r.span, []).append(r)
                for span, recs in by_span.items():
                    lanes.append(Lane(f"{module_path(o)}.{ph.name}.{span}", "phase", "pysim",
                                      [(cyc(r.start[3]), cyc(r.end[3])) for r in recs],
                                      [{"occurrence": r.occurrence, "features": _plain(r.features),
                                        "predicted": float(r.predicted), "actual": float(r.actual),
                                        "stalled": bool(r.stalled)} for r in recs]))
        for k in kernels:
            # each firing's own input transfers: those its run_iter logged (the log lengths at each
            # firing's end, kept by the loop)
            groups, before = [], {}
            for _t, sizes in k._firing_ends:
                own = []
                for key, n in sizes.items():
                    log = k.endpoints[key].xfer_log
                    own += [cyc(rec[1]) for rec in log[before.get(key, 0):n]]
                    before[key] = n
                groups.append(own)
            ends = [cyc(t) for t, _sizes in k._firing_ends]
            lanes.append(Lane(module_path(k) + ".firing", "firing", "pysim",
                              firing_windows(groups, ends, step=1.0)))
        _add_unique(tr, lanes)
        return tr

    # -- from an RTL run ---------------------------------------------------------------------------
    @classmethod
    def from_bound_trace(cls, bt, *, transfers: dict | None = None, firings: dict | None = None,
                         clock_hz: float | None = None) -> "ActivityTrace":
        """Lanes read off a traced RTL run (:func:`~waveflow.utils.trace.load_trace`).

        Name each lane by the path its pysim twin has, so the two traces line up:

        * *transfers* -- ``{path: source}``, a source as
          :meth:`~waveflow.utils.timing.ActivityDiagram.from_trace` takes it:
          ``("port", port_id, valid, ready)`` or ``("chan", channel_id, "write" | "read")``;
        * *firings* -- ``{path: task_inst}``: the task's firings by
          :meth:`~waveflow.utils.trace.BoundTrace.component_firings` (a path ending ``.firing``).

        *clock_hz* is recorded for the file; the axis is the waveform's clock cycles either way."""
        tr = cls("rtl", float(clock_hz) if clock_hz else 0.0)
        lanes = []
        for path, source in (transfers or {}).items():
            lanes.append(Lane(path, "transfer", "rtl", _runs(trace_events(bt, source, path))))
        for path, inst in (firings or {}).items():
            lanes.append(Lane(path, "firing", "rtl",
                              [(float(f.start), float(f.end)) for f in bt.component_firings(inst)]))
        _add_unique(tr, lanes)
        return tr


def _plain(d: dict) -> dict:
    """A dict of numpy scalars as plain Python, so it writes as JSON."""
    return {str(k): (v.item() if hasattr(v, "item") else v) for k, v in d.items()}


def _add_unique(tr: ActivityTrace, lanes: list[Lane]) -> None:
    seen: dict[str, int] = {}
    for ln in lanes:
        seen[ln.path] = seen.get(ln.path, 0) + 1
    dup = sorted(p for p, n in seen.items() if n > 1)
    if dup:
        raise ValueError(f"lanes share a path: {dup}.  Two instances have the same name under the "
                         f"same parent (or two root modules share a name): name them apart")
    for ln in lanes:
        tr.add(ln)


def trace_events(bt, source: tuple, label: str = "") -> np.ndarray:
    """The cycles a traced port or channel end handed over a word (its handshake fired):
    ``("port", port_id, valid, ready)`` or ``("chan", channel_id, "write" | "read")``."""
    kind = source[0]
    hs = bt._handshakes
    if kind == "port":
        _, pid, valid, ready = source
        sig = bt.port(pid)["signals"]
        return hs(sig[valid], sig[ready])
    if kind == "chan":
        _, cid, side = source
        c = {c["id"]: c for c in bt.manifest["channels"]}[cid]
        if side == "write":
            return hs(c["write"]["write"], c["write"]["full_n"])
        if side == "read":
            return hs(c["read"]["empty_n"], c["read"]["read"])
        raise ValueError(f"lane {label!r}: channel side must be 'write' or 'read', got {side!r}")
    raise ValueError(f"lane {label!r}: source kind must be 'port' or 'chan', got {kind!r}")
