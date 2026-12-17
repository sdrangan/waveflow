"""graph.py -- the diagram's graph: nodes, ports, edges and groups, and nothing about hardware.

One format, several producers (``plans/block_diagram.md`` §1): an agent's sketch, a module, an
``HwSystem`` or a whole ``Simulation`` all become a :class:`Graph`, and one renderer draws any of them.
The core knows no kernel, channel or host.  What a node *is* lives in its ``kind`` (a name the kind
registry, :mod:`waveflow.viz.kinds`, gives a style and a hover), its ``role`` (``dut``, ``testbench``,
``environment``, ``software``, ``other``) and its open ``attrs``.

**Ids are paths of local names** -- ``tb/rfdc/tx_rf`` is a port, ``tb/dac_if`` an edge -- so they are
stable across runs, readable in a diff, and what a sketch writes.  A node's id is its path; a port's id
is its node's path plus the port's name; an edge's id is the path of the node it is stored on plus its
name.

**An edge is stored on the lowest node that contains both of its ends**, as ``add_if`` places an
interface on the composite that holds both children.  Its ends are the ports of the modules that really
own them (a leaf's endpoint), however deep.  How an edge looks from a given level -- a collapsed child,
a wire leaving through the boundary -- is :func:`view`'s job, not the graph's: the graph is the truth,
a view is a projection of it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

#: Bumped when the JSON layout changes incompatibly.
GRAPH_VERSION = 1

ROLES = ("dut", "testbench", "environment", "software", "other")
DIRECTIONS = ("in", "out", "inout")


@dataclass
class Port:
    """A connection point on a node.  ``direction`` is the data's way at this port, ``in`` or ``out``
    (``inout`` for a bus whose initiator is not on one side)."""

    id: str
    name: str
    kind: str = "port"
    direction: str = "inout"
    label: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "kind": self.kind,
                             "direction": self.direction}
        if self.label is not None:
            d["label"] = self.label
        if self.attrs:
            d["attrs"] = self.attrs
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Port:
        return cls(id=d["id"], name=d["name"], kind=d.get("kind", "port"),
                   direction=d.get("direction", "inout"), label=d.get("label"),
                   attrs=dict(d.get("attrs", {})))


@dataclass
class Edge:
    """A link from port ``src`` to port ``dst`` (port ids).  A composite link -- an acked or credit
    stream, which is several physical streams -- is one edge with its streams as ``parts``."""

    id: str
    name: str
    src: str
    dst: str
    kind: str = "link"
    label: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)
    parts: list[Edge] = field(default_factory=list)

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "kind": self.kind, "src": self.src,
                             "dst": self.dst}
        if self.label is not None:
            d["label"] = self.label
        if self.attrs:
            d["attrs"] = self.attrs
        if self.parts:
            d["parts"] = [p.to_dict() for p in self.parts]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Edge:
        return cls(id=d["id"], name=d["name"], src=d["src"], dst=d["dst"],
                   kind=d.get("kind", "link"), label=d.get("label"),
                   attrs=dict(d.get("attrs", {})),
                   parts=[cls.from_dict(p) for p in d.get("parts", [])])


@dataclass
class Node:
    """A block.  ``children`` and ``edges`` make it a container; a node with neither is a leaf."""

    id: str
    name: str
    kind: str = "block"
    role: str = "other"
    label: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)
    ports: list[Port] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    #: The Python object the node was drawn from (not serialized): for hover providers that compute
    #: lazily, and for tests.
    ref: Any = field(default=None, repr=False, compare=False)

    def port(self, name: str) -> Port | None:
        return next((p for p in self.ports if p.name == name), None)

    def child(self, name: str) -> Node | None:
        return next((c for c in self.children if c.name == name), None)

    def walk(self) -> Iterator[Node]:
        """This node and every node under it, parents before children."""
        yield self
        for c in self.children:
            yield from c.walk()

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "kind": self.kind, "role": self.role}
        if self.label is not None:
            d["label"] = self.label
        if self.attrs:
            d["attrs"] = self.attrs
        if self.ports:
            d["ports"] = [p.to_dict() for p in self.ports]
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        if self.edges:
            d["edges"] = [e.to_dict() for e in self.edges]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Node:
        return cls(id=d["id"], name=d["name"], kind=d.get("kind", "block"),
                   role=d.get("role", "other"), label=d.get("label"),
                   attrs=dict(d.get("attrs", {})),
                   ports=[Port.from_dict(p) for p in d.get("ports", [])],
                   children=[cls.from_dict(c) for c in d.get("children", [])],
                   edges=[Edge.from_dict(e) for e in d.get("edges", [])])


@dataclass
class Group:
    """A boundary drawn round some nodes -- the DUT inside its testbench."""

    id: str
    label: str
    role: str
    members: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "role": self.role, "members": list(self.members)}

    @classmethod
    def from_dict(cls, d: dict) -> Group:
        return cls(id=d["id"], label=d["label"], role=d["role"], members=list(d.get("members", [])))


@dataclass
class Graph:
    """A whole diagram: one root node, the groups drawn over it, and what the producer could not
    classify (``unregistered``: the classes drawn as generic boxes, so a gap in the kind registry is
    visible rather than silent)."""

    root: Node
    title: str = ""
    source: str = "module"
    groups: list[Group] = field(default_factory=list)
    unregistered: list[str] = field(default_factory=list)
    #: What the producer found questionable but drew anyway (a sketch's kernel on a non-stream link).
    warnings: list[str] = field(default_factory=list)
    version: int = GRAPH_VERSION

    # -- lookup -------------------------------------------------------------------------------------

    def nodes(self) -> Iterator[Node]:
        return self.root.walk()

    def node(self, node_id: str) -> Node:
        for n in self.nodes():
            if n.id == node_id:
                return n
        raise KeyError(f"no node {node_id!r} in the graph")

    def edges(self) -> Iterator[tuple[Node, Edge]]:
        """Every edge, with the node it is stored on."""
        for n in self.nodes():
            for e in n.edges:
                yield n, e

    def port_owner(self) -> dict[str, Node]:
        """Port id -> the node it is on."""
        return {p.id: n for n in self.nodes() for p in n.ports}

    # -- JSON ---------------------------------------------------------------------------------------

    def to_dict(self) -> dict:
        d: dict[str, Any] = {"version": self.version, "title": self.title, "source": self.source,
                             "root": self.root.to_dict()}
        if self.groups:
            d["groups"] = [g.to_dict() for g in self.groups]
        if self.warnings:
            d["warnings"] = list(self.warnings)
        if self.unregistered:
            d["unregistered"] = list(self.unregistered)
        return d

    def to_json(self, indent: int | None = 1) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, d: dict) -> Graph:
        v = d.get("version", GRAPH_VERSION)
        if v > GRAPH_VERSION:
            raise ValueError(f"graph version {v} is newer than this Waveflow reads ({GRAPH_VERSION})")
        return cls(root=Node.from_dict(d["root"]), title=d.get("title", ""),
                   source=d.get("source", "module"),
                   groups=[Group.from_dict(g) for g in d.get("groups", [])],
                   unregistered=list(d.get("unregistered", [])),
                   warnings=list(d.get("warnings", [])), version=v)

    @classmethod
    def from_json(cls, text: str) -> Graph:
        return cls.from_dict(json.loads(text))


# -- views: the graph as seen from one level ---------------------------------------------------------


@dataclass
class ViewEnd:
    """One end of a wire in a view: a visible child and the port it enters by (``child`` is ``None``
    for the viewed node's own boundary).  ``port`` is the name shown -- the real port's name when
    the port is on the child itself, else the name of the deeper port it stands for."""

    child: str | None
    port: str
    port_id: str


@dataclass
class ViewEdge:
    src: ViewEnd
    dst: ViewEnd
    edge: Edge


@dataclass
class View:
    """What one level shows: the viewed node, its children (collapsed), and every edge that crosses
    between two of them or between one of them and the outside, each with its ends projected onto
    the visible boxes.  An edge wholly inside one child is not shown; it is on that child's view."""

    node: Node
    children: list[Node]
    edges: list[ViewEdge]

    def boundary_ports(self) -> list[str]:
        """The boundary port names wires use, in first-seen order."""
        out: list[str] = []
        for ve in self.edges:
            for end in (ve.src, ve.dst):
                if end.child is None and end.port not in out:
                    out.append(end.port)
        return out


def _under(node_id: str, ancestor_id: str) -> bool:
    return node_id == ancestor_id or node_id.startswith(ancestor_id + "/")


def view(graph: Graph, node_id: str | None = None) -> View:
    """The level *node_id* (default the root) as the renderer draws it.  Each edge end is projected
    onto the child of *node_id* that contains its port, or onto *node_id*'s boundary when the port is
    outside it (or on *node_id* itself); a boundary end takes the name of the composite's boundary
    port that maps to that child port, when one does (``attrs["boundary"]``)."""
    node = graph.node(node_id) if node_id else graph.root
    owner = graph.port_owner()
    boundary_names = {v: k for k, v in node.attrs.get("boundary", {}).items()}

    def project(port_id: str) -> ViewEnd | None:
        n = owner.get(port_id)
        port_name = port_id.rsplit("/", 1)[-1]
        if n is None:
            return ViewEnd(child=None, port=port_name, port_id=port_id)
        for c in node.children:
            if _under(n.id, c.id):
                if n is not c:          # a port deeper inside c: c's boundary name for it, if any,
                    names = {v: k for k, v in c.attrs.get("boundary", {}).items()}
                    port_name = names.get(port_id, port_id[len(c.id) + 1:])  # else its path in c
                return ViewEnd(child=c.name, port=port_name, port_id=port_id)
        return ViewEnd(child=None, port=boundary_names.get(port_id, port_name), port_id=port_id)

    out: list[ViewEdge] = []
    for holder, e in graph.edges():
        if not (_under(holder.id, node.id) or _under(node.id, holder.id)):
            continue
        s, d = project(e.src), project(e.dst)
        if s is None or d is None:
            continue
        if s.child is None and d.child is None:
            continue                                     # both ends outside (or on the boundary)
        if s.child is not None and s.child == d.child:
            continue                                     # inside one child: drawn on its own view
        # A wire through the boundary is named, at the boundary, by what it is inside: the
        # composite's boundary name for the inner port, else the inner port's path.
        for outer, inner in ((s, d), (d, s)):
            if outer.child is None and inner.child is not None:
                inner_owner = owner.get(inner.port_id)
                rel = inner.port_id[len(node.id) + 1:] if inner_owner is not None else inner.port
                outer.port = boundary_names.get(inner.port_id, rel)
        out.append(ViewEdge(src=s, dst=d, edge=e))
    return View(node=node, children=list(node.children), edges=out)


def outline(graph: Graph, max_depth: int | None = None) -> str:
    """A text outline of the graph: each node with its kind and role, each edge with its ends.  For
    an agent checking a diagram without a browser, and for tests' failure messages."""
    lines = [f"{graph.title or graph.root.name}  ({graph.source})"]

    def rec(n: Node, depth: int) -> None:
        pad = "  " * depth
        extra = " [composite]" if n.children else ""
        lines.append(f"{pad}{n.name}: {n.kind} ({n.role}){extra}")
        if max_depth is not None and depth >= max_depth:
            return
        for e in n.edges:
            rs, rd = e.src[len(n.id) + 1:], e.dst[len(n.id) + 1:]
            parts = f" ({len(e.parts)} parts)" if e.parts else ""
            lines.append(f"{pad}  ~ {e.name}: {rs} -> {rd} [{e.kind}]{parts}")
        for c in n.children:
            rec(c, depth + 1)

    rec(graph.root, 0)
    if graph.unregistered:
        lines.append("unregistered: " + ", ".join(graph.unregistered))
    lines += [f"warning: {w}" for w in graph.warnings]
    return "\n".join(lines)
