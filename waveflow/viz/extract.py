"""extract.py -- a built design as a :class:`~waveflow.viz.graph.Graph`.

Three producers (``plans/block_diagram.md`` §4), one format:

* :func:`from_module` -- a module and its tree (``sub_comps``, ``interfaces``, ``endpoints``);
* :func:`from_system` -- an ``HwSystem``: its DUT (grouped, role ``dut``) and the testbench derived
  around it (``participants()``);
* :func:`from_simulation` -- every root object of a ``Simulation``: the whole picture, a channel model
  and a processor included.

:func:`to_graph` picks one by the object's type.  Extraction **reads structure only**: it never runs a
simulation, and constructing the objects is the caller's job.

How the structure maps:

* a module is a node, a child module a child node, an endpoint a port;
* a composite's boundary (``FreeRunMod.boundary``) is recorded as ``attrs["boundary"]``, boundary name
  -> the child port it is, so a view names a wire entering the composite by its boundary name;
* a two-sided interface (one source side, one sink side) is an edge from the source's port to the
  sink's, stored on the lowest node holding both;
* an interface with more sides, or whose kind says ``hub`` (a crossbar), is a **hub node** with a port
  per side, placed on the module that registered it (``add_if``), and an edge per side;
* a composite interface (an acked or credit stream) is one edge whose ``parts`` are its physical
  streams; its physical streams are not drawn again on their own;
* an interface with only one end in the drawn tree is not an edge: the port records its peer
  (``attrs["peer"]``), a stub the renderer can draw as a dangling wire.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable
from typing import Any

from waveflow.viz.graph import Edge, Graph, Group, Node, Port
from waveflow.viz.kinds import edge_kind_of, node_kind_of

#: Interface side names whose endpoint *sends* (the edge's source).
SOURCE_SIDES = ("master", "tx", "source")
#: Interface side names whose endpoint *receives* (the edge's destination).
SINK_SIDES = ("slave", "rx", "sink")


# -- small helpers --------------------------------------------------------------------------------------


def _jsonable(v: Any, depth: int = 0) -> Any:
    """*v* as JSON-safe data: numbers, strings, lists, dicts; an enum by name; anything else by repr."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, enum.Enum):
        return v.name
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return float(v)
    try:
        import numpy as np

        if isinstance(v, np.generic):
            return v.item()
        if isinstance(v, np.ndarray):
            return f"array{tuple(v.shape)}"
    except ImportError:  # pragma: no cover
        pass
    if depth < 2 and isinstance(v, (list, tuple)):
        return [_jsonable(x, depth + 1) for x in v][:16]
    if depth < 2 and isinstance(v, dict):
        return {str(k): _jsonable(x, depth + 1) for k, x in list(v.items())[:16]}
    if isinstance(v, type):
        return v.__name__
    r = repr(v)
    return r if len(r) <= 80 else r[:77] + "..."


def _strip(name: str, prefix: str | None) -> str:
    if prefix and name.startswith(prefix + "_") and len(name) > len(prefix) + 1:
        return name[len(prefix) + 1:]
    return name


def _side_dir(side: str) -> str | None:
    base = side.split("_", 1)[0].lower()
    if base in SOURCE_SIDES:
        return "out"
    if base in SINK_SIDES:
        return "in"
    return None


def _class_dir(ep: Any) -> str:
    """An unbound endpoint's direction, from its class name."""
    for cls in type(ep).__mro__:
        n = cls.__name__
        if any(t in n for t in ("Master", "Tx", "Source")):
            return "out"
        if any(t in n for t in ("Slave", "Rx", "Sink")):
            return "in"
    return "inout"


def _common(ids: Iterable[str]) -> str:
    """The longest common path of node ids."""
    split = [i.split("/") for i in ids]
    out: list[str] = []
    for parts in zip(*split):
        if all(p == parts[0] for p in parts):
            out.append(parts[0])
        else:
            break
    return "/".join(out)


def _unique(name: str, taken: set[str]) -> str:
    if name not in taken:
        taken.add(name)
        return name
    i = 2
    while f"{name}_{i}" in taken:
        i += 1
    taken.add(f"{name}_{i}")
    return f"{name}_{i}"


