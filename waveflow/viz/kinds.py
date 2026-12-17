"""kinds.py -- the kind registry: what a node or an edge *is*, how it is drawn, what hover shows.

This is where the diagram grows (``plans/block_diagram.md`` §3).  A new block, a new testbench
object or a new kind of link is drawn by registering one entry -- never by changing the core:

    register_node_kind(NodeKind(
        name="rf_channel",
        match="waveflow.rfenv.nodes.RtChannel",   # a class, its dotted path, or a predicate
        role="environment",
        style={"shape": "cloud"},
        hover=lambda obj: {"gain_db": obj.gain_db},
    ))

**Matching walks the object's MRO, most specific class first**, so an entry for a subclass beats its
base's.  A class may be named by its dotted path (``"module.Class"``), which is compared against the
MRO's qualified names and so needs no import: the registry can describe ``rfenv`` or ``cpu`` objects
without importing either.  Predicate entries (``match`` a callable) are tried first, highest
``priority`` first.

An entry with ``fallback=True`` (the generic ``HwModule`` and ``SimObj`` boxes) still draws the object,
but the extractor lists its class in ``Graph.unregistered``: a gap in the registry is visible, never a
dropped block.

Sketches name kinds by ``name`` and library blocks by class (:func:`resolve_name`), so a sketch can only
name what exists.
"""

from __future__ import annotations

import difflib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Matcher = "type | str | Callable[[Any], bool]"


@dataclass
class NodeKind:
    """One kind of node.  ``match`` is a class, a dotted class path, a tuple of either, or a
    predicate.  ``role`` is the default role of a node of this kind (``None``: inherit the
    parent's); ``style`` is free-form for the renderer (shape, colour token, icon); ``hover`` maps the
    object to extra ``attrs``; ``library`` marks a class a sketch may name with ``lib:``."""

    name: str
    match: Any
    role: str | None = None
    style: dict[str, Any] = field(default_factory=dict)
    hover: Callable[[Any], dict] | None = None
    priority: int = 0
    fallback: bool = False
    library: bool = False
    description: str = ""


@dataclass
class EdgeKind:
    """One kind of link, matched on the ``Interface`` class.  ``hub``: drawn as a node with a port per
    side (a crossbar), not as a wire."""

    name: str
    match: Any
    style: dict[str, Any] = field(default_factory=dict)
    hover: Callable[[Any], dict] | None = None
    priority: int = 0
    hub: bool = False
    fallback: bool = False
    description: str = ""


_NODE_KINDS: list[NodeKind] = []
_EDGE_KINDS: list[EdgeKind] = []
_BUILTINS_LOADED = False


def _ensure_builtins() -> None:
    global _BUILTINS_LOADED
    if not _BUILTINS_LOADED:
        _BUILTINS_LOADED = True
        from waveflow.viz import kinds_builtin  # noqa: F401  (registers on import)


def _qualname(cls: type) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def _class_keys(match: Any) -> list[str]:
    """The dotted class paths *match* names: one class or path, or a tuple / list of them."""
    if isinstance(match, type):
        return [_qualname(match)]
    if isinstance(match, str):
        return [match]
    if isinstance(match, (tuple, list)):
        return [k for m in match for k in _class_keys(m)]
    return []


def _is_predicate(match: Any) -> bool:
    return callable(match) and not isinstance(match, type)


def register_node_kind(kind: NodeKind) -> NodeKind:
    """Add (or replace, by ``name``) a node kind."""
    _NODE_KINDS[:] = [k for k in _NODE_KINDS if k.name != kind.name]
    _NODE_KINDS.append(kind)
    return kind


def register_edge_kind(kind: EdgeKind) -> EdgeKind:
    """Add (or replace, by ``name``) an edge kind."""
    _EDGE_KINDS[:] = [k for k in _EDGE_KINDS if k.name != kind.name]
    _EDGE_KINDS.append(kind)
    return kind


def _lookup(kinds: list, obj: Any):
    preds = sorted((k for k in kinds if _is_predicate(k.match)),
                   key=lambda k: -k.priority)
    for k in preds:
        try:
            if k.match(obj):
                return k
        except Exception:  # noqa: BLE001, S112  (a predicate that raises does not match)
            continue
    by_class: dict[str, list] = {}
    for k in kinds:
        for key in _class_keys(k.match):
            by_class.setdefault(key, []).append(k)
    for cls in type(obj).__mro__:
        hits = by_class.get(_qualname(cls))
        if hits:
            return max(hits, key=lambda k: k.priority)
    return None


def node_kind_of(obj: Any) -> NodeKind | None:
    """The most specific node kind for *obj*, or ``None`` if nothing matches at all."""
    _ensure_builtins()
    return _lookup(_NODE_KINDS, obj)


def edge_kind_of(iface: Any) -> EdgeKind | None:
    """The most specific edge kind for the interface *iface*."""
    _ensure_builtins()
    return _lookup(_EDGE_KINDS, iface)


def node_kinds() -> list[NodeKind]:
    _ensure_builtins()
    return list(_NODE_KINDS)


def edge_kinds() -> list[EdgeKind]:
    _ensure_builtins()
    return list(_EDGE_KINDS)


def node_kind(name: str) -> NodeKind:
    """A node kind by name; an unknown name is an error that suggests the closest."""
    _ensure_builtins()
    for k in _NODE_KINDS:
        if k.name == name:
            return k
    raise KeyError(_unknown("node kind", name, [k.name for k in _NODE_KINDS]))


def edge_kind(name: str) -> EdgeKind:
    _ensure_builtins()
    for k in _EDGE_KINDS:
        if k.name == name:
            return k
    raise KeyError(_unknown("edge kind", name, [k.name for k in _EDGE_KINDS]))


def library_classes() -> dict[str, str]:
    """Short class name -> dotted path, for every class a node kind marks ``library``: what a sketch
    may name with ``lib:``.  Kinds that match by predicate contribute nothing here."""
    _ensure_builtins()
    out: dict[str, str] = {}
    for k in _NODE_KINDS:
        if k.library:
            for key in _class_keys(k.match):
                out[key.rsplit(".", 1)[-1]] = key
    return out


def resolve_name(name: str) -> tuple[str, NodeKind]:
    """A sketch's block name -- a kind name or a library class's short name -- as ``(class path or
    kind name, kind)``.  Unknown names raise ``KeyError`` naming the closest matches."""
    _ensure_builtins()
    for k in _NODE_KINDS:
        if k.name == name:
            return name, k
    libs = library_classes()
    if name in libs:
        for k in _NODE_KINDS:
            if k.library and libs[name] in _class_keys(k.match):
                return libs[name], k
    raise KeyError(_unknown("block", name, [k.name for k in _NODE_KINDS] + list(libs)))


def _unknown(what: str, name: str, known: list[str]) -> str:
    close = difflib.get_close_matches(name, known, n=3, cutoff=0.5)
    hint = f"; did you mean {', '.join(repr(c) for c in close)}?" if close else ""
    return f"unknown {what} {name!r}{hint}"
