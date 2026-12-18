"""The interactive activity timeline (waveflow/viz/timeline.py; plans/activity_trace.md stage 3)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from waveflow.utils.activity import ActivityTrace, Lane
from waveflow.viz.timeline import page_data, render_timeline, timeline_command

HERE = Path(__file__).parent


def _trace(source: str, shift: float = 0.0) -> ActivityTrace:
    tr = ActivityTrace(clock_hz=250e6, source=source)
    tr.add(Lane("top.k.s_in", "transfer", source, [(0 + shift, 4 + shift), (10 + shift, 14 + shift)],
                [{"nwords": 4}, {"nwords": 4, "stalled": True}]))
    tr.add(Lane("top.k", "firing", source, [(0 + shift, 20 + shift)], [{"occurrence": 0}]))
    return tr


@pytest.fixture(scope="module")
def poly(tmp_path_factory):
    from examples.snippets.timing.activity_overlay import poly_traces

    return poly_traces(tmp_path_factory.mktemp("poly"))


def test_each_pysim_lane_sits_above_its_rtl_twin():
    data = page_data([_trace("pysim"), _trace("rtl", 3)])
    assert [(ln["path"], ln["source"]) for ln in data["lanes"]] == [
        ("top.k.s_in", "pysim"), ("top.k.s_in", "rtl"), ("top.k", "pysim"), ("top.k", "rtl")]
    assert data["lanes"][0]["colour"] == data["lanes"][1]["colour"] != data["lanes"][2]["colour"]
    assert data["sources"] == ["pysim", "rtl"] and data["range"] == [0.0, 24.0]


def test_a_spec_names_a_lane_no_trace_has():
    with pytest.raises(KeyError, match="nope"):
        page_data([_trace("pysim")], spec=[("x", "nope", "#000")])


def test_the_page_is_offline_and_script_safe():
    tr = _trace("pysim")
    tr.lanes["top.k"].info[0]["note"] = "</script><script>alert(1)</script>"
    page = render_timeline([tr], title="a <b> title")
    assert "@@" not in page
    assert "<title>a &lt;b&gt; title</title>" in page
    assert page.count("</script>") == 2          # the data and the app, and nothing a lane carries
    assert not re.search(r"""(src|href)=["']?https?:""", page)
    data = re.search(r'<script type="application/json" id="tl-data">(.*?)</script>', page, re.DOTALL).group(1)
    assert json.loads(data.replace("<\\/", "</"))["lanes"][1]["info"][0]["note"].startswith("</script>")


def test_the_command_draws_saved_files(tmp_path):
    a, b = tmp_path / "run_pysim.json", tmp_path / "run_rtl.json"
    _trace("pysim").save(a)
    _trace("rtl", 2).save(b)
    got = timeline_command([str(a), str(b)])
    assert got["written"].endswith("run_pysim.html") and Path(got["written"]).exists()
    assert got["lanes"] == 4 and got["sources"] == ["pysim", "rtl"]


def test_the_cli_and_the_mcp_tool(tmp_path):
    from waveflow.cli import main
    from waveflow.mcp.diagram_tools import waveflow_timeline

    a = tmp_path / "t.json"
    _trace("pysim").save(a)
    assert main(["timeline", str(a), "-o", str(tmp_path / "cli.html"), "--text"]) == 0
    assert (tmp_path / "cli.html").exists()
    got = waveflow_timeline([str(a)], out=str(tmp_path / "mcp.html"), title="t")
    assert Path(got["written"]).exists() and "next" in got


def _node_playwright() -> str | None:
    node = shutil.which("node")
    if node is None:
        return None
    ok = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, check=False)
    return node if ok.returncode == 0 else None


def test_the_page_works_in_a_browser(tmp_path, poly):
    """The poly accelerator, pysim beside the RTL of the committed waveform: drawn with no error and no
    request leaving the page; zooming in draws boxes; hovering an RTL message shows its pysim twin;
    shift-drag measures; the filters take lanes away."""
    node = _node_playwright()
    if node is None:
        pytest.skip("needs node with playwright (preinstalled in the cloud container)")
    py, rtl = poly
    from waveflow.viz.timeline import write_timeline

    page = write_timeline([py, rtl], tmp_path / "poly.html", title="poly")
    path = rtl.lane("m_out").path
    run = subprocess.run([node, str(HERE / "browser_timeline.js"), str(page), path, "38", "62", "46.5"],
                         capture_output=True, text=True, timeout=180, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == [] and out["pageError"] is None, out["errors"]
    assert out["network"] == []
    total = len(py.lanes) + len(rtl.lanes)
    assert out["lanes"] == total
    assert out["fitMode"] != "box" and out["zoomMode"] == "box"
    assert "pysim" in out["card"] and "RTL" in out["card"]
    assert out["measure"] is not None and float(out["measure"]) > 0
    assert out["filtered"] == 2
    assert out["pysimOnly"] == len(py.lanes)
