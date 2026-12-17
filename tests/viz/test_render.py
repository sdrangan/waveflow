"""The HTML page (plans/block_diagram.md §6, phase 2): self-contained and offline, carrying the graph,
every level's view and ELK with its license; and, in a real browser, drawn without errors, opened by a
double-click, hovered, filtered by role and exported as SVG."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources
from pathlib import Path

import pytest

from waveflow.simulation.simulation import Simulation
from waveflow.viz import from_module, from_system
from waveflow.viz.render import ELK_VERSION, page_data, render_html, write_html

HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def ring_system():
    from examples.ring_stub.ring_stub import RingStub
    from waveflow.hw.harness import harness

    return from_system(harness(RingStub, workload="test"))


def _embedded(page: str) -> dict:
    m = re.search(r'<script type="application/json" id="wf-data">(.*?)</script>', page, re.DOTALL)
    assert m, "no embedded data"
    return json.loads(m.group(1).replace("<\\/", "</"))


def test_page_embeds_the_graph_and_every_level(ring_system):
    page = render_html(ring_system)
    data = _embedded(page)
    assert data == json.loads(json.dumps(page_data(ring_system)))
    assert set(data["views"]) == {"system", "system/ring_stub"}
    assert len(data["views"]["system/ring_stub"]) == 8
    assert {"driver", "sink", "kernel"} <= set(data["kinds"]["node"])


def test_page_loads_nothing_from_the_network(ring_system):
    page = render_html(ring_system)
    assert not re.search(r"<script[^>]+src=", page)
    assert not re.search(r"<link[^>]+href=", page)
    assert "@import" not in page and "url(http" not in page


def test_page_carries_elk_with_its_notice(ring_system):
    page = render_html(ring_system)
    assert f"elkjs {ELK_VERSION}" in page and "Eclipse Public License 2.0" in page
    assets = resources.files("waveflow.viz").joinpath("assets")
    elk = assets.joinpath("elk.bundled.js").read_text(encoding="utf-8")
    assert elk in page.replace("<\\/", "</") or elk.replace("</", "<\\/") in page
    assert "Eclipse Public License - v 2.0" in assets.joinpath("ELK_LICENSE.md").read_text(encoding="utf-8")
    notice = assets.joinpath("ELK_NOTICE.md").read_text(encoding="utf-8")
    assert ELK_VERSION in notice and f"tree/{ELK_VERSION}" in notice


def test_user_text_cannot_close_the_script():
    from waveflow.hw.hw_module import HwModule

    class Odd(HwModule):
        pass

    g = from_module(Odd(name="x</script><b>", sim=Simulation()))
    page = render_html(g)
    assert page.count("</script>") == 3                      # data, ELK, the page script
    assert _embedded(page)["graph"]["root"]["name"] == "x</script><b>"


def test_cli_writes_a_page_by_default(tmp_path, monkeypatch):
    from waveflow.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["diagram", "examples.ring_stub.ring_stub:RingStub", "--text"]) == 0
    (page,) = tmp_path.glob("*_diagram.html")
    assert _embedded(page.read_text(encoding="utf-8"))["graph"]["root"]["kind"] == "kernel"


def _node_playwright() -> str | None:
    node = shutil.which("node")
    if node is None:
        return None
    ok = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, check=False)
    return node if ok.returncode == 0 else None


def test_the_page_works_in_a_browser(tmp_path, ring_system):
    """Drawn with no error and no request leaving the page; hover shows a card; double-click opens the
    composite and the breadcrumb follows; Escape goes back; hiding a role removes its blocks; the
    level exports as a standalone SVG."""
    node = _node_playwright()
    if node is None:
        pytest.skip("needs node with playwright (preinstalled in the cloud container)")
    page = write_html(ring_system, tmp_path / "ring.html")
    run = subprocess.run([node, str(HERE / "browser_smoke.js"), str(page), "system/ring_stub",
                          "system/s_in_driver"], capture_output=True, text=True, timeout=180,
                         check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == [] and out["pageError"] is None, out["errors"]
    assert out["network"] == []
    assert out["firstLevel"] == "system"
    assert sorted(out["topNodes"]) == ["system/m_out_sink", "system/m_status_sink", "system/ring_stub",
                                       "system/s_in_driver"]
    assert out["topEdges"] == 3
    assert "ring_stub" in out["card"] and "3 blocks, 8 links" in out["card"]
    assert sorted(out["innerNodes"]) == ["system/ring_stub/k", "system/ring_stub/mux", "system/ring_stub/post"]
    assert out["innerEdges"] == 8
    assert sorted(out["innerTerms"]) == ["m_out", "m_status", "s_in"]
    assert [c for c in out["crumbs"] if c != "\u203a"] == ["HwSystem", "ring_stub"]
    assert out["tbShownAfterHide"] == 0
    assert out["svg"].startswith("<svg") and "<style" in out["svg"] and "ring_stub" in out["svg"]
