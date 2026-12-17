"""diff.py -- the proposed architecture against the built one (``plans/block_diagram.md`` §8).

``diff_graphs(proposed, built)`` compares a sketch's graph with a built design's graph, level by level.

* **Alignment.** Two system graphs (a sketch, an ``HwSystem``, a ``Simulation``) are compared from their
  roots.  A built *module* is compared with the sketch's DUT: the sketch describes the system, the
  module is what was built of it.  Sketch blocks outside the part compared are counted, not judged.
* **Blocks** match by name, then -- for those left -- by a compatible kind with the same neighbours
  (a **rename**), and, when one block is left on each side, by a compatible kind alone.  A sketch is
  vaguer than a build, so matching is lenient: ``kind: kernel`` matches any kernel class, and a
  sketch block with no insides does not judge the built block's insides.
* **Links** match by the blocks at their two ends as each level draws them (ports are ignored: a
  sketch names them after the block at the other end, a build after its endpoints).  Parallel links
  count: two sketched links ``post -> mux`` match two built ones.

Each block and link gets a status: ``same``, ``renamed`` (the sketch's name kept as
``attrs["sketch_name"]``), ``changed`` (matched, but the kind or class differs), ``added`` (only in the
build) or ``removed`` (only in the sketch).  The result's ``merged`` graph is the built graph with
``attrs["diff"]`` on what was compared, and the sketch's missing blocks and links drawn into it as
ghosts, which the page draws dashed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from waveflow.viz.graph import Edge, Graph, Node, Port, view

#: Kinds a sketch's ``kind: kernel`` stands for.
KERNEL_KINDS = ("kernel", "library_kernel", "stream_block", "host_kernel")
#: Edge kinds a sketch's plain stream (a message label) stands for.
STREAM_KINDS = ("stream", "sob", "acked_stream", "credit", "routed_credit")
#: Kinds that say nothing: drawn for classes no kind was registered for.
VAGUE_KINDS = ("module", "sim_object", "block", "link")
STATUSES = ("same", "renamed", "changed", "added", "removed")
BOUNDARY = "<boundary>"


@dataclass
class DiffItem:
    """One compared block or link."""

    what: str                     # "block" or "link"
    status: str                   # one of STATUSES
    path: str                     # where it is drawn, relative to the compared level's top
    detail: str = ""

    def to_dict(self) -> dict:
        return {"what": self.what, "status": self.status, "path": self.path, "detail": self.detail}


@dataclass
class GraphDiff:
    merged: Graph
    items: list[DiffItem] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)   # sketch blocks not compared

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {"block": {}, "link": {}}
        for it in self.items:
            out[it.what][it.status] = out[it.what].get(it.status, 0) + 1
        return out

    @property
    def exact(self) -> bool:
        """Whether the build is the sketch: every block and link the same."""
        return all(it.status == "same" for it in self.items)

    def summary(self) -> str:
        c = self.counts()
        lines = []
        for what in ("block", "link"):
            parts = [f"{c[what].get(s, 0)} {s}" for s in STATUSES if c[what].get(s)]
            lines.append(f"{what}s: " + (", ".join(parts) or "none"))
        lines.insert(0, "the build matches the sketch exactly" if self.exact
                     else "the build differs from the sketch")
        label = {"renamed": "renamed", "changed": "changed", "added": "only in the build",
                 "removed": "only in the sketch"}
        for it in self.items:
            if it.status != "same":
                lines.append(f"  {label[it.status]}: {it.what} {it.path}"
                             + (f" ({it.detail})" if it.detail else ""))
        if self.outside:
            lines.append(f"  not compared (outside the built design): {', '.join(self.outside)}")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"exact": self.exact, "counts": self.counts(), "items": [i.to_dict() for i in self.items],
                "outside": self.outside, "summary": self.summary()}


def _node_compatible(p: Node, b: Node) -> bool:
    if p.kind in VAGUE_KINDS or b.kind in VAGUE_KINDS or p.kind == b.kind:
        return True
    return p.kind == "kernel" and b.kind in KERNEL_KINDS


def _node_change(p: Node, b: Node) -> str:
    if not _node_compatible(p, b):
        return f"sketch {p.kind}, built {b.kind}"
    pc, bc = p.attrs.get("class"), b.attrs.get("class")
    if pc and bc and pc != bc:
        return f"sketch {pc}, built {bc}"
    return ""


def _edge_compatible(pk: str, bk: str) -> bool:
    return (pk == bk or pk in VAGUE_KINDS or bk in VAGUE_KINDS
            or (pk == "stream" and bk in STREAM_KINDS))


class _Differ:
    def __init__(self, proposed: Graph, built: Graph) -> None:
        self.p = proposed
        self.m = Graph.from_dict(built.to_dict())          # the merged graph: a copy of the build
        self.m.title = built.title
        self.items: list[DiffItem] = []
        self.done_p: set[str] = set()                     # sketch edges already accounted
        self.anchor_m = self.m.root
        self.anchor_p = proposed.root
        self.outside: list[str] = []
        if built.source == "module":
            duts = [c for c in proposed.root.children if c.kind == "dut_top" or c.role == "dut"]
            if len(duts) == 1:
                self.anchor_p = duts[0]
                self.outside = [c.name for c in proposed.root.children if c is not duts[0]]

    def rel(self, node_id: str) -> str:
        top = self.anchor_m.id
        return node_id[len(top) + 1:] if node_id.startswith(top + "/") else node_id

    # blocks -------------------------------------------------------------------------------------------

    def match(self, pn: Node, mn: Node) -> dict[str, Node]:
        """Match the children of *pn* (sketch) with those of *mn* (merged); sketch name -> merged node."""
        bnames = {c.name: c for c in mn.children}
        found: dict[str, Node] = {c.name: bnames[c.name] for c in pn.children if c.name in bnames}
        pv = view(self.p, pn.id).edges
        mv = view(self.m, mn.id).edges

        def sig(edges, name: str, mapping: dict[str, str]) -> frozenset:
            out = set()
            for ve in edges:
                for here, there, d in ((ve.src, ve.dst, "out"), (ve.dst, ve.src, "in")):
                    if here.child == name:
                        peer = BOUNDARY if there.child is None else mapping.get(there.child)
                        if peer is not None:
                            out.add((d, peer))
            return frozenset(out)

        # Renames: a sketch block and a built block of compatible kinds whose neighbours (already
        # matched blocks, or the boundary) overlap most -- each the other's best, by at least half.
        progress = True
        while progress:
            progress = False
            taken = {id(n) for n in found.values()}
            p_left = [c for c in pn.children if c.name not in found]
            m_left = [c for c in mn.children if id(c) not in taken]
            p2m = {k: v.name for k, v in found.items()}
            m2m = {v.name: v.name for v in found.values()}
            psig = {c.name: sig(pv, c.name, p2m) for c in p_left}
            msig = {c.name: sig(mv, c.name, m2m) for c in m_left}

            def score(a: frozenset, b: frozenset) -> float:
                return len(a & b) / len(a | b) if a | b else 0.0

            pairs = sorted(((score(psig[pc.name], msig[mc.name]), pc.name, mc.name, pc, mc)
                            for pc in p_left for mc in m_left if _node_compatible(pc, mc)),
                           key=lambda t: -t[0])
            for sc, _, _, pc, mc in pairs:
                if sc < 0.5:
                    break
                best_p = max((score(psig[o.name], msig[mc.name]) for o in p_left
                              if o is not pc and _node_compatible(o, mc)), default=0.0)
                best_m = max((score(psig[pc.name], msig[o.name]) for o in m_left
                              if o is not mc and _node_compatible(pc, o)), default=0.0)
                if sc > best_p and sc > best_m:
                    found[pc.name] = mc
                    progress = True
                    break
        taken = {id(n) for n in found.values()}
        p_left = [c for c in pn.children if c.name not in found]
        m_left = [c for c in mn.children if id(c) not in taken]
        if len(p_left) == 1 and len(m_left) == 1 and _node_compatible(p_left[0], m_left[0]):
            found[p_left[0].name] = m_left[0]                 # the one block left on each side
        return found

    def compare(self, pn: Node, mn: Node) -> None:
        found = self.match(pn, mn)
        matched_m = {id(n) for n in found.values()}
        for pc in pn.children:
            mc = found.get(pc.name)
            if mc is None:
                ghost = Node(id=f"{mn.id}/{pc.name}", name=pc.name, kind=pc.kind, role=pc.role,
                             label=pc.label, attrs={**{k: v for k, v in pc.attrs.items() if k != "boundary"},
                                                    "diff": "removed"})
                if pc.children:
                    ghost.attrs["sketch_blocks_inside"] = len(list(pc.walk())) - 1
                mn.children.append(ghost)
                self.items.append(DiffItem("block", "removed", self.rel(ghost.id), pc.kind))
                continue
            change = _node_change(pc, mc)
            if change:
                status = "changed"
            elif mc.name != pc.name:
                status, change = "renamed", f"sketch name {pc.name}"
                mc.attrs["sketch_name"] = pc.name
            else:
                status = "same"
            mc.attrs["diff"] = status
            self.items.append(DiffItem("block", status, self.rel(mc.id), change))
        for mc in list(mn.children):
            if id(mc) not in matched_m and "diff" not in mc.attrs:
                mc.attrs["diff"] = "added"
                self.items.append(DiffItem("block", "added", self.rel(mc.id), mc.kind))
        self.compare_links(pn, mn, found)
        for pc in pn.children:
            mc = found.get(pc.name)
            if mc is not None and pc.children:            # a sketch block with no insides judges none
                self.compare(pc, mc)

    # links --------------------------------------------------------------------------------------------

    def compare_links(self, pn: Node, mn: Node, found: dict[str, Node]) -> None:
        def pkey(end) -> str:
            if end.child is None:
                return BOUNDARY
            mc = found.get(end.child)
            return mc.name if mc is not None else end.child    # a removed block keeps its sketch name

        def mkey(end) -> str:
            return BOUNDARY if end.child is None else end.child

        pending: dict[tuple[str, str], list[Edge]] = {}
        p_views: dict[str, Any] = {}
        for ve in view(self.p, pn.id).edges:
            if ve.edge.id in self.done_p:
                continue
            pending.setdefault((pkey(ve.src), pkey(ve.dst)), []).append(ve.edge)
            p_views[ve.edge.id] = ve
        for ve in view(self.m, mn.id).edges:
            e = ve.edge
            if "diff" in e.attrs:
                continue
            key = (mkey(ve.src), mkey(ve.dst))
            cands = pending.get(key) or []
            pe = next((c for c in cands if _edge_compatible(c.kind, e.kind)), cands[0] if cands else None)
            text = f"{key[0]} -> {key[1]}"
            if pe is None:
                e.attrs["diff"] = "added"
                self.items.append(DiffItem("link", "added", self.where(mn, text), e.kind))
                continue
            cands.remove(pe)
            self.done_p.add(pe.id)
            if _edge_compatible(pe.kind, e.kind):
                e.attrs["diff"] = "same"
                self.items.append(DiffItem("link", "same", self.where(mn, text)))
            else:
                e.attrs["diff"] = "changed"
                self.items.append(DiffItem("link", "changed", self.where(mn, text),
                                           f"sketch {pe.kind}, built {e.kind}"))
        for (a, b), edges in pending.items():
            for pe in edges:
                self.done_p.add(pe.id)
                ve = p_views[pe.id]
                # The sketch's port names, where they say more than the block at the other end does
                # (a port a link leaves a composite by: `dev2.q_xbar -> xbar`).
                sp = ve.src.port if ve.src.port not in (b, BOUNDARY) else ""
                dp = ve.dst.port if ve.dst.port not in (a, BOUNDARY) else ""
                self.ghost_edge(mn, a, b, pe, sp or b, dp or a)
                text = f"{a}{'.' + sp if sp else ''} -> {b}{'.' + dp if dp else ''}"
                self.items.append(DiffItem("link", "removed", self.where(mn, text), pe.kind))

    def where(self, mn: Node, text: str) -> str:
        level = self.rel(mn.id) if mn is not self.anchor_m else ""
        return f"{level}: {text}" if level else text

    def ghost_edge(self, mn: Node, a: str, b: str, pe: Edge, a_port: str, b_port: str) -> None:
        def port(end: str, want: str, direction: str) -> Port:
            owner = mn if end == BOUNDARY else mn.child(end)
            assert owner is not None
            base = (want if want != BOUNDARY else "boundary").replace("/", "_")
            name, i = base, 2
            while owner.port(name) is not None:
                name, i = f"{base}_{i}", i + 1
            p = Port(id=f"{owner.id}/{name}", name=name, kind="ghost", direction=direction,
                     attrs={"diff": "removed"})
            owner.ports.append(p)
            return p

        ps, pd = port(a, a_port, "out"), port(b, b_port, "in")
        name = f"~{pe.name}"
        mn.edges.append(Edge(id=f"{mn.id}/{name}", name=name, src=ps.id, dst=pd.id, kind=pe.kind,
                             label=pe.label, attrs={**pe.attrs, "diff": "removed"}))


def diff_graphs(proposed: Graph, built: Graph) -> GraphDiff:
    """Compare *proposed* (usually a sketch) with *built*; see the module's docstring."""
    d = _Differ(proposed, built)
    d.anchor_m.attrs["diff"] = "same"
    d.compare(d.anchor_p, d.anchor_m)
    d.m.source = f"{built.source} against {proposed.source}"
    d.m.title = f"{built.title or built.root.name} against {proposed.title or 'the sketch'}"
    result = GraphDiff(merged=d.m, items=d.items, outside=d.outside)
    d.m.root.attrs["diff_counts"] = result.counts()
    return result
