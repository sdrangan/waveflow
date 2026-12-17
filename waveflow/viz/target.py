"""target.py -- what ``waveflow diagram <target>`` draws, found from its command-line spelling.

A target is ``module.path:name`` or ``path/to/file.py:name``.  *name* is a callable returning an
``HwModule``, an ``HwSystem`` or a ``Simulation`` (called with no arguments: most tops need their own
arguments, so the user names a small factory), or such an object itself.  A target may also be a file:
a sketch (``.yaml`` / ``.yml`` / ``.json``, :mod:`waveflow.viz.sketch`) or a graph saved as JSON.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any


def load_target(spec: str) -> Any:
    """The object *spec* names, called with no arguments if it is callable -- a module class too:
    ``examples.ring_stub.ring_stub:RingStub`` builds one with its defaults on a fresh simulation."""
    if ":" not in spec:
        raise ValueError(f"target {spec!r} must be 'module.path:name' or 'file.py:name'")
    where, name = spec.rsplit(":", 1)
    # A repository's examples import as `examples.x`, so the working directory goes on the path.
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    if where.endswith(".py") or os.sep in where or "/" in where:
        path = Path(where).resolve()
        if not path.exists():
            raise FileNotFoundError(f"no file {path}")
        mod_name = f"_wf_diagram_{path.stem}"
        loader_spec = importlib.util.spec_from_file_location(mod_name, path)
        if loader_spec is None or loader_spec.loader is None:
            raise ImportError(f"cannot import {path}")
        module = importlib.util.module_from_spec(loader_spec)
        sys.modules[mod_name] = module
        if str(path.parent) not in sys.path:
            sys.path.insert(0, str(path.parent))
        loader_spec.loader.exec_module(module)
    else:
        module = importlib.import_module(where)
    obj = module
    for part in name.split("."):
        if not hasattr(obj, part):
            raise AttributeError(f"{where} has no {name!r}")
        obj = getattr(obj, part)
    if callable(obj):
        obj = _call(obj)
    return obj


def _call(fn: Any) -> Any:
    """Call *fn* with no arguments; a module class gets a fresh ``Simulation`` when it takes one."""
    import inspect

    try:
        takes_sim = "sim" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        takes_sim = False
    if takes_sim:
        from waveflow.simulation.simulation import Simulation

        return fn(sim=Simulation())
    return fn()


SKETCH_SUFFIXES = (".yaml", ".yml", ".json")


def load_graph(target: str | None = None, *, sketch: str | dict | None = None) -> Any:
    """The :class:`~waveflow.viz.graph.Graph` of *target* (a module target, a sketch file or a saved
    graph) or of *sketch* (a sketch's text or mapping)."""
    from waveflow.viz.extract import to_graph
    from waveflow.viz.graph import Graph
    from waveflow.viz.sketch import from_sketch, is_sketch, load_sketch

    if sketch is not None:
        data = load_sketch(sketch)
    elif target is not None and target.lower().endswith(SKETCH_SUFFIXES) and ":" not in Path(target).name:
        data = load_sketch(Path(target))
    else:
        if target is None:
            raise ValueError("give a target or a sketch")
        return to_graph(load_target(target))
    return from_sketch(data) if is_sketch(data) else Graph.from_dict(data)


def _default_name(target: str | None, graph: Any) -> str:
    if target and target.lower().endswith(SKETCH_SUFFIXES):
        return Path(target).stem
    if graph.source == "sketch":
        import re

        return re.sub(r"[^A-Za-z0-9]+", "_", graph.title).strip("_").lower() or "sketch"
    return graph.root.name


def diagram_command(target: str | None = None, *, out: str | None = None, as_json: bool = False,
                    sketch: str | dict | None = None, against: str | dict | None = None,
                    platform: str | None = None, price: bool = True) -> dict:
    """The ``waveflow diagram`` command: the diagram of *target* (or of *sketch*, its text).

    With *against* (a sketch file, its text, or a saved graph), the drawing is the build compared
    with that proposal (:mod:`waveflow.viz.diff`): the result adds ``diff`` (counts, every item and a
    summary) and the page colours what differs.

    With *price* (the default), blocks are priced on *platform* (default the packaged
    ``xczu48dr_250mhz_vitis2025_1``; :mod:`waveflow.viz.pricing`) and the hover card shows it.

    * *out* ending ``.json``: the graph as JSON there;
    * *out* otherwise: the HTML page there;
    * no *out*: with *as_json* the graph is returned (printed), else the page is written to
      ``<root name>_diagram.html`` in the working directory.

    Returns where it went (or the graph), its text outline, its warnings and the classes no kind was
    registered for.  A sketch that cannot be drawn returns every problem under ``problems``.
    """
    from waveflow.viz.graph import outline
    from waveflow.viz.render import write_html
    from waveflow.viz.sketch import SketchError

    diff = None
    try:
        graph = load_graph(target, sketch=sketch)
        if price:
            from waveflow.viz.pricing import DEFAULT_PLATFORM, price_graph

            try:
                price_graph(graph, platform or DEFAULT_PLATFORM)
            except Exception as e:  # noqa: BLE001  (a missing platform costs the numbers, not the page)
                graph.warnings.append(f"not priced: {type(e).__name__}: {e}")
        if against is not None:
            from waveflow.viz.diff import diff_graphs

            if isinstance(against, str) and "\n" not in against and against.lower().endswith(SKETCH_SUFFIXES):
                proposed = load_graph(against)
            else:
                proposed = load_graph(sketch=against)
            diff = diff_graphs(proposed, graph)
            graph = diff.merged
    except SketchError as e:
        return {"error": "the sketch cannot be drawn", "problems": e.problems}
    except Exception as e:  # noqa: BLE001  (the user's factory: report whatever it raises)
        return {"error": f"{type(e).__name__}: {e}"}
    result: dict[str, Any] = {"outline": outline(graph), "warnings": graph.warnings,
                              "unregistered": graph.unregistered}
    if graph.root.attrs.get("resources"):
        result["resources"] = graph.root.attrs["resources"]
    if diff is not None:
        result["diff"] = diff.to_dict()
    if out is None and as_json:
        result["graph"] = graph.to_dict()
        return result
    path = Path(out) if out else Path(f"{_default_name(target, graph)}_{'diff' if diff else 'diagram'}.html")
    if path.suffix.lower() == ".json":
        path.write_text(graph.to_json(), encoding="utf-8")
        result["written"] = str(path.resolve())
    else:
        result["written"] = str(write_html(graph, path))
    return result
