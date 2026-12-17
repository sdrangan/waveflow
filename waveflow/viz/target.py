"""target.py -- what ``waveflow diagram <target>`` draws, found from its command-line spelling.

A target is ``module.path:name`` or ``path/to/file.py:name``.  *name* is a callable returning an
``HwModule``, an ``HwSystem`` or a ``Simulation`` (called with no arguments: most tops need their own
arguments, so the user names a small factory), or such an object itself.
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


def diagram_command(target: str, *, out: str | None = None, as_json: bool = False) -> dict:
    """The ``waveflow diagram`` command: the diagram of *target*.

    * *out* ending ``.json``: the graph as JSON there;
    * *out* otherwise: the HTML page there;
    * no *out*: with *as_json* the graph is returned (printed), else the page is written to
      ``<root name>_diagram.html`` in the working directory.

    Returns where it went (or the graph), its text outline and the classes no kind was registered for.
    """
    from waveflow.viz.extract import to_graph
    from waveflow.viz.graph import outline
    from waveflow.viz.render import write_html

    try:
        graph = to_graph(load_target(target))
    except Exception as e:  # noqa: BLE001  (the user's factory: report whatever it raises)
        return {"error": f"{type(e).__name__}: {e}"}
    result: dict[str, Any] = {"outline": outline(graph), "unregistered": graph.unregistered}
    if out is None and as_json:
        result["graph"] = graph.to_dict()
        return result
    path = Path(out) if out else Path(f"{graph.root.name}_diagram.html")
    if path.suffix.lower() == ".json":
        path.write_text(graph.to_json(), encoding="utf-8")
        result["written"] = str(path.resolve())
    else:
        result["written"] = str(write_html(graph, path))
    return result
