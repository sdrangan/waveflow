"""waveflow.viz.gallery -- the block diagrams of a set of designs, drawn into a documentation tree.

A gallery spec (YAML) names, for each page folder, what to draw: a target as ``waveflow diagram`` takes
it (``module.path:name``, called with the entry's ``args``), or ``none`` with the reason there is no
diagram.  Each drawn page is ``<folder>/<page>/diagram.html``, priced on the default platform.  An entry
may also name a ``sketch`` (a sketch file, relative to the working directory): it is drawn, unpriced, to
``<folder>/<page>/sketch.html``, the architecture as proposed beside the one built.  All the pages load one copy of the layout engine (``elk:``, relative to a page; written by :func:`build` next to
the spec's ``elk_dir``).  The drawing is deterministic, so a test can redraw every page and compare.

The repository's gallery is ``docs/examples/diagrams.yaml``; redraw it with::

    python -m waveflow.viz.gallery docs/examples/diagrams.yaml
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Entry:
    """One page of a gallery: what to draw, or why there is nothing to draw."""

    page: str
    target: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    none: str | None = None
    sketch: str | None = None


@dataclass
class Spec:
    """A gallery spec, read from its YAML file."""

    path: Path
    elk: str
    elk_dir: Path
    entries: list[Entry]

    @property
    def folder(self) -> Path:
        return self.path.parent

    def page_dir(self, e: Entry) -> Path:
        return self.folder / e.page


def load_spec(path: str | Path) -> Spec:
    import yaml

    p = Path(path).resolve()
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    entries = []
    for page, v in (data.get("pages") or {}).items():
        v = v or {}
        e = Entry(page=page, target=v.get("target"), args=dict(v.get("args") or {}), none=v.get("none"),
                  sketch=v.get("sketch"))
        if (e.target is None) == (e.none is None):
            raise ValueError(f"{p}: page {page!r} needs exactly one of 'target' and 'none'")
        entries.append(e)
    return Spec(path=p, elk=data["elk"], elk_dir=(p.parent / data["elk_dir"]).resolve(), entries=entries)


def _title(spec: Spec, e: Entry) -> str | None:
    """The page's own title, from the ``title:`` of its ``index.md`` front matter, if it has one."""
    idx = spec.page_dir(e) / "index.md"
    if not idx.exists():
        return None
    lines = idx.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ln.startswith("title:"):
            return ln.split(":", 1)[1].strip().strip("\"'")
    return None


def _reset_default_names() -> None:
    """Start every class's default-name counter at 0 (``NamedObject``: ``vec_source0``), so a page is
    the same whatever was built before it in the process."""
    from waveflow.named import NamedObject

    todo = [NamedObject]
    while todo:
        cls = todo.pop()
        if "_instance_count" in cls.__dict__:
            cls._instance_count = 0
        todo.extend(cls.__subclasses__())


def graph_for(e: Entry) -> Any:
    """The priced graph of *e*'s target."""
    _reset_default_names()
    from waveflow.viz.extract import to_graph
    from waveflow.viz.pricing import DEFAULT_PLATFORM, price_graph
    from waveflow.viz.target import _call, load_target

    where, name = e.target.rsplit(":", 1)  # type: ignore[union-attr]
    if e.args:
        import importlib

        obj = importlib.import_module(where)
        for part in name.split("."):
            obj = getattr(obj, part)
        built = obj(**e.args)
    else:
        built = load_target(e.target)  # type: ignore[arg-type]
    g = to_graph(built)
    price_graph(g, DEFAULT_PLATFORM)
    return g


def render_page(spec: Spec, e: Entry) -> tuple[str, list[str]]:
    """*e*'s page and the graph's warnings."""
    from waveflow.viz.render import render_html

    g = graph_for(e)
    return render_html(g, title=_title(spec, e), elk_src=spec.elk), list(g.warnings)


def render_sketch(spec: Spec, e: Entry) -> str:
    """*e*'s sketch page: the sketch as drawn, unpriced."""
    from waveflow.viz.render import render_html
    from waveflow.viz.target import load_graph

    return render_html(load_graph(e.sketch), elk_src=spec.elk)


def build(spec_path: str | Path, *, check: bool = False) -> dict[str, list[str]]:
    """Draw every page of the gallery at *spec_path*.  With *check*, write nothing and return the pages
    that are missing or stale; otherwise write them (and the layout engine) and return each page's
    warnings."""
    from waveflow.viz.render import _asset, write_elk

    spec = load_spec(spec_path)
    out: dict[str, list[str]] = {}
    root = str(Path.cwd())
    if root not in sys.path:
        sys.path.insert(0, root)
    elk = spec.elk_dir / "elk.bundled.js"
    if check and (not elk.exists() or elk.read_text(encoding="utf-8") != _asset("elk.bundled.js")):
        out["(layout engine)"] = [f"{os.path.relpath(elk)} is missing or stale"]
    elif not check:
        write_elk(spec.elk_dir)
    for e in spec.entries:
        if e.target is None:
            continue
        page, warnings = render_page(spec, e)
        dest = spec.page_dir(e) / "diagram.html"
        if check:
            if not dest.exists() or dest.read_text(encoding="utf-8") != page:
                out[e.page] = ["missing" if not dest.exists() else "stale"]
        else:
            dest.write_text(page, encoding="utf-8")
            out[e.page] = warnings
    for e in spec.entries:
        if e.sketch is None:
            continue
        page = render_sketch(spec, e)
        dest = spec.page_dir(e) / "sketch.html"
        if check:
            if not dest.exists() or dest.read_text(encoding="utf-8") != page:
                out.setdefault(e.page, []).append("sketch " + ("missing" if not dest.exists() else "stale"))
        else:
            dest.write_text(page, encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m waveflow.viz.gallery", description=__doc__.split("\n\n")[0])
    ap.add_argument("spec", help="the gallery spec (YAML)")
    ap.add_argument("--check", action="store_true", help="write nothing; list the pages that are stale")
    a = ap.parse_args(argv)
    res = build(a.spec, check=a.check)
    for page, msgs in res.items():
        for m in msgs:
            print(f"{page}: {m}")
    if not a.check:
        print(f"drew {len([p for p in res if not p.startswith('(')])} pages")
    return 1 if (a.check and res) else 0


if __name__ == "__main__":
    raise SystemExit(main())
