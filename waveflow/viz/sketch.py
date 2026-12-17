"""sketch.py -- an architecture written down as data, drawn before any code exists.

``plans/block_diagram.md`` §5.  When an agent proposes an architecture (the ``waveflow-architecture``
skill) and the person asks to see it, the agent writes the map as a short YAML (or JSON) **sketch** and
draws it with the same renderer as a built design.  The sketch follows the shape of the skill's answer:

.. code-block:: yaml

    title: Radar range-Doppler
    dut:
      devices:
        dev1:
          blocks:
            rfdc: Rfdc                      # a library class (`lib:`) ...
            range_fft: {lib: SsrFft, L: 1024}
            wr: MemWStream
        dev2:
          blocks:
            rd: MemRStream
            dop_fft: {lib: SsrFft, L: 256}
            power_cfar: {kind: kernel, note: "|x|^2 and CFAR fused"}   # ... or a kind
            q: {kind: host_view}
      memories: [ct_buf]
      crossbar: xbar
    testbench:
      host: {kind: host}
    environment:
      target: {kind: rf_source, note: two point targets}
      air: {kind: rf_channel}
    links:
      - target -> air : rf_samples
      - air -> rfdc : rf_samples
      - rfdc -> range_fft : Samples         # a message type: a stream carrying it
      - wr -> xbar : axi_mm
      - xbar -> ct_buf : axi_mm

* **Sections give roles**: ``dut``, ``testbench``, ``environment``, ``software``.  Under ``dut``,
  ``devices`` are device nodes holding ``blocks``; ``blocks`` (kernels outside any device),
  ``memories`` and ``crossbar`` (a name or a list of names) sit in the DUT itself.  The DUT is named
  ``dut`` unless the section says ``name:``.
* **A block** is a string (a library class or a kind name) or a mapping with ``lib:`` (a class the
  kind registry marks as library, its parameters checked against the class's fields) or ``kind:`` (any
  registered node kind), and optionally ``note``, ``role``, ``children`` (a composite: more blocks),
  ``links`` (links inside it) and ``estimate`` (an agent's resource estimate on a leaf: whole counts
  of ``lut`` / ``ff`` / ``dsp`` / ``bram`` / ``uram``, ``from: measured | model | guess`` and a
  ``basis``; :mod:`waveflow.viz.pricing`).  Any other key is a parameter.
* **A link** is ``"a -> b : label"`` or ``{from: a, to: b, kind: ..., label: ...}``.  A block is named
  by its name, or by enough of its path to be unique (``dev1/rfdc``); ``a.port`` names a port, else
  each end gets a port named after the block at the other end.  A label that is an edge kind
  (``axi_mm``, ``rf_samples``, ``irq``, ``credit``...) sets the link's kind; any other label is the
  message type a stream carries.

Problems that make the sketch unreadable (an unknown name, a link to a block that is not there) raise
:class:`SketchError`, every problem at once, each unknown name with the closest known ones.  Problems
the skill's rules flag but that can still be drawn (a kernel on a link that is not a stream) become
``Graph.warnings``.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
from pathlib import Path
from typing import Any

from waveflow.viz.graph import Edge, Graph, Group, Node, Port
from waveflow.viz.kinds import edge_kind, edge_kinds, node_kind, resolve_name

SECTIONS = ("title", "dut", "testbench", "environment", "software", "links")
ROLE_SECTIONS = ("testbench", "environment", "software")
DUT_KEYS = ("name", "devices", "blocks", "memories", "crossbar", "links", "note")
BLOCK_KEYS = ("lib", "kind", "note", "role", "children", "links", "label", "estimate")
#: An agent's resource estimate on a block (``estimate:``): counts, where they came from, and how.
ESTIMATE_COUNTERS = ("lut", "ff", "dsp", "bram", "uram")
ESTIMATE_FROM = ("measured", "model", "guess")
#: Node kinds that are kernels: the skill's rule "a kernel works on streams only" applies to them.
KERNEL_KINDS = ("kernel", "library_kernel", "stream_block", "host_kernel")
#: Edge kinds a kernel may carry.
STREAM_KINDS = ("stream", "sob", "acked_stream", "credit", "routed_credit")


class SketchError(ValueError):
    """A sketch that cannot be drawn; ``problems`` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        super().__init__("the sketch cannot be drawn:\n" + "\n".join(f"- {p}" for p in self.problems))


