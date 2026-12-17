"""Phase 6 of plans/block_diagram.md: an agent's estimate in a sketch, priced as AGENT_ESTIMATE."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from waveflow.viz import SketchError, from_sketch
from waveflow.viz.pricing import DEFAULT_PLATFORM, LEVELS, load_platform, price_graph
from waveflow.viz.render import write_html

from .test_render import _node_playwright

HERE = Path(__file__).resolve().parent
PRACH = HERE / "prach_sketch.yaml"
DEV = "system/dut/prach"


@pytest.fixture(scope="module")
def platform():
    return load_platform(DEFAULT_PLATFORM)


@pytest.fixture(scope="module")
def prach(platform):
    return price_graph(from_sketch(PRACH), platform)


def one_block(estimate, **block) -> str:
    spec = {"kind": "kernel", "estimate": estimate, **block}
    return json.dumps({"dut": {"devices": {"dev": {"blocks": {"k": spec}}}}})


def test_the_level_sits_between_the_models_and_the_gaps() -> None:
    assert LEVELS.index("EXTRAPOLATED") < LEVELS.index("AGENT_ESTIMATE") < LEVELS.index("UNCALIBRATED")


def test_an_estimate_parses_onto_the_block() -> None:
    g = from_sketch(one_block({"dsp": 4, "lut": 900, "from": "guess", "basis": "a complex multiply"}))
    assert g.warnings == []
    est = g.node("system/dut/dev/k").attrs["estimate"]
    assert est == {"dsp": 4, "lut": 900, "from": "guess", "basis": "a complex multiply"}
    assert "estimate" not in g.node("system/dut/dev/k").attrs.get("params", {})


@pytest.mark.parametrize("estimate, message", [
    ({"dps": 4, "from": "guess", "basis": "x"}, "did you mean dsp"),
    ({"dsp": 2.5, "from": "guess", "basis": "x"}, "whole number"),
    ({"dsp": -1, "from": "guess", "basis": "x"}, "whole number"),
    ({"dsp": True, "from": "guess", "basis": "x"}, "whole number"),
    ({"from": "guess", "basis": "x"}, "has no numbers"),
    ({"dsp": 4, "from": "hunch", "basis": "x"}, "measured"),
    ({"dsp": 4, "basis": "x"}, "measured"),
    ({"dsp": 4, "from": "guess"}, "needs a basis"),
    ({"dsp": 4, "from": "guess", "basis": "  "}, "needs a basis"),
    ("lots", "estimate"),
])
def test_each_mistake_is_an_error(estimate, message) -> None:
    with pytest.raises(SketchError, match=message):
        from_sketch(one_block(estimate))


def test_every_mistake_is_reported_at_once() -> None:
    sk = {"dut": {"devices": {"dev": {"blocks": {
        "a": {"kind": "kernel", "estimate": {"dsp": -1, "from": "guess", "basis": "x"}},
        "b": {"kind": "kernel", "estimate": {"dsp": 1, "from": "?", "basis": "x"}},
        "c": {"kind": "nosuchkind"},
    }}}}}
    with pytest.raises(SketchError) as e:
        from_sketch(json.dumps(sk))
    text = str(e.value)
    assert "'a'" in text and "'b'" in text and "nosuchkind" in text


def test_an_estimate_on_a_composite_is_an_error() -> None:
    sk = {"dut": {"devices": {"dev": {"blocks": {"pipe": {
        "kind": "kernel", "children": {"s1": "kernel"},
        "estimate": {"dsp": 4, "from": "guess", "basis": "x"}}}}}}}
    with pytest.raises(SketchError, match="not on the composite"):
        from_sketch(json.dumps(sk))


def test_a_memory_takes_an_estimate_in_the_mapping_form(platform) -> None:
    sk = {"dut": {"memories": {"ct_buf": {"kind": "memory", "estimate": {
        "uram": 16, "from": "model", "basis": "1 Mb corner-turn buffer in 288 Kb URAMs"}}}}}
    g = price_graph(from_sketch(json.dumps(sk)), platform)
    r = g.node("system/dut/ct_buf").attrs["resources"]
    assert r["confidence"] == "AGENT_ESTIMATE" and r["uram"] == 16 and r["agent_from"] == "model"


def test_the_prach_sketch_prices_records_estimates_and_gaps(prach) -> None:
    assert prach.warnings == []
    res = {n.name: n.attrs.get("resources", {}) for n in prach.nodes()}
    fwd = res["fwd_fft"]
    assert fwd["confidence"] == "EXACT" and fwd["dsp"] == 48 and fwd["bram"] == 60
    inv = res["inv_fft"]
    assert inv["confidence"] == "AGENT_ESTIMATE" and inv["agent_from"] == "measured"
    assert "the inverse assumed the same" in inv["basis"]
    assert "no record priced it" in inv["note"] and "no measured timing" in inv["note"]
    for name in ("front", "zc_mult", "pdp_detect"):
        assert res[name]["confidence"] == "AGENT_ESTIMATE" and res[name]["agent_from"] == "guess"
    assert "dsp" not in res["rfdc"] and "dsp" not in res.get("q", {})
    dev = prach.node(DEV).attrs["resources"]
    assert dev["confidence"] == "UNPRICED"
    assert dev["agent_estimates"] == "front, zc_mult, inv_fft, pdp_detect"
    assert dev["measured"] == "lut 22216, ff 25689, dsp 48, bram 60"
    assert dev["dsp"] == 48 + 16 + 12 + 48 + 8
    assert "agent estimates" in dev["agent_note"]


def test_a_composite_of_records_and_estimates_reads_agent_estimate(platform) -> None:
    sk = {"dut": {"devices": {"dev": {"blocks": {
        "fft": {"lib": "SsrFft", "L": 1024},
        "k": {"kind": "kernel", "estimate": {"dsp": 4, "from": "guess", "basis": "x"}}}}}}}
    g = price_graph(from_sketch(json.dumps(sk)), platform)
    dev = g.node("system/dut/dev").attrs["resources"]
    assert dev["confidence"] == "AGENT_ESTIMATE" and dev["dsp"] == 52 and dev["agent_estimates"] == "k"


def record_and_estimate() -> str:
    return json.dumps({"dut": {"devices": {"dev": {"blocks": {"fft": {
        "lib": "SsrFft", "L": 1024,
        "estimate": {"dsp": 40, "from": "guess", "basis": "my own count"}}}}}}})


def test_a_record_stays_the_price_and_the_estimate_is_kept_beside_it(platform) -> None:
    g = price_graph(from_sketch(record_and_estimate()), platform)
    fft = g.node("system/dut/dev/fft")
    assert g.warnings == []
    assert fft.attrs["resources"]["confidence"] == "EXACT" and fft.attrs["resources"]["dsp"] == 48
    assert fft.attrs["estimate"]["dsp"] == 40
    dev = g.node("system/dut/dev").attrs["resources"]
    assert dev["confidence"] == "EXACT" and "agent_estimates" not in dev


def _card(tmp_path, graph, level, node_id):
    node = _node_playwright()
    if node is None:
        pytest.skip("needs node with playwright (preinstalled in the cloud container)")
    page = write_html(graph, tmp_path / "page.html")
    run = subprocess.run([node, str(HERE / "browser_card.js"), str(page), level, node_id],
                         capture_output=True, text=True, timeout=180, check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == []
    return out


def test_the_card_shows_the_agents_estimate(tmp_path, prach) -> None:
    out = _card(tmp_path, prach, DEV, f"{DEV}/zc_mult")
    assert "AGENT ESTIMATE" in out["card"] and "conf-AGENT_ESTIMATE" in out["conf"]
    assert "guess" in out["card"] and "ZC ROM" in out["card"]


def test_the_card_shows_a_record_and_the_estimate_beside_it(tmp_path, platform) -> None:
    g = price_graph(from_sketch(record_and_estimate()), platform)
    out = _card(tmp_path, g, "system/dut/dev", "system/dut/dev/fft")
    assert "EXACT" in out["card"] and "22216" in out["card"]
    assert "Agent estimate (not used" in out["card"] and "my own count" in out["card"]


def test_the_mcp_tool_draws_a_sketch_without_resources_unless_asked(tmp_path) -> None:
    from waveflow.mcp.diagram_tools import waveflow_diagram

    plain = waveflow_diagram(sketch=str(PRACH), out=str(tmp_path / "plain.html"))
    assert "resources" not in plain
    assert '"agent_from"' not in Path(plain["written"]).read_text(encoding="utf-8")
    priced = waveflow_diagram(sketch=str(PRACH), out=str(tmp_path / "priced.html"), price=True)
    assert priced["resources"]["confidence"] == "UNPRICED"
    assert '"agent_from"' in Path(priced["written"]).read_text(encoding="utf-8")
