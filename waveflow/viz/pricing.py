"""pricing.py -- planning numbers and resources on a diagram's blocks (``plans/block_diagram.md`` §7).

``price_graph(graph, platform)`` puts ``attrs["resources"]`` on the blocks it can price, and says so on
the ones it cannot.  Every number names its platform and tool version.  The page shows them in the
hover card.

* **A library block in a sketch** (``{lib: SsrFft, L: 1024}``) is built from its parameters and looked
  up on the platform: an ``SsrFft`` from its timing record's csynth estimate, anything else through
  its resource model (``add_rm`` + ``compose``).  A configuration the platform has not measured is
  **unpriced**, with the reason and the command that measures it.  It is never guessed or
  interpolated here.
* **A built module** is priced the same way from the object itself: ``compose`` over its tree, each
  module's own model with its confidence.  An ``SsrFft`` inside it takes its timing record's numbers.
* **An agent's estimate** (a sketch block's ``estimate:``, its numbers with ``from: measured | model |
  guess`` and a ``basis``) prices a block no record prices, at ``AGENT_ESTIMATE``: shown as the agent's,
  with the reason no record priced it.  Where a record does, the record stays the price and the
  estimate is shown beside it.  Waveflow does not judge the estimate; it only labels it.
* **A composite** (a device, the DUT, a pipeline) gets the sum of what inside it is priced, the
  weakest confidence, and the blocks left unpriced, so a total never reads cheaper than it is without
  saying so.
* **An** ``HwSystem`` also gets ``estimate_system``'s row-by-row estimate on its DUT (the kernels, the
  leaves its interfaces bring, the crossbar, the integration term), each row on the node or link
  that owns it.

Resource counters are the platform's own (``lut``, ``ff``, ``dsp``, ``bram`` in 18 Kb blocks,
``uram``, ``srl``).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

from waveflow.viz.graph import Graph, Node

DEFAULT_PLATFORM = "xczu48dr_250mhz_vitis2025_1"
#: Confidence levels, best first; a composite takes the worst of its parts.  ``AGENT_ESTIMATE``: the
#: numbers an agent wrote in the sketch (``estimate:``), not checked by Waveflow.  ``UNPRICED``: no number.
LEVELS = ("EXACT", "INTERPOLATED", "EXTRAPOLATED", "AGENT_ESTIMATE", "UNCALIBRATED", "UNPRICED")
#: The levels Waveflow's own records and models give: what a composite's "measured" line sums.
MODEL_LEVELS = ("EXACT", "INTERPOLATED", "EXTRAPOLATED")
COUNTERS = ("lut", "ff", "dsp", "bram", "uram", "srl")
SSR_FFT = "waveflow.dsp.ssr_fft.hw.SsrFft"


@dataclass
class _Price:
    counters: dict | None          # None: no number
    level: str
    source: str
    note: str = ""
    extra: dict | None = None
    whole: bool = False            # the number covers the block's insides too (an SsrFft's record)

    def attrs(self, platform_label: str) -> dict:
        d: dict[str, Any] = {}
        if self.counters is not None:
            d.update({k: int(v) for k, v in self.counters.items() if k in COUNTERS and v})
        d["confidence"] = self.level
        d["source"] = self.source
        if self.note:
            d["note"] = self.note
        if self.extra:
            d.update(self.extra)
        d["platform"] = platform_label
        return d


def load_platform(name: str = DEFAULT_PLATFORM):
    """The calibration platform *name*, found where Waveflow looks for platforms (the user's first,
    then the packaged ones).  Read-only: an unknown name is refused with the known ones, never created
    (``Platform.resolve`` would make an empty platform, which a typo must not do)."""
    from waveflow.calib.platform import (
        Platform,
        packaged_platforms_dir,
        platform_fallback_path,
    )

    roots = [r for r in [*platform_fallback_path(), packaged_platforms_dir()] if r is not None]
    for root in roots:
        if (root / name / "platform.json").is_file():
            return Platform.resolve(root, name)
    known = sorted({d.name for r in roots if r.is_dir() for d in r.iterdir()
                    if (d / "platform.json").is_file()})
    raise ValueError(f"no calibration platform {name!r}; known: {', '.join(known)}")


def _tool(platform) -> str:
    import json

    try:
        return str(json.loads((platform.dir / "platform.json").read_text()).get("tool", ""))
    except Exception:  # noqa: BLE001  (an older manifest: the name still says the version)
        return ""


def platform_label(platform) -> str:
    tool = _tool(platform)
    mhz = getattr(platform, "clk_freq", 0) / 1e6
    return f"{platform.name} ({platform.part}, {mhz:g} MHz{', ' + tool if tool else ''})"


# -- one block ----------------------------------------------------------------------------------------


def _ssr_fft_price(fft: Any, platform) -> _Price:
    from waveflow.dsp.ssr_fft import calib

    try:
        cs = calib.csynth(fft, platform.dir)
    except LookupError as e:
        return _Price(None, "UNPRICED", "SsrFft timing record", note=str(e))
    if not cs:
        return _Price(None, "UNPRICED", "SsrFft timing record", note="the record was filed without csynth")
    counters = {"lut": cs.get("lut", 0), "ff": cs.get("ff", 0), "dsp": cs.get("dsp", 0),
                "bram": cs.get("bram_18k", 0), "uram": cs.get("uram", 0)}
    extra = {"est_clock_ns": cs["est_clock_ns"]} if "est_clock_ns" in cs else None
    return _Price(counters, "EXACT", "SsrFft timing record (csynth estimate, measured at this configuration)",
                  extra=extra, whole=True)


def _row_price(counters: dict, conf: Any) -> _Price:
    level = conf.level.value if hasattr(conf, "level") else str(conf)
    summary = getattr(conf, "summary", "")
    if level == "UNCALIBRATED":
        return _Price(None, "UNCALIBRATED", "resource model", note=summary)
    return _Price(dict(counters), level, f"resource model ({getattr(conf, 'model', '') or 'record'})",
                  note=summary)


def _class_of(node: Node):
    path = node.attrs.get("module"), node.attrs.get("class")
    if not all(path):
        return None
    try:
        return getattr(importlib.import_module(str(path[0])), str(path[1]))
    except Exception:  # noqa: BLE001  (an optional subsystem not installed)
        return None


def _sketch_price(node: Node, platform) -> _Price | None:
    """A sketch's library block: built from its parameters, then looked up.  ``None``: not a library
    block (a kind alone has nothing to look up)."""
    cls = _class_of(node)
    if cls is None:
        return None
    from waveflow.simulation.simulation import Simulation

    params = dict(node.attrs.get("params") or {})
    try:
        obj = cls(sim=Simulation(), name=node.name, **params)
    except Exception as e:  # noqa: BLE001  (the class's own check on its parameters)
        return _Price(None, "UNPRICED", "sketch parameters",
                      note=f"cannot build {cls.__name__} from the sketch's parameters: {e}")
    return _object_prices(obj, platform).get(id(obj)) or _Price(None, "UNPRICED", "resource model")


def _short(e: Exception) -> str:
    text = f"{type(e).__name__}: {e}"
    return text.split(".  ", 1)[0]


def _object_prices(top: Any, platform) -> dict[int, _Price]:
    """Every module in *top*'s tree, by ``id``: its own price.  Each module is priced alone, so one
    that cannot be (its ports not bound yet, no model) costs that module's number, not the tree's."""
    prices: dict[int, _Price] = {}

    def visit(comp: Any) -> None:
        q = f"{type(comp).__module__}.{type(comp).__qualname__}"
        fft = _ssr_fft_price(comp, platform) if q == SSR_FFT else None
        if fft is not None and fft.counters is not None:
            prices[id(comp)] = fft                    # the whole FFT, its tasks included
            return
        for child in getattr(comp, "sub_comps", {}).values():
            visit(child)
        try:
            comp.add_rm_self(platform)
            model = getattr(comp, "resource_model", None)
            if model is None:
                prices[id(comp)] = _Price(None, "UNPRICED", "resource model", note="no resource model")
                return
            prices[id(comp)] = _row_price(model.predict(comp), model.confidence(comp))
        except Exception as e:  # noqa: BLE001  (an unbound or half-built module: say why)
            prices[id(comp)] = _Price(None, "UNPRICED", "resource model", note=_short(e))
        if fft is not None and prices[id(comp)].counters is None:
            prices[id(comp)] = fft                    # unmeasured: its lookup names the command

    visit(top)
    return prices


# -- the graph ----------------------------------------------------------------------------------------


def _worst(levels: list[str]) -> str:
    return max(levels, key=LEVELS.index) if levels else "UNPRICED"


def price_graph(graph: Graph, platform: Any = DEFAULT_PLATFORM) -> Graph:
    """Put ``attrs["resources"]`` on *graph*'s blocks (in place) and return it.  *platform*: a name
    or a loaded :class:`~waveflow.calib.platform.Platform`."""
    from waveflow.hw.hw_module import HwModule

    plat = load_platform(platform) if isinstance(platform, str) else platform
    label = platform_label(plat)
    own: dict[str, _Price] = {}

    if graph.source == "sketch":
        for n in graph.nodes():
            if n is not graph.root and not n.children and n.role in ("dut", "other"):
                p = _sketch_price(n, plat)
                est = n.attrs.get("estimate")
                if est and (p is None or p.counters is None):
                    p = _estimate_price(est, p)
                if p is not None:
                    own[n.id] = p
    else:
        tops = [n for n in graph.nodes() if isinstance(n.ref, HwModule)
                and not any(isinstance(a.ref, HwModule) for a in _ancestors(graph, n))]
        for t in tops:
            prices = _object_prices(t.ref, plat)
            for n in t.walk():
                if n.role in ("dut", "other") and n.ref is not None and id(n.ref) in prices:
                    own[n.id] = prices[id(n.ref)]

    def hardware(n: Node) -> bool:
        return n.role in ("dut", "other") and not (n.attrs.get("hub") and n.id not in own)

    def total(n: Node) -> dict:
        """*n*'s hardware subtree: ``counters`` (all priced), ``measured`` (records and models only),
        ``levels``, ``unpriced`` and ``agent`` (blocks priced by an agent's estimate), ``leaves``.  A
        crossbar hub and the testbench are left to estimate_system and to the testbench."""
        t: dict[str, Any] = {"counters": {k: 0 for k in COUNTERS}, "measured": {k: 0 for k in COUNTERS},
                             "levels": [], "unpriced": [], "agent": [], "leaves": 0}

        def add(p: _Price) -> None:
            t["levels"].append(p.level)
            for k, v in (p.counters or {}).items():
                if k in COUNTERS:
                    t["counters"][k] += int(v)
                    if p.level in MODEL_LEVELS:
                        t["measured"][k] += int(v)

        p = own.get(n.id)
        if p is not None and p.whole and p.counters is not None:
            add(p)
            t["leaves"] = 1
            return t
        if p is not None:
            add(p)
            if p.level == "AGENT_ESTIMATE":
                t["agent"].append(n.name)
        for c in n.children:
            if not hardware(c):
                continue
            ct = total(c)
            for k in COUNTERS:
                t["counters"][k] += ct["counters"][k]
                t["measured"][k] += ct["measured"][k]
            for key in ("levels", "unpriced", "agent"):
                t[key] += ct[key]
            t["leaves"] += ct["leaves"]
        if not n.children:
            t["leaves"] = 1
            if p is None or p.counters is None:
                t["unpriced"].append(n.name)
                if p is None:
                    t["levels"].append("UNPRICED")
        return t

    def names(xs: list[str]) -> str:
        return ", ".join(xs[:8]) + (" ..." if len(xs) > 8 else "")

    def counts(c: dict) -> str:
        return ", ".join(f"{k} {v}" for k, v in c.items() if v) or "nothing"

    covered = {c.id for n in graph.nodes() if n.id in own and own[n.id].whole and own[n.id].counters
               for c in n.walk() if c is not n}
    for n in graph.nodes():
        if n.id in covered:
            continue
        if n.id in own and own[n.id].whole:
            n.attrs["resources"] = own[n.id].attrs(label)
        elif n.children and (hardware(n) or n is graph.root):
            tot = total(n)
            if not tot["leaves"] or not tot["levels"]:
                continue
            unpriced, agent = tot["unpriced"], tot["agent"]
            d: dict[str, Any] = {k: v for k, v in tot["counters"].items() if v}
            d["confidence"] = _worst(tot["levels"])
            d["source"] = "sum of the blocks inside"
            d["priced"] = f"{tot['leaves'] - len(unpriced)} of {tot['leaves']} blocks"
            if agent:
                d["measured"] = counts(tot["measured"])
                d["agent_estimates"] = names(agent)
                d["agent_note"] = (f"{len(agent)} of the priced blocks are agent estimates, not "
                                   f"measurements; measured is the records' part alone")
            if unpriced:
                d["unpriced"] = names(unpriced)
                d["note"] = "the unpriced blocks are missing from this total, not zero"
            if n.id in own and own[n.id].counters:
                d["own"] = counts(own[n.id].counters or {})
            d["platform"] = label
            n.attrs["resources"] = d
        elif n.id in own:
            n.attrs["resources"] = own[n.id].attrs(label)

    _system_estimate(graph, plat, label)
    return graph


def _estimate_price(est: dict, why: _Price | None) -> _Price:
    """A block priced by the agent's estimate.  *why*: what the platform said, kept on the card."""
    counters = {k: int(v) for k, v in est.items() if k in COUNTERS}
    extra = {"agent_from": est["from"], "basis": est["basis"]}
    note = f"no record priced it: {why.note}" if why is not None and why.note else ""
    return _Price(counters, "AGENT_ESTIMATE",
                  f"agent estimate ({est['from']}), written in the sketch -- not checked by Waveflow",
                  note=note, extra=extra)


def _ancestors(graph: Graph, node: Node) -> list[Node]:
    out, parts = [], node.id.split("/")
    for i in range(1, len(parts)):
        try:
            out.append(graph.node("/".join(parts[:i])))
        except KeyError:
            pass
    return out


def _system_estimate(graph: Graph, plat: Any, label: str) -> None:
    """An ``HwSystem``'s estimate (``estimate_system``) on its DUT, each row on its owner."""
    sysm = graph.root.ref
    if sysm is None or type(sysm).__name__ != "HwSystem":
        return
    dut = next((c for c in graph.root.children if c.role == "dut" and c.children), None)
    if dut is None:
        return
    try:
        from waveflow.build.system_estimate import estimate_system

        est = estimate_system(sysm, plat).to_json()
    except Exception as e:  # noqa: BLE001  (a system the estimate cannot cut: say why)
        dut.attrs["system_estimate"] = {"error": f"{type(e).__name__}: {e}", "platform": label}
        return
    named = {n.name: n for n in dut.walk()}
    edges = {e.name: e for _, e in graph.edges()}
    for row in est["rows"]:
        owner = str(row["owner"]).split(" (", 1)[0]
        cell: dict[str, Any] = {"confidence": row["level"]}
        if row["level"] != "UNCALIBRATED":
            cell.update({k: v for k, v in row["counters"].items() if v})
        else:
            cell["note"] = "no measurement of its RTL on this platform: missing from the total, not zero"
        cell["instances"] = ", ".join(i["inst"] for i in row.get("instances", []))
        cell["platform"] = label
        target = named.get(owner)
        if target is not None:
            target.attrs["system_estimate"] = cell
        elif owner in edges:
            edges[owner].attrs["system_estimate"] = cell
    total = {k: v for k, v in est["total"].items() if v}
    weakest = ", ".join(sorted({str(w["owner"]) for w in est.get("weakest", [])})[:6])
    dut.attrs["system_estimate"] = {**total, "confidence": est["level"], "weakest": weakest,
                                    "source": "estimate_system: kernels, leaves, crossbar, integration",
                                    "platform": label}
