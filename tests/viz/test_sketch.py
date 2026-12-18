"""Phase 3 of plans/block_diagram.md: sketches -- an architecture as YAML, drawn before any code."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from waveflow.mcp.diagram_tools import waveflow_diagram, waveflow_diagram_kinds
from waveflow.viz import SketchError, from_sketch, view
from waveflow.viz.graph import Graph
from waveflow.viz.kinds import edge_kind, resolve_name
from waveflow.viz.target import diagram_command

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs" / "guide" / "ai_tooling" / "diagrams.md"


def guide_sketch() -> str:
    """The radar sketch on the guide page: the first ```yaml block."""
    m = re.search(r"```yaml\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    assert m, "the guide page has no yaml sketch"
    return m.group(1)


def test_the_guides_sketch_draws_with_no_warning() -> None:
    g = from_sketch(guide_sketch())
    assert g.source == "sketch" and g.title == "Radar range-Doppler"
    assert g.warnings == []
    roles = {n.name: n.role for n in g.nodes()}
    assert roles["dut"] == "dut" and roles["range_fft"] == "dut"
    assert roles["host"] == "testbench"
    assert roles["target"] == roles["air"] == "environment"
    kinds = {n.name: n.kind for n in g.nodes()}
    assert kinds["range_fft"] == "library_kernel" and kinds["wr"] == "mem_adaptor"
    assert kinds["rfdc"] == "rf_adaptor" and kinds["q"] == "host_view"
    assert kinds["ct_buf"] == "memory"
    assert g.node("system/dut/xbar").attrs.get("hub") is True
    assert g.node("system/dut/dev1/range_fft").attrs["params"] == {"L": 1024}
    assert g.node("system/dut/dev1/range_fft").attrs["class"] == "SsrFft"
    edges = {e.name: (holder.id, e.kind, e.label) for holder, e in g.edges()}
    assert edges["rfdc-range_fft"] == ("system/dut/dev1", "stream", "Samples")
    assert edges["air-rfdc"][:2] == ("system", "rf_samples")
    assert edges["wr-xbar"][:2] == ("system/dut", "crossbar")     # a bare link to a crossbar
    assert [grp.members for grp in g.groups] == [["system/dut"]]


def test_boundary_ports_get_short_names() -> None:
    g = from_sketch(guide_sketch())
    top = {(ve.dst.child, ve.dst.port) for ve in view(g).edges}
    assert ("dut", "air") in top and ("dut", "host") in top
    inside = {(ve.src.child, ve.src.port) for ve in view(g, "system/dut").edges}
    assert ("dev2", "rd_xbar") in inside and ("dev2", "q_xbar") in inside   # two "xbar"s told apart
    assert ("dev1", "xbar") in inside


def test_the_guides_sketch_round_trips_through_json() -> None:
    g = from_sketch(guide_sketch())
    back = Graph.from_json(g.to_json())
    assert back.to_dict() == g.to_dict()


def test_every_name_the_guide_uses_resolves() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if "any node kind" in line)
    for name in re.findall(r"`(\w+)`", row.split("any node kind", 1)[1]):
        resolve_name(name)
    para = text.split("A label that is an edge kind", 1)[1].split("sets the link", 1)[0]
    for name in re.findall(r"`(\w+)`", para):
        edge_kind(name)


def test_every_problem_is_reported_at_once_with_close_names() -> None:
    sketch = """
dut:
  blocks:
    k: {lib: SsrFt}
    m: memory
  colour: red
links:
  - k -> m : axi_mm
  - m -> zz
"""
    with pytest.raises(SketchError) as e:
        from_sketch(sketch)
    problems = e.value.problems
    assert any("SsrFt" in p and "SsrFft" in p for p in problems)
    assert any("colour" in p for p in problems)
    assert any("'zz'" in p for p in problems)
    assert not any("'k'" in p and "no such block" in p for p in problems), "a failed block cascades"


def test_a_kernel_on_memory_warns_of_a_missing_adaptor() -> None:
    g = from_sketch({"dut": {"blocks": {"k": "kernel", "m": "memory"}}, "links": ["k -> m : axi_mm"]})
    assert len(g.warnings) == 1 and "adaptor" in g.warnings[0]
    ok = from_sketch({"dut": {"blocks": {"k": "kernel", "r": "MemRStream", "m": "memory"},
                              "crossbar": "x"},
                      "links": ["r -> k : Samples", "r -> x", "x -> m"]})
    assert ok.warnings == []


def test_an_unknown_parameter_warns() -> None:
    g = from_sketch({"dut": {"blocks": {"f": {"lib": "SsrFft", "Lx": 4}}}})
    assert any("Lx" in w and "SsrFft" in w for w in g.warnings)


