"""render.py -- a :class:`~waveflow.viz.graph.Graph` as one self-contained, offline HTML page.

``plans/block_diagram.md`` §6.  The page carries everything it needs inline: the graph, the view of
every level (precomputed here by :func:`~waveflow.viz.graph.view`, so the tested projection is the one
drawn), the registry's descriptions and styles for the kinds in use, the page's script and style
(``assets/diagram.js``, ``assets/diagram.css``) and the ELK layout engine (``assets/elk.bundled.js``,
EPL-2.0, see ``assets/ELK_NOTICE.md``).  It loads nothing from the network.

In the page: one level at a time, laid out by ELK (layered, ports on fixed sides, orthogonal wires);
double-click a block with insides to open it, the breadcrumb (or Escape) to go back; a toggle per role;
hover a block or a wire for its card, click to pin it; search by name; export the level as SVG.
"""

from __future__ import annotations

import html
import json
import re
from importlib import resources
from pathlib import Path
from typing import Any

from waveflow.viz.graph import Graph, view
from waveflow.viz.kinds import edge_kinds, node_kinds

ELK_VERSION = "0.12.2"

ROLE_LABELS = {"dut": "DUT", "testbench": "Testbench", "environment": "Environment",
               "software": "Software", "other": "Other"}


def _asset(name: str) -> str:
    return resources.files("waveflow.viz").joinpath("assets", name).read_text(encoding="utf-8")


def _script_safe(text: str) -> str:
    """*text* safe inside a ``<script>`` element (no early ``</script>``)."""
    return text.replace("</", "<\\/")


def page_data(graph: Graph) -> dict[str, Any]:
    """What the page script reads: the graph, every level's view, and the kinds in use."""
    views: dict[str, Any] = {}
    for n in graph.nodes():
        if not n.children:
            continue
        v = view(graph, n.id)
        views[n.id] = [{"edge": ve.edge.id,
                        "src": {"child": ve.src.child, "port": ve.src.port, "port_id": ve.src.port_id},
                        "dst": {"child": ve.dst.child, "port": ve.dst.port, "port_id": ve.dst.port_id}}
                       for ve in v.edges]
    used_nodes = {n.kind for n in graph.nodes()}
    used_edges = {e.kind for _, e in graph.edges()} | {p.kind for _, e in graph.edges() for p in e.parts}
    kinds = {
        "node": {k.name: {"description": k.description, "style": k.style, "role": k.role}
                 for k in node_kinds() if k.name in used_nodes},
        "edge": {k.name: {"description": k.description, "style": k.style, "hub": k.hub}
                 for k in edge_kinds() if k.name in used_edges | used_nodes},
    }
    return {"graph": graph.to_dict(), "views": views, "kinds": kinds, "roles": ROLE_LABELS}


def render_html(graph: Graph, *, title: str | None = None, elk_src: str | None = None) -> str:
    """The page for *graph*, as a string.

    The page is self-contained unless *elk_src* is given: then it loads the layout engine from that URL
    (relative to the page, e.g. ``../../assets/diagram/elk.bundled.js``) instead of carrying its 1.6 MB,
    so many pages published together share one copy (:func:`write_elk`)."""
    title = title or graph.title or graph.root.name
    data = json.dumps(page_data(graph), separators=(",", ":"))
    # One pass of token replacement, not str.format (the style, the script and ELK are full of
    # braces), and not one replace per token (a later token's text inside an earlier value would be
    # substituted too).
    values = {"TITLE": html.escape(title), "ELK_VERSION": ELK_VERSION, "CSS": _asset("diagram.css"),
              "DATA": _script_safe(data), "APP": _script_safe(_asset("diagram.js")),
              "ELK": (f'<script src="{html.escape(elk_src)}"></script>' if elk_src
                      else "<script>" + _script_safe(_asset("elk.bundled.js")) + "</script>")}
    return re.sub(r"@@([A-Z_]+)@@", lambda m: values[m.group(1)], _TEMPLATE)


def write_html(graph: Graph, path: str | Path, *, title: str | None = None,
               elk_src: str | None = None) -> Path:
    """Write *graph*'s page to *path*; returns the resolved path."""
    p = Path(path)
    p.write_text(render_html(graph, title=title, elk_src=elk_src), encoding="utf-8")
    return p.resolve()


def write_elk(folder: str | Path) -> Path:
    """Write the layout engine and its licence files into *folder*, for pages rendered with
    ``elk_src`` pointing there; returns the script's path."""
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    for name in ("elk.bundled.js", "ELK_LICENSE.md", "ELK_NOTICE.md"):
        (d / name).write_text(_asset(name), encoding="utf-8")
    return d / "elk.bundled.js"


_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="waveflow.viz">
<title>@@TITLE@@</title>
<style id="wf-css">@@CSS@@</style>
</head>
<body>
<header class="wf-bar">
  <nav class="wf-crumbs" id="wf-crumbs" aria-label="Level"></nav>
  <div class="wf-tools">
    <input id="wf-search" type="search" placeholder="Find a block" list="wf-names" aria-label="Find a block">
    <datalist id="wf-names"></datalist>
    <button id="wf-fit" type="button" title="Fit to window">Fit</button>
    <button id="wf-svg" type="button" title="Download this level as SVG">SVG</button>
  </div>
</header>
<aside class="wf-legend" id="wf-legend" aria-label="Legend"></aside>
<main class="wf-stage" id="wf-stage">
  <svg id="wf-svg-root" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Block diagram"></svg>
  <div class="wf-hint" id="wf-hint">Double-click a block with insides to open it. Hover for details; click to pin.</div>
  <div class="wf-error" id="wf-error" hidden></div>
</main>
<div class="wf-card" id="wf-card" hidden></div>
<script type="application/json" id="wf-data">@@DATA@@</script>
<!-- elkjs @@ELK_VERSION@@ (Eclipse Layout Kernel), Copyright (c) Kiel University and others.
     Distributed under the Eclipse Public License 2.0 (https://www.eclipse.org/legal/epl-2.0/),
     unmodified; source: https://github.com/kieler/elkjs/tree/@@ELK_VERSION@@.
     It is not covered by the Waveflow Research License, which applies to the rest of this page. -->
@@ELK@@
<script>@@APP@@</script>
</body>
</html>
"""