# -- loading ------------------------------------------------------------------------------------------


def load_sketch(source: str | Path | dict) -> dict:
    """The sketch as a mapping, from a mapping, a file (``.yaml`` / ``.yml`` / ``.json``) or text."""
    if isinstance(source, dict):
        return source
    text: str
    if isinstance(source, Path) or (isinstance(source, str) and "\n" not in source
                                    and source.strip().endswith((".yaml", ".yml", ".json"))):
        path = Path(source)
        if not path.exists():
            raise SketchError([f"no sketch file {path}"])
        text = path.read_text(encoding="utf-8")
    else:
        text = str(source)
    try:
        data = json.loads(text)
    except ValueError:
        import yaml  # type: ignore[import-untyped]

        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise SketchError([f"not valid YAML or JSON: {e}"]) from e
    if not isinstance(data, dict):
        raise SketchError(["a sketch is a mapping with sections " + ", ".join(SECTIONS)])
    return data


def is_sketch(data: dict) -> bool:
    """Whether *data* reads as a sketch rather than a saved graph (``Graph.to_dict``)."""
    return not ("root" in data and "version" in data)


# -- building -----------------------------------------------------------------------------------------


class _Sketch:
    def __init__(self, data: dict) -> None:
        self.data = data
        self.problems: list[str] = []
        self.warnings: list[str] = []
        self.nodes: dict[str, Node] = {}
        self.root = Node(id="system", name="system", kind="system", role="testbench")
        self.nodes[self.root.id] = self.root
        self.failed: set[str] = set()              # blocks already reported: links to them say nothing

    # blocks -------------------------------------------------------------------------------------------

    def add_block(self, parent: Node, name: str, spec: Any, role: str) -> Node | None:
        name = str(name)
        node = self._add_block(parent, name, spec, role)
        if node is None:
            self.failed.add(name)
        return node

    def _add_block(self, parent: Node, name: str, spec: Any, role: str) -> Node | None:
        if "/" in name or "." in name or not name.strip():
            self.problems.append(f"block name {name!r}: use letters, digits and _ only")
            return None
        if parent.child(name) is not None:
            self.problems.append(f"{parent.id}: two blocks named {name!r}")
            return None
        if isinstance(spec, str):
            spec = {"lib": spec}
        elif spec is None:
            spec = {"kind": "kernel"}
        if not isinstance(spec, dict):
            self.problems.append(f"block {name!r}: give a class or kind name, or a mapping")
            return None
        lib, kind_name = spec.get("lib"), spec.get("kind")
        node = Node(id=f"{parent.id}/{name}", name=name, kind="kernel", role=str(spec.get("role") or role))
        if lib is not None:
            try:
                path, kind = resolve_name(str(lib))
            except KeyError as e:
                self.problems.append(f"block {name!r}: {e.args[0]}")
                return None
            node.kind = kind.name
            if path != kind.name:                              # a library class
                node.attrs["class"] = path.rsplit(".", 1)[-1]
                node.attrs["module"] = path.rsplit(".", 1)[0]
                self._check_params(name, path, spec)
            if spec.get("role") is None and kind.role and role == "dut" and kind.role != "dut":
                pass                                           # the section decides; kinds only default
        elif kind_name is not None:
            try:
                kind = node_kind(str(kind_name))
                node.kind = kind.name
            except KeyError:
                try:
                    ek = edge_kind(str(kind_name))             # a hub kind (crossbar) is an edge kind
                    node.kind = ek.name
                    node.attrs["hub"] = True
                except KeyError:
                    known = [k.name for k in edge_kinds() if k.hub]
                    try:
                        node_kind(str(kind_name))
                    except KeyError as e:
                        self.problems.append(f"block {name!r}: {e.args[0]}"
                                             + (f" (hubs: {', '.join(known)})" if known else ""))
                    return None
        params = {k: v for k, v in spec.items() if k not in BLOCK_KEYS}
        if params:
            node.attrs["params"] = {k: _plain(v) for k, v in params.items()}
        if spec.get("note"):
            node.attrs["note"] = str(spec["note"])
        if spec.get("label"):
            node.label = str(spec["label"])
        if spec.get("role") is not None and spec["role"] not in ("dut", "testbench", "environment",
                                                                  "software", "other"):
            self.problems.append(f"block {name!r}: unknown role {spec['role']!r}")
        parent.children.append(node)
        self.nodes[node.id] = node
        children = spec.get("children") or {}
        if not isinstance(children, dict):
            self.problems.append(f"block {name!r}: children is a mapping of name -> block")
            children = {}
        for cname, cspec in children.items():
            self.add_block(node, cname, cspec, node.role)
        if children:
            node.attrs["composite"] = True
        if spec.get("estimate") is not None:
            est = self._estimate(name, spec["estimate"])
            if children:
                self.problems.append(f"block {name!r}: an estimate goes on the blocks inside a composite, "
                                     f"not on the composite (its total is their sum)")
            elif est is not None:
                node.attrs["estimate"] = est
        for link in spec.get("links") or []:
            self.pending_links.append((node, link))
        return node

    def _estimate(self, name: str, est: Any) -> dict | None:
        """An agent's estimate, checked: whole counts >= 0, ``from`` and ``basis``.  Every problem is
        added to the sketch's; ``None`` when there is one."""
        import difflib

        where = f"block {name!r}: estimate"
        if not isinstance(est, dict):
            self.problems.append(f"{where} is a mapping: {{lut: ..., dsp: ..., from: guess, basis: ...}}")
            return None
        ok = True
        keys = (*ESTIMATE_COUNTERS, "from", "basis")
        for k in est:
            if k not in keys:
                close = difflib.get_close_matches(str(k), keys, n=2, cutoff=0.5)
                hint = f"; did you mean {', '.join(close)}?" if close else f"; the keys are {', '.join(keys)}"
                self.problems.append(f"{where}: unknown key {k!r}{hint}")
                ok = False
        counts = {k: est[k] for k in ESTIMATE_COUNTERS if k in est}
        for k, v in counts.items():
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                self.problems.append(f"{where}: {k} must be a whole number >= 0, not {v!r}")
                ok = False
        if not counts:
            self.problems.append(f"{where} has no numbers: give at least one of {', '.join(ESTIMATE_COUNTERS)}")
            ok = False
        if est.get("from") not in ESTIMATE_FROM:
            self.problems.append(f"{where}: from must be one of {', '.join(ESTIMATE_FROM)} (what kind of "
                                 f"number it is), not {est.get('from')!r}")
            ok = False
        if not str(est.get("basis") or "").strip():
            self.problems.append(f"{where} needs a basis: how the numbers were reached")
            ok = False
        if not ok:
            return None
        return {**{k: int(v) for k, v in counts.items()}, "from": est["from"], "basis": str(est["basis"]).strip()}

    def _check_params(self, name: str, path: str, spec: dict) -> None:
        params = [k for k in spec if k not in BLOCK_KEYS]
        if not params:
            return
        mod, cls = path.rsplit(".", 1)
        try:
            klass = getattr(importlib.import_module(mod), cls)
        except Exception:  # noqa: BLE001  (an optional subsystem not installed: skip the check)
            return
        if not dataclasses.is_dataclass(klass):
            return
        fields = {f.name for f in dataclasses.fields(klass)}
        for p in params:
            if p not in fields:
                import difflib

                close = difflib.get_close_matches(p, sorted(fields), n=3, cutoff=0.6)
                hint = f"; did you mean {', '.join(close)}?" if close else ""
                self.warnings.append(f"block {name!r}: {cls} has no parameter {p!r}{hint}")

    # sections -----------------------------------------------------------------------------------------

    def build(self) -> Graph:
        self.pending_links: list[tuple[Node, Any]] = []
        for key in self.data:
            if key not in SECTIONS:
                self.problems.append(f"unknown section {key!r}; the sections are {', '.join(SECTIONS)}")
        groups: list[Group] = []
        dut = self.data.get("dut")
        if dut is not None:
            if not isinstance(dut, dict):
                self.problems.append("dut: a mapping with " + ", ".join(DUT_KEYS))
            else:
                for key in dut:
                    if key not in DUT_KEYS:
                        self.problems.append(f"dut: unknown key {key!r}; the keys are {', '.join(DUT_KEYS)}")
                dnode = Node(id=f"system/{dut.get('name') or 'dut'}", name=str(dut.get("name") or "dut"),
                             kind="dut_top", role="dut")
                if dut.get("note"):
                    dnode.attrs["note"] = str(dut["note"])
                self.root.children.append(dnode)
                self.nodes[dnode.id] = dnode
                groups.append(Group(id="dut", label="DUT", role="dut", members=[dnode.id]))
                for dname, dspec in (dut.get("devices") or {}).items():
                    dspec = dspec or {}
                    if not isinstance(dspec, dict):
                        self.problems.append(f"device {dname!r}: a mapping with blocks (and links, note)")
                        continue
                    dev = Node(id=f"{dnode.id}/{dname}", name=str(dname), kind="device", role="dut",
                               attrs={"composite": True})
                    if dspec.get("note"):
                        dev.attrs["note"] = str(dspec["note"])
                    if dnode.child(str(dname)) is not None:
                        self.problems.append(f"dut: two blocks named {dname!r}")
                        continue
                    dnode.children.append(dev)
                    self.nodes[dev.id] = dev
                    for bname, bspec in (dspec.get("blocks") or {}).items():
                        self.add_block(dev, bname, bspec, "dut")
                    for link in dspec.get("links") or []:
                        self.pending_links.append((dev, link))
                for bname, bspec in (dut.get("blocks") or {}).items():
                    self.add_block(dnode, bname, bspec, "dut")
                mems = dut.get("memories") or []
                for m in (mems.items() if isinstance(mems, dict) else ((m, None) for m in mems)):
                    mname, mspec = m
                    self.add_block(dnode, mname, mspec if mspec is not None else {"kind": "memory"}, "dut")
                xb = dut.get("crossbar")
                for x in ([xb] if isinstance(xb, str) else (xb or [])):
                    self.add_block(dnode, x, {"kind": "crossbar"}, "dut")
                for link in dut.get("links") or []:
                    self.pending_links.append((dnode, link))
        for role in ROLE_SECTIONS:
            sec = self.data.get(role) or {}
            if not isinstance(sec, dict):
                self.problems.append(f"{role}: a mapping of name -> block")
                continue
            for bname, bspec in sec.items():
                self.add_block(self.root, bname, bspec, role)
        links = self.data.get("links") or []
        if not isinstance(links, list):
            self.problems.append("links: a list of 'a -> b : label' or {from, to, kind, label}")
            links = []
        for link in links:
            self.pending_links.append((self.root, link))
        for scope, link in self.pending_links:
            self.add_link(scope, link)
        if self.problems:
            raise SketchError(self.problems)
        self.name_boundaries()
        title = str(self.data.get("title") or "Sketch")
        return Graph(root=self.root, title=title, source="sketch", groups=groups,
                     warnings=list(self.warnings))

    # links --------------------------------------------------------------------------------------------

    def resolve(self, scope: Node, ref: str) -> Node | None:
        """The block *ref* names: a path suffix, unique under *scope* first, then anywhere."""
        ref = ref.strip().strip("/")
        for base in (scope, self.root):
            hits = [n for n in base.walk() if n is not base and
                    (n.id == f"{base.id}/{ref}" or n.id.endswith("/" + ref))]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                self.problems.append(f"link end {ref!r} is ambiguous: "
                                     + ", ".join(h.id[len('system/'):] for h in hits)
                                     + "; give more of its path")
                return None
        if ref.rsplit("/", 1)[-1] in self.failed:
            return None
        import difflib

        names = sorted({n.name for n in self.root.walk() if n is not self.root})
        close = difflib.get_close_matches(ref.rsplit("/", 1)[-1], names, n=3, cutoff=0.5)
        hint = f"; did you mean {', '.join(close)}?" if close else ""
        self.problems.append(f"link end {ref!r}: no such block{hint}")
        return None

    def port(self, node: Node, name: str, direction: str) -> Port:
        p = node.port(name)
        if p is None:
            p = Port(id=f"{node.id}/{name}", name=name, kind="port", direction=direction)
            node.ports.append(p)
        elif p.direction != direction:
            p.direction = "inout"
        return p

    def add_link(self, scope: Node, link: Any) -> None:
        if isinstance(link, dict) and len(link) == 1:
            (k, v), = link.items()
            if isinstance(k, str) and "->" in k:       # YAML reads `- a -> b : label` as {a -> b: label}
                link = f"{k} : {v}" if v is not None else k
        if isinstance(link, str):
            body, _, text = link.partition(":")
            if "->" not in body:
                self.problems.append(f"link {link!r}: write 'a -> b' or 'a -> b : label'")
                return
            a, _, b = body.partition("->")
            spec: dict[str, Any] = {"from": a.strip(), "to": b.strip(), "label": text.strip() or None}
        elif isinstance(link, dict) and "from" in link and "to" in link:
            spec = dict(link)
        else:
            self.problems.append(f"link {link!r}: write 'a -> b : label' or {{from, to, kind, label}}")
            return
        ends = []
        for key in ("from", "to"):
            ref = str(spec[key])
            block, _, pname = ref.partition(".") if "." in ref.rsplit("/", 1)[-1] else (ref, "", "")
            ends.append((self.resolve(scope, block), pname))
        (src, sport), (dst, dport) = ends
        if src is None or dst is None:
            return
        if src is dst:
            self.problems.append(f"link {spec['from']} -> {spec['to']}: a block linked to itself")
            return
        label = spec.get("label")
        kind: str | None = spec.get("kind")
        message: str | None = None
        if kind is None and label:
            try:
                kind = edge_kind(str(label)).name
            except KeyError:
                kind, message = "stream", str(label)
        elif kind is not None:
            try:
                kind = edge_kind(str(kind)).name
            except KeyError as e:
                self.problems.append(f"link {spec['from']} -> {spec['to']}: {e.args[0]}")
                return
            message = str(label) if label else None
        if kind is None:                               # a bare link to a crossbar is a crossbar link
            hub = next((n for n in (src, dst) if n.attrs.get("hub")), None)
            kind = hub.kind if hub is not None else "stream"
        ps = self.port(src, sport or dst.name, "out")
        pd = self.port(dst, dport or src.name, "in")
        holder = self._holder(src, dst)
        taken = {e.name for e in holder.edges}
        base = f"{src.name}-{dst.name}"
        name, i = base, 2
        while name in taken:
            name, i = f"{base}_{i}", i + 1
        attrs: dict[str, Any] = {}
        if message:
            attrs["message"] = message
        holder.edges.append(Edge(id=f"{holder.id}/{name}", name=name, src=ps.id, dst=pd.id, kind=kind,
                                 label=message, attrs=attrs))
        for n, other in ((src, dst), (dst, src)):
            if n.kind in KERNEL_KINDS and kind not in STREAM_KINDS:
                self.warnings.append(
                    f"{n.name} is a kernel but its link to {other.name} is {kind}: a kernel works on "
                    f"streams only -- put an adaptor between them (a memory reader or writer, a host "
                    f"view, the converters)")

    def name_boundaries(self) -> None:
        """Give each composite a boundary map: an inner port a link leaves it by is named, on the
        composite's edge, by its own name (the block at the other end), or ``<block>_<name>`` where two
        would clash."""
        owner = {p.id: n for n in self.root.walk() for p in n.ports}
        crossing: dict[str, list[str]] = {}
        for n in self.root.walk():
            for e in n.edges:
                for a, b in ((e.src, e.dst), (e.dst, e.src)):
                    inner = owner[a]
                    for comp in self.nodes.values():
                        if comp is self.root or comp is inner:
                            continue
                        if inner.id.startswith(comp.id + "/") and not owner[b].id.startswith(comp.id + "/"):
                            crossing.setdefault(comp.id, []).append(a)
        for cid, pids in crossing.items():
            pids = list(dict.fromkeys(pids))
            names = [pid.rsplit("/", 1)[-1] for pid in pids]
            bmap: dict[str, str] = {}
            for pid, nm in zip(pids, names):
                if names.count(nm) > 1:
                    nm = f"{owner[pid].name}_{nm}"
                bmap[nm] = pid
            self.nodes[cid].attrs["boundary"] = bmap

    def _holder(self, a: Node, b: Node) -> Node:
        pa, pb = a.id.split("/"), b.id.split("/")
        common = []
        for x, y in zip(pa[:-1], pb[:-1]):
            if x != y:
                break
            common.append(x)
        return self.nodes.get("/".join(common), self.root)


def _plain(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    return str(v)


def from_sketch(source: str | Path | dict) -> Graph:
    """The graph a sketch describes.  Raises :class:`SketchError` listing every problem."""
    return _Sketch(load_sketch(source)).build()