def test_links_in_every_spelling() -> None:
    g = from_sketch("""
dut:
  devices:
    a: {blocks: {src: kernel}}
    b: {blocks: {src: kernel, dst: kernel}, links: [src -> dst]}
links:
  - {from: a/src, to: b/dst.in0, label: Words}
  - a/src.irq -> b/dst : irq
""")
    edges = {(e.src, e.dst, e.kind) for _, e in g.edges()}
    assert ("system/dut/a/src/dst", "system/dut/b/dst/in0", "stream") in edges
    assert ("system/dut/a/src/irq", "system/dut/b/dst/src", "irq") in edges
    assert ("system/dut/b/src/dst", "system/dut/b/dst/src", "stream") in edges  # local name first


def test_an_ambiguous_name_is_an_error() -> None:
    with pytest.raises(SketchError, match="ambiguous"):
        from_sketch({"dut": {"devices": {"a": {"blocks": {"k": "kernel"}},
                                         "b": {"blocks": {"k": "kernel"}}}},
                     "links": ["k -> k"]})


def test_a_composite_block_has_children() -> None:
    g = from_sketch({"dut": {"blocks": {"rx": {"kind": "kernel", "children": {"a": "kernel", "b": "kernel"},
                                               "links": ["a -> b : X"]}}}})
    rx = g.node("system/dut/rx")
    assert [c.name for c in rx.children] == ["a", "b"] and len(rx.edges) == 1


def test_the_cli_draws_a_sketch_file_and_a_saved_graph(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "radar.yaml").write_text(guide_sketch(), encoding="utf-8")
    r = diagram_command("radar.yaml")
    assert r["written"].endswith("radar_diagram.html") and r["warnings"] == []
    assert "Radar range-Doppler" in Path(r["written"]).read_text(encoding="utf-8")
    r = diagram_command("radar.yaml", out="radar.json")
    saved = json.loads(Path(r["written"]).read_text(encoding="utf-8"))
    assert saved["source"] == "sketch"
    r = diagram_command("radar.json", out="again.html")
    assert "outline" in r and Path(r["written"]).exists()
    bad = diagram_command(sketch="dut: {blocks: {k: Kernl}}")
    assert bad["error"] and any("kernel" in p for p in bad["problems"])


def test_the_mcp_tools(tmp_path) -> None:
    kinds = waveflow_diagram_kinds()
    libs = {c for k in kinds["node_kinds"] for c in k.get("library", [])}
    assert {"SsrFft", "MemRStream", "Rfdc"} <= libs
    assert any(k["name"] == "crossbar" and k.get("hub") for k in kinds["edge_kinds"])
    r = waveflow_diagram(sketch=guide_sketch(), out=str(tmp_path / "r.html"))
    assert Path(r["written"]).exists() and r["warnings"] == []
    with pytest.raises(ValueError, match="SsrFft"):
        waveflow_diagram(sketch="dut: {blocks: {f: SsrFt}}", out=str(tmp_path / "x.html"))
    with pytest.raises(ValueError, match="exactly one"):
        waveflow_diagram()


def test_the_diagram_skills_sketch_draws_with_no_warning() -> None:
    """The sketch the waveflow-diagram skill shows agents as their template."""
    skill = REPO / "waveflow" / "skills" / "waveflow-diagram" / "SKILL.md"
    m = re.search(r"```yaml\n(.*?)```", skill.read_text(encoding="utf-8"), re.DOTALL)
    assert m, "the skill has no yaml sketch"
    g = from_sketch(m.group(1))
    assert g.warnings == [] and g.title == "Radar range-Doppler"
    text = skill.read_text(encoding="utf-8")
    kinds_line = text.split("or a kind (", 1)[1].split(")", 1)[0]
    for name in re.findall(r"`(\w+)`", kinds_line):
        resolve_name(name)


TRY_DIR = Path(__file__).resolve().parents[2] / "docs" / "gettingstarted" / "try"


def test_the_try_it_pages_diagram_is_current_and_draws_with_no_warning() -> None:
    """docs/gettingstarted/diagram.md shows chest_diagram.html, drawn from chest_sketch.yaml beside it.  The page is
    committed so github.io can serve it; redraw it after changing the sketch or the renderer with
    ``waveflow diagram docs/gettingstarted/try/chest_sketch.yaml --no-price -o docs/gettingstarted/try/chest_diagram.html``."""
    from waveflow.viz.render import render_html

    g = from_sketch(TRY_DIR / "chest_sketch.yaml")
    assert g.warnings == []
    kinds = {n.name: n.kind for n in g.nodes()}
    assert kinds["fft"] == "library_kernel" and kinds["kr_interp"] == "kernel"
    assert kinds["taps"] == "host_view" and kinds["rfdc"] == "rf_adaptor"
    committed = (TRY_DIR / "chest_diagram.html").read_text(encoding="utf-8")
    assert render_html(g) == committed, (
        "docs/gettingstarted/try/chest_diagram.html is stale: redraw it (see this test's docstring)")
