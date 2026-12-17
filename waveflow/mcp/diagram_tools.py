"""diagram_tools.py -- the block-diagram tools of the MCP server (plans/block_diagram.md, phase 3).

``waveflow_diagram`` draws a sketch (an architecture written as YAML, before any code) or a built
design as an HTML page; ``waveflow_diagram_kinds`` lists the names a sketch may use.  The guide page is
``docs/guide/ai_tooling/diagrams.md``.
"""

from __future__ import annotations

from typing import Any

SKETCH_FORMAT = """\
A sketch is YAML (or JSON) with the sections title, dut, testbench, environment, software, links.
  dut: {name?, devices: {dev: {blocks: {...}, links?: [...]}}, blocks?: {...}, memories?: [names],
        crossbar?: name or [names], links?: [...]}
  testbench / environment / software: {name: block}   (the section gives the role)
A block is a library class or a kind name ("SsrFft", "kernel"), or a mapping
  {lib: <library class> | kind: <node kind>, note?, role?, children?: {...}, links?: [...], <param>: value,
   estimate?: {lut?, ff?, dsp?, bram?, uram?: whole numbers, from: measured | model | guess, basis: "how"}}
An estimate (on a leaf) prices a block no record prices, shown as AGENT_ESTIMATE, the agent's numbers.
A link is "a -> b : label" or {from, to, kind?, label?}.  Name a block by its name, or by enough of its
path to be unique (dev1/rfdc); "a.port" names a port.  A label that is an edge kind (axi_mm, rf_samples,
irq, credit, ...) sets the link's kind; any other label is the message type a stream carries.  A link to
a crossbar with no label is a crossbar link.  Unknown names are errors naming the closest; a kernel on a
link that is not a stream is a warning (put an adaptor between)."""


def waveflow_diagram(sketch: str | None = None, target: str | None = None,
                     out: str | None = None, against: str | None = None,
                     platform: str | None = None, price: bool | None = None) -> dict[str, Any]:
    """Draw *sketch* (YAML / JSON text, or a path to a sketch file) or *target* (``module:factory``,
    ``file.py:factory``, a sketch file or a saved graph) as an HTML page at *out*; with *against* (a
    sketch's text or file), compare the drawing with that proposal.

    *price* puts resources in the hover cards.  Left out, a sketch is drawn without them (early in a
    design they are mostly unpriced, so they wait until the user asks) and a built target with them."""
    from waveflow.viz.target import SKETCH_SUFFIXES, diagram_command

    if (sketch is None) == (target is None):
        raise ValueError("give exactly one of sketch (its YAML text or file) and target")
    if sketch is not None and "\n" not in sketch and sketch.strip().lower().endswith(SKETCH_SUFFIXES):
        target, sketch = sketch.strip(), None
    if price is None:
        price = not (sketch is not None or (target or "").strip().lower().endswith(SKETCH_SUFFIXES))
    result = diagram_command(target, out=out, sketch=sketch, against=against, platform=platform,
                             price=price)
    if "error" in result:
        problems = result.get("problems") or []
        raise ValueError("\n".join([result["error"]] + [f"- {p}" for p in problems]))
    reply = {
        "written": result["written"],
        "outline": result["outline"],
        "warnings": result["warnings"],
        "unregistered": result["unregistered"],
        "next": ("Open the page in a browser, or in a claude.ai chat publish it as an artifact. "
                 "Fix any warning in the sketch, or say why it stands."),
    }
    if result.get("resources"):
        reply["resources"] = result["resources"]
    if "diff" in result:
        reply["diff"] = {k: result["diff"][k] for k in ("exact", "counts", "summary")}
    return reply


def waveflow_diagram_kinds() -> dict[str, Any]:
    """What a sketch may name: node kinds (with their library classes), edge kinds, and the format."""
    from waveflow.viz.kinds import _class_keys, edge_kinds, node_kinds

    nodes = []
    for k in node_kinds():
        if k.fallback:
            continue
        entry: dict[str, Any] = {"name": k.name, "description": k.description}
        if k.role:
            entry["role"] = k.role
        if k.library:
            entry["library"] = sorted(key.rsplit(".", 1)[-1] for key in _class_keys(k.match))
        nodes.append(entry)
    edges = [{"name": k.name, "description": k.description, **({"hub": True} if k.hub else {})}
             for k in edge_kinds() if not k.fallback]
    return {"format": SKETCH_FORMAT, "node_kinds": nodes, "edge_kinds": edges}


def waveflow_timeline(files: list[str], out: str | None = None, title: str | None = None) -> dict[str, Any]:
    """Draw the activity files *files* (pysim and / or RTL, ``ActivityTrace.save`` or the ``activity``
    build step) on one interactive HTML page at *out*."""
    from waveflow.viz.timeline import timeline_command

    if isinstance(files, str):
        files = [files]
    result = timeline_command(list(files), out=out, title=title or "")
    result["next"] = ("Open the page in a browser, or in a claude.ai chat publish it as an artifact. "
                      "Each pysim lane sits above its RTL twin; hover a span to compare them.")
    return result