# Extraction reads other people's objects for a picture: a property that raises on one module (a
# boundary not declared yet, a hover on a half-built object) must cost that detail, not the diagram.
# Hence the broad excepts below, each falling back to drawing less.


def _physical_interfaces(iface: Any) -> list:
    fn = getattr(iface, "physical_interfaces", None)
    return list(fn()) if fn is not None else [iface]


def _physical_endpoints(ep: Any) -> list:
    fn = getattr(ep, "physical_endpoints", None)
    return list(fn()) if fn is not None else [ep]


# -- the builder ------------------------------------------------------------------------------------------


class _Builder:
    """Walks a set of root objects into one graph under a root node."""

    def __init__(self, root: Node | None) -> None:
        self._root = root                           # None until a module is added as the root
        self.nodes: dict[str, Node] = {root.id: root} if root is not None else {}
        self.port_of_ep: dict[int, str] = {}        # id(endpoint) -> port id (physical ones too)
        self.port_obj: dict[str, Port] = {}
        self.node_of_mod: dict[int, Node] = {}
        self.ifaces: dict[int, Any] = {}            # id(interface) -> interface, in first-seen order
        self.registered_on: dict[int, Node] = {}    # id(interface) -> node of the module that add_if'd it
        self.unregistered: list[str] = []
        self.forced_role: dict[str, str] = {}

    # nodes and ports --------------------------------------------------------------------------------

    def add_object(self, obj: Any, parent: Node | None, *, role: str | None = None) -> Node:
        """Add *obj* (and its tree) under *parent*; with *parent* ``None`` it becomes the root."""
        from waveflow.hw.hw_module import HwModule

        taken = {c.name for c in parent.children} if parent is not None else set()
        parent_name = getattr(parent.ref, "name", None) if parent is not None else None
        local = _unique(_strip(str(getattr(obj, "name", type(obj).__name__)), parent_name), taken)
        kind = node_kind_of(obj)
        nid = f"{parent.id}/{local}" if parent is not None else local
        node = Node(id=nid, name=local, kind=kind.name if kind else "sim_object", ref=obj)
        cls = type(obj)
        if kind is None or kind.fallback:
            q = f"{cls.__module__}.{cls.__qualname__}"
            if q not in self.unregistered:
                self.unregistered.append(q)
        node.attrs["class"] = cls.__name__
        node.attrs["module"] = cls.__module__
        if parent is not None:
            parent.children.append(node)
        else:
            self._root = node
        self.nodes[node.id] = node
        if role is not None:
            self.forced_role[node.id] = role

        if isinstance(obj, HwModule):
            self.node_of_mod[id(obj)] = node
            self._params(obj, node)
            self._ports(obj, node)
            for child in obj.sub_comps.values():
                self.add_object(child, node)
            if obj.sub_comps:
                node.attrs["composite"] = True
            for iface in obj.interfaces.values():
                self.take_interface(iface, node)
            for iface in obj.__dict__.get("_rtl_ifs", {}).values():
                self.take_interface(iface, node)
            self._boundary(obj, node)
        if kind is not None and kind.hover is not None:
            try:
                node.attrs.update({k: _jsonable(v) for k, v in kind.hover(obj).items()})
            except Exception as e:  # noqa: BLE001  (see the note above _physical_interfaces)
                node.attrs["hover_error"] = f"{type(e).__name__}: {e}"
        return node

    def _params(self, mod: Any, node: Node) -> None:
        try:
            from waveflow.hw.hw_module import build_params

            params = build_params(mod)
        except Exception:  # noqa: BLE001
            params = {}
        if params:
            node.attrs["params"] = {k: _jsonable(v) for k, v in params.items()}

    def _ports(self, mod: Any, node: Node) -> None:
        taken: set[str] = set()
        ep_ids = {id(e) for e in mod.endpoints.values()}
        attr_of = {id(v): k for k, v in vars(mod).items() if not k.startswith("_") and id(v) in ep_ids}
        mod_name = getattr(mod, "name", None)
        for ep in mod.endpoints.values():
            name = str(ep.name)
            # The module's own name for it: the prefix-stripped endpoint name, or -- when the name
            # does not carry the module's prefix (``rf_samp_if_tx0``) -- the attribute holding it.
            if mod_name and not name.startswith(f"{mod_name}_") and id(ep) in attr_of:
                name = attr_of[id(ep)]
            local = _unique(_strip(name, mod_name), taken)
            iface = getattr(ep, "interface", None)
            direction = None
            if iface is not None:
                for side, bound in getattr(iface, "endpoints", {}).items():
                    if bound is ep:
                        direction = _side_dir(side)
            port = Port(id=f"{node.id}/{local}", name=local, direction=direction or _class_dir(ep))
            port.attrs["class"] = type(ep).__name__
            for a in ("bitwidth",):
                v = getattr(ep, a, None)
                if isinstance(v, int):
                    port.attrs[a] = int(v)
            node.ports.append(port)
            self.port_obj[port.id] = port
            self.port_of_ep[id(ep)] = port.id
            for phys in _physical_endpoints(ep):
                self.port_of_ep.setdefault(id(phys), port.id)
                self.take_interface(getattr(phys, "interface", None), None)
            self.take_interface(iface, None)

    def _boundary(self, mod: Any, node: Node) -> None:
        if not mod.sub_comps or "_boundary" not in mod.__dict__:
            return
        try:
            pairs = list(mod.boundary)
        except Exception:  # noqa: BLE001
            return
        bmap = {}
        for name, ep in pairs:
            pid = self.port_of_ep.get(id(ep))
            if pid is not None:
                bmap[str(name)] = pid
        if bmap:
            node.attrs["boundary"] = bmap

    # interfaces -------------------------------------------------------------------------------------

    def take_interface(self, iface: Any, registered_on: Node | None) -> None:
        if iface is None:
            return
        self.ifaces.setdefault(id(iface), iface)
        if registered_on is not None:
            self.registered_on.setdefault(id(iface), registered_on)

    @property
    def root(self) -> Node:
        if self._root is None:
            raise RuntimeError("no root yet: add a module first")
        return self._root

    def owner_id(self, port_id: str) -> str:
        return port_id.rsplit("/", 1)[0]

    def holder(self, node_ids: Iterable[str]) -> Node:
        cid = _common(node_ids)
        while cid and cid not in self.nodes:
            cid = cid.rsplit("/", 1)[0] if "/" in cid else ""
        return self.nodes.get(cid, self.root)

    def edge_name(self, iface: Any, holder: Node) -> str:
        hn = getattr(holder.ref, "name", None)
        if not isinstance(hn, str):
            hn = None
        return _unique(_strip(str(iface.name), hn), {e.name for e in holder.edges}
                       | {c.name for c in holder.children})

    def resolve_ends(self, iface: Any) -> list[tuple[str, str]]:
        """``(side, port id)`` for each bound side of *iface* whose endpoint is in the tree."""
        out = []
        for side, ep in getattr(iface, "endpoints", {}).items():
            if ep is None:
                continue
            pid = self.port_of_ep.get(id(ep))
            if pid is not None:
                out.append((side, pid))
        return out

    def build_edges(self) -> None:
        # A composite interface's physical streams are drawn as its parts, not again on their own.
        parts_of: set[int] = set()
        for iface in self.ifaces.values():
            for p in _physical_interfaces(iface):
                if p is not iface:
                    parts_of.add(id(p))
        for key, iface in list(self.ifaces.items()):
            if key in parts_of:
                continue
            self.build_edge(iface)

    def _edge_attrs(self, iface: Any, ek) -> dict:
        attrs: dict[str, Any] = {"class": type(iface).__name__}
        if ek is not None and ek.hover is not None:
            try:
                attrs.update({k: _jsonable(v) for k, v in ek.hover(iface).items()})
            except Exception as e:  # noqa: BLE001
                attrs["hover_error"] = f"{type(e).__name__}: {e}"
        return attrs

    def build_edge(self, iface: Any) -> None:
        ek = edge_kind_of(iface)
        kind = ek.name if ek else "link"
        ends = self.resolve_ends(iface)
        if not ends:
            return
        all_sides = [s for s, ep in getattr(iface, "endpoints", {}).items() if ep is not None]
        if len(ends) < len(all_sides) or len(all_sides) < 2:
            # Only part of it is drawn: a stub on each port that is.
            for side, pid in ends:
                peers = [f"{getattr(ep, 'name', '?')}" for s, ep in iface.endpoints.items()
                         if ep is not None and s != side]
                self.port_obj[pid].attrs.setdefault("peer", ", ".join(peers) if peers else iface.name)
                self.port_obj[pid].attrs.setdefault("link", iface.name)
            return
        dirs = {s: _side_dir(s) for s, _ in ends}
        two_way = (len(ends) == 2 and sorted(dirs.values(), key=str) == ["in", "out"])
        if (ek is not None and ek.hub) or not two_way:
            self.build_hub(iface, ends, kind, ek)
            return
        src = next(pid for s, pid in ends if dirs[s] == "out")
        dst = next(pid for s, pid in ends if dirs[s] == "in")
        holder = self.holder([self.owner_id(src), self.owner_id(dst)])
        name = self.edge_name(iface, holder)
        edge = Edge(id=f"{holder.id}/{name}", name=name, src=src, dst=dst, kind=kind,
                    attrs=self._edge_attrs(iface, ek))
        for i, p in enumerate(q for q in _physical_interfaces(iface) if q is not iface):
            pends = self.resolve_ends(p)
            pd = {s: _side_dir(s) for s, _ in pends}
            ps = next((pid for s, pid in pends if pd[s] == "out"), src)
            pt = next((pid for s, pid in pends if pd[s] == "in"), dst)
            pek = edge_kind_of(p)
            pname = _strip(str(getattr(p, "name", f"part{i}")), str(iface.name))
            edge.parts.append(Edge(id=f"{edge.id}.{pname}", name=pname, src=ps, dst=pt,
                                   kind=pek.name if pek else "link", attrs=self._edge_attrs(p, pek)))
        holder.edges.append(edge)

    def build_hub(self, iface: Any, ends: list[tuple[str, str]], kind: str, ek) -> None:
        place = self.registered_on.get(id(iface)) or self.holder([self.owner_id(p) for _, p in ends])
        name = self.edge_name(iface, place)
        hub = Node(id=f"{place.id}/{name}", name=name, kind=kind, ref=iface,
                   attrs=self._edge_attrs(iface, ek))
        hub.attrs["hub"] = True
        place.children.append(hub)
        self.nodes[hub.id] = hub
        for side, pid in ends:
            d = _side_dir(side) or self.port_obj[pid].direction
            hp = Port(id=f"{hub.id}/{side}", name=side, kind=kind,
                      direction="in" if d == "out" else "out" if d == "in" else "inout")
            hub.ports.append(hp)
            self.port_obj[hp.id] = hp
            src, dst = (pid, hp.id) if d == "out" else (hp.id, pid)
            holder = self.holder([self.owner_id(pid), hub.id])
            ename = _unique(f"{name}.{side}", {e.name for e in holder.edges})
            holder.edges.append(Edge(id=f"{holder.id}/{ename}", name=ename, src=src, dst=dst,
                                     kind=kind))

    # roles -------------------------------------------------------------------------------------------

    def assign_roles(self, default: str = "dut") -> None:
        from waveflow.viz.kinds import node_kind

        def rec(n: Node, inherited: str) -> None:
            role = self.forced_role.get(n.id)
            if role is None and n is not self.root:
                try:
                    k = node_kind(n.kind)
                    role = k.role
                except KeyError:
                    role = None
            n.role = role or inherited
            for c in n.children:
                rec(c, n.role)

        rec(self.root, self.forced_role.get(self.root.id, default))

    def finish(self, *, title: str, source: str, groups: list[Group] | None = None) -> Graph:
        self.build_edges()
        return Graph(root=self.root, title=title, source=source, groups=groups or [],
                     unregistered=list(self.unregistered))


