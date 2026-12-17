"""timeline.py -- activity traces as one self-contained, offline HTML page (``plans/activity_trace.md``
Stage 3).

The page carries the lanes of one or more :class:`~waveflow.utils.activity.ActivityTrace` s inline and a
small canvas script (``assets/timeline.js``, ``assets/timeline.css``); it loads nothing from the network.

In the page: lanes on one cycle axis, each pysim lane above its RTL twin in one colour.  Zoom with the
wheel (around the pointer), pan by dragging, Fit to see the whole run.  What a lane shows follows the
zoom: bars for whole messages, then a tick per word, then each message as a labelled box.  Hover a span
for its card -- the message's cycles, its words, whether it stalled, a phase's predicted, pysim and RTL
durations, and its twin's same occurrence beside it.  Shift-drag measures cycles between two points.
Filter lanes by name, kind or source.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

PALETTE = ["#4C78A8", "#E45756", "#F58518", "#54A24B", "#B279A2", "#9D755D", "#72B7B2", "#EECA3B"]


def _asset(name: str) -> str:
    return resources.files("waveflow.viz").joinpath("assets", name).read_text(encoding="utf-8")


def _script_safe(text: str) -> str:
    return text.replace("</", "<\\/")


def page_data(traces: Iterable, *, title: str = "", spec=None) -> dict[str, Any]:
    """What the page script reads.  Lanes are ordered by path in the order the traces first name them,
    each path's lanes in the traces' order (pysim, then RTL), one colour per path.  *spec*, ``(label,
    path, colour)`` per path, chooses and orders them instead."""
    traces = list(traces)
    if not traces:
        raise ValueError("no trace to draw")
    if spec is None:
        order: list[str] = []
        for tr in traces:
            order += [p for p in tr.lanes if p not in order]
        spec = [(p, p, PALETTE[i % len(PALETTE)]) for i, p in enumerate(order)]
    lanes = []
    for label, path, colour in spec:
        found = False
        for tr in traces:
            try:
                ln = tr.lane(path)
            except KeyError:
                continue
            found = True
            lanes.append({"label": label, "path": ln.path, "kind": ln.kind, "source": ln.source,
                          "colour": colour, "spans": [list(s) for s in ln.spans], "info": ln.info,
                          "beats": ln.beats})
        if not found:
            raise KeyError(f"no trace has a lane {path!r}")
    ends = [b for ln in lanes for _a, b in ln["spans"]] + [b for ln in lanes for b in (ln["beats"] or [])]
    starts = [a for ln in lanes for a, _b in ln["spans"]] + [b for ln in lanes for b in (ln["beats"] or [])]
    lo = min(starts, default=0.0)
    hi = max(ends, default=1.0)
    return {"title": title or "activity", "clock_hz": traces[0].clock_hz,
            "sources": sorted({tr.source for tr in traces}), "range": [min(lo, 0.0), hi + 1],
            "lanes": lanes}


def render_timeline(traces: Iterable, *, title: str = "", spec=None) -> str:
    """The page for *traces*, as a string."""
    data = page_data(traces, title=title, spec=spec)
    values = {"TITLE": html.escape(data["title"]), "CSS": _asset("timeline.css"),
              "DATA": _script_safe(json.dumps(data, separators=(",", ":"))),
              "APP": _script_safe(_asset("timeline.js"))}
    return re.sub(r"@@([A-Z_]+)@@", lambda m: values[m.group(1)], _TEMPLATE)


def write_timeline(traces: Iterable, path: str | Path, *, title: str = "", spec=None) -> Path:
    """Write the page for *traces* to *path*; returns the resolved path."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_timeline(traces, title=title, spec=spec), encoding="utf-8")
    return p.resolve()


def timeline_command(files: list[str], *, out: str | None = None, title: str = "") -> dict:
    """The ``waveflow timeline`` command: the activity files *files* (``*.activity.json``, written by
    :meth:`~waveflow.utils.activity.ActivityTrace.save` or the ``activity`` build step) drawn on one
    page at *out* (default: the first file's name with ``.html``)."""
    from waveflow.utils.activity import ActivityTrace

    if not files:
        raise ValueError("name at least one activity file")
    traces = [ActivityTrace.load(f) for f in files]
    first = Path(files[0])
    dest = Path(out) if out else first.with_name(first.name.removesuffix(".json") + ".html")
    written = write_timeline(traces, dest, title=title or first.stem)
    return {"written": str(written), "lanes": sum(len(t.lanes) for t in traces),
            "sources": [t.source for t in traces]}


_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="waveflow.viz.timeline">
<title>@@TITLE@@</title>
<style id="wf-css">@@CSS@@</style>
</head>
<body>
<header class="tl-bar">
  <h1 class="tl-title" id="tl-title">@@TITLE@@</h1>
  <div class="tl-tools">
    <input id="tl-filter" type="search" placeholder="Filter lanes" aria-label="Filter lanes">
    <span class="tl-group" id="tl-kinds" aria-label="Kinds"></span>
    <span class="tl-group" id="tl-sources" aria-label="Sources"></span>
    <button id="tl-fit" type="button" title="Fit the whole run (0)">Fit</button>
  </div>
</header>
<main class="tl-stage" id="tl-stage">
  <canvas id="tl-canvas" aria-label="Activity timeline"></canvas>
  <div class="tl-hint" id="tl-hint">Wheel to zoom, drag to pan, shift-drag to measure. Hover a span for details.</div>
</main>
<div class="tl-card" id="tl-card" hidden></div>
<script type="application/json" id="tl-data">@@DATA@@</script>
<script>@@APP@@</script>
</body>
</html>
"""
