"""Phase 4 of plans/block_diagram.md: the proposed architecture (a sketch) against the built one."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from waveflow.mcp.diagram_tools import waveflow_diagram
from waveflow.viz import from_sketch
from waveflow.viz.diff import diff_graphs
from waveflow.viz.render import write_html
from waveflow.viz.target import diagram_command, load_graph

from .test_render import _node_playwright

HERE = Path(__file__).resolve().parent
GUIDE = HERE.parents[1] / "docs" / "guide" / "ai_tooling" / "diagrams.md"
RING = "examples.ring_stub.ring_stub:RingStub"

#: ring_stub as an architect would have proposed it, written by hand from its description.
RING_SKETCH = """
title: Ring stub, as proposed
dut:
  blocks:
    mux: kernel
    k: kernel
    post: kernel
links:
  - post -> mux : Feedback
  - post -> mux : Credit
  - mux -> k : Words
  - mux -> post : Tag
  - k -> post : Words
"""


@pytest.fixture(scope="module")
def ring():
    return load_graph(RING)


def statuses(d) -> dict[tuple[str, str], str]:
    return {(it.what, it.path): it.status for it in d.items}


def test_a_hand_written_sketch_of_ring_stub_matches_its_build_exactly(ring) -> None:
    d = diff_graphs(from_sketch(RING_SKETCH), ring)
    assert d.exact, d.summary()
    assert d.counts() == {"block": {"same": 3}, "link": {"same": 5}}
    assert "matches the sketch exactly" in d.summary()


def test_a_link_left_out_of_the_sketch_is_reported_as_added_in_the_build(ring) -> None:
    d = diff_graphs(from_sketch(RING_SKETCH.replace("  - mux -> post : Tag\n", "")), ring)
    assert not d.exact
    assert d.counts() == {"block": {"same": 3}, "link": {"same": 4, "added": 1}}
    assert statuses(d)[("link", "mux -> post")] == "added"
    added = [e for _, e in d.merged.edges() if e.attrs.get("diff") == "added"]
    assert [e.name for e in added] == ["tag_if"]


def test_a_renamed_block_is_reported_as_a_rename(ring) -> None:
    d = diff_graphs(from_sketch(RING_SKETCH.replace("mux", "arb")), ring)
    assert d.counts() == {"block": {"same": 2, "renamed": 1}, "link": {"same": 5}}
    mux = d.merged.node(d.merged.root.id + "/mux")
    assert mux.attrs["diff"] == "renamed" and mux.attrs["sketch_name"] == "arb"


def test_a_rename_is_found_beside_other_changes(ring) -> None:
    """Renamed, one link dropped and a block added in the sketch: the rename still matches by its
    neighbours, and the sketch's extra block and link are drawn into the build as ghosts."""
    sketch = (RING_SKETCH.replace("mux", "arb").replace("  - arb -> post : Tag\n", "")
              .replace("    post: kernel\n", "    post: kernel\n    dbg: kernel\n")
              + "  - k -> dbg : Words\n")
    d = diff_graphs(from_sketch(sketch), ring)
    st = statuses(d)
    assert st[("block", "mux")] == "renamed"
    assert st[("block", "dbg")] == "removed" and st[("link", "k -> dbg")] == "removed"
    assert st[("link", "mux -> post")] == "added"
    root = d.merged.root
    ghost = root.child("dbg")
    assert ghost is not None and ghost.attrs["diff"] == "removed"
    ghosts = [e for e in root.edges if e.attrs.get("diff") == "removed"]
    assert len(ghosts) == 1 and d.merged.port_owner()[ghosts[0].dst] is ghost


def test_a_block_of_another_kind_is_changed(ring) -> None:
    d = diff_graphs(from_sketch(RING_SKETCH.replace("    k: kernel", "    k: memory")), ring)
    assert statuses(d)[("block", "k")] == "changed"


def guide_sketch() -> str:
    m = re.search(r"```yaml\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    assert m
    return m.group(1)


def test_nested_levels_and_the_sketch_against_itself() -> None:
    y = guide_sketch()
    assert diff_graphs(from_sketch(y), from_sketch(y)).exact
    built = (y.replace("power_cfar", "cfar").replace("  - q -> xbar\n", "")
             .replace("        dop_fft: {lib: SsrFft, L: 256}\n",
                      "        dop_fft: {lib: SsrFft, L: 256}\n        win: kernel\n")
             .replace("  - rd -> dop_fft : Columns", "  - rd -> win : Columns\n  - win -> dop_fft : Columns"))
    d = diff_graphs(from_sketch(y), from_sketch(built))
    st = statuses(d)
    assert st[("block", "dut/dev2/cfar")] == "renamed"
    assert st[("block", "dut/dev2/win")] == "added"
    assert st[("link", "dut/dev2: rd -> dop_fft")] == "removed"
    assert st[("link", "dut: dev2.q_xbar -> xbar.q")] == "removed"     # said by the port it left by
    assert d.counts()["link"] == {"same": 10, "added": 2, "removed": 2}


def test_a_library_class_that_differs_is_changed() -> None:
    y = guide_sketch()
    d = diff_graphs(from_sketch(y), from_sketch(y.replace("wr: MemWStream", "wr: MemRStream")))
    assert statuses(d)[("block", "dut/dev1/wr")] == "changed"


def test_the_cli_and_the_mcp_tool(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ring.yaml").write_text(RING_SKETCH.replace("mux", "arb"), encoding="utf-8")
    r = diagram_command(RING, against="ring.yaml")
    assert r["written"].endswith("_diff.html")
    assert r["diff"]["counts"]["block"] == {"same": 2, "renamed": 1}
    assert "diff_counts" in Path(r["written"]).read_text(encoding="utf-8")
    m = waveflow_diagram(target=RING, against=RING_SKETCH, out=str(tmp_path / "m.html"))
    assert m["diff"]["exact"] is True


def test_the_diff_page_in_a_browser(tmp_path, ring) -> None:
    node = _node_playwright()
    if node is None:
        pytest.skip("needs node with playwright (preinstalled in the cloud container)")
    sketch = (RING_SKETCH.replace("mux", "arb").replace("  - arb -> post : Tag\n", "")
              .replace("    post: kernel\n", "    post: kernel\n    dbg: kernel\n") + "  - k -> dbg : Words\n")
    page = write_html(diff_graphs(from_sketch(sketch), ring).merged, tmp_path / "diff.html")
    run = subprocess.run([node, str(HERE / "browser_diff.js"), str(page)], capture_output=True,
                         text=True, timeout=180, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == [] and out["pageError"] is None
    c = out["counts"]
    assert (c["node-renamed"], c["node-removed"], c["node-same"]) == (1, 1, 2)
    assert (c["edge-added"], c["edge-removed"], c["edge-same"]) == (1, 1, 4)
    assert "sketch vs build" in out["legend"].lower() and "only in the sketch" in out["legend"]
    assert "sketch: arb" in out["renamedLabel"]


def test_the_guides_example_output_is_what_the_command_prints(ring) -> None:
    text = GUIDE.read_text(encoding="utf-8")
    shown = re.search(r"--against ring.yaml --text\n```\n\n```text\n(.*?)```", text, re.DOTALL)
    assert shown
    sketch = RING_SKETCH.replace("mux", "arb").replace("  - arb -> post : Tag\n", "")
    assert diff_graphs(from_sketch(sketch), ring).summary() == shown.group(1).rstrip("\n")