# -- the producers ---------------------------------------------------------------------------------------


def from_module(mod: Any, *, role: str | None = None, title: str | None = None) -> Graph:
    """*mod* and everything under it.  The root's role is *role*, else its kind's, else ``dut``."""
    b = _Builder(None)
    node = b.add_object(mod, None, role=role)
    graph = b.finish(title=title or node.name, source="module")
    b.assign_roles(default=role or _kind_role(node) or _container_role(node))
    return graph


def _container_role(node: Node) -> str:
    """A root whose kind does not say: ``dut``, unless something under it is a testbench or
    environment object -- then it is a testbench graph built as a composite (``RtSounderTB``) and
    which of its kernels is the DUT is not something the tree says, so ``other``."""
    for n in node.walk():
        if n is not node and _kind_role(n) in ("testbench", "environment"):
            return "other"
    return "dut"


def _kind_role(node: Node) -> str | None:
    from waveflow.viz.kinds import node_kind

    try:
        return node_kind(node.kind).role
    except KeyError:
        return None


def _participant_role(obj: Any) -> str:
    k = node_kind_of(obj)
    if k is not None and k.role in ("environment", "software"):
        return k.role
    return "testbench"


def from_system(system: Any, *, title: str | None = None) -> Graph:
    """An ``HwSystem``: the DUT (role ``dut``, in a ``DUT`` group) and its testbench, every
    participant outside the DUT (role ``environment`` or ``software`` where its kind says so, else
    ``testbench``).  Links between them are the interfaces bound across the DUT's boundary."""
    name = title or type(system).__name__
    root = Node(id="system", name="system", kind="system", role="testbench",
                attrs={"class": type(system).__name__}, ref=system)
    b = _Builder(root)
    dut = system.dut()
    dnode = b.add_object(dut, root, role="dut")
    for n in dnode.walk():
        b.forced_role[n.id] = "dut"
    for p in system.participants():
        if _drawable(p):
            b.add_object(p, root, role=_participant_role(p))
    _take_sim_interfaces(b, system.sim)
    graph = b.finish(title=name, source="system",
                     groups=[Group(id="dut", label="DUT", role="dut", members=[dnode.id])])
    _mark_hub_roles(b)
    b.assign_roles(default="testbench")
    return graph


def from_simulation(sim: Any, *, title: str | None = None) -> Graph:
    """Every root object of *sim*: each ``HwModule`` (walked with its tree) and each other object a
    kind is registered for (a ``Processor``).  Roles come from the kinds; what no kind places is
    ``other``."""
    root = Node(id="sim", name="sim", kind="simulation", role="other")
    b = _Builder(root)
    for obj in _sim_roots(sim):
        if _drawable(obj):
            b.add_object(obj, root)
    _take_sim_interfaces(b, sim)
    graph = b.finish(title=title or "simulation", source="simulation")
    _mark_hub_roles(b)
    b.assign_roles(default="other")
    return graph


def to_graph(obj: Any, **kw) -> Graph:
    """The graph of *obj*: an ``HwSystem``, a ``Simulation``, a ``HwModule``, or a ``Graph`` as is."""
    from waveflow.hw.hw_module import HwModule
    from waveflow.hw.hw_system import HwSystem
    from waveflow.simulation.simulation import Simulation

    if isinstance(obj, Graph):
        return obj
    if isinstance(obj, HwSystem):
        return from_system(obj, **kw)
    if isinstance(obj, Simulation):
        return from_simulation(obj, **kw)
    if isinstance(obj, HwModule):
        return from_module(obj, **kw)
    raise TypeError(f"cannot draw a {type(obj).__name__}: give an HwModule, an HwSystem or a Simulation")


def _sim_roots(sim: Any) -> list:
    from waveflow.hw.interface import Interface, InterfaceEndpoint

    return [o for o in getattr(sim, "_sim_objs", [])
            if getattr(o, "parent", None) is None and not isinstance(o, (Interface, InterfaceEndpoint))]


def _drawable(obj: Any) -> bool:
    """An ``HwModule`` always; any other object only when a non-fallback kind is registered for it
    (a processor yes, a bare helper ``SimObj`` no)."""
    from waveflow.hw.hw_module import HwModule

    if isinstance(obj, HwModule):
        return True
    k = node_kind_of(obj)
    return k is not None and not k.fallback


def _take_sim_interfaces(b: _Builder, sim: Any) -> None:
    from waveflow.hw.interface import Interface

    for o in getattr(sim, "_sim_objs", []):
        if isinstance(o, Interface):
            b.take_interface(o, None)


def _mark_hub_roles(b: _Builder) -> None:
    """A hub node placed inside the DUT is the DUT's; one outside takes its place's role later."""
    for n in b.nodes.values():
        if n.attrs.get("hub"):
            parent_id = n.id.rsplit("/", 1)[0]
            if b.forced_role.get(parent_id) == "dut":
                b.forced_role[n.id] = "dut"
