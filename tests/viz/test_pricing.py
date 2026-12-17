"""Phase 5 of plans/block_diagram.md: planning numbers and resources on the blocks."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from waveflow.viz import from_module, from_sketch, to_graph
from waveflow.viz.pricing import DEFAULT_PLATFORM, load_platform, price_graph
from waveflow.viz.render import write_html
from waveflow.viz.target import diagram_command

from .test_render import _node_playwright

HERE = Path(__file__).resolve().parent
GUIDE = HERE.parents[1] / "docs" / "guide" / "ai_tooling" / "diagrams.md"


@pytest.fixture(scope="module")
def platform():
    return load_platform(DEFAULT_PLATFORM)


def guide_sketch() -> str:
    m = re.search(r"```yaml\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL)
    assert m
    return m.group(1)


def res(g, node_id: str) -> dict:
    return g.node(node_id).attrs["resources"]


def test_a_library_block_with_a_record_is_priced_from_it(platform) -> None:
    from waveflow.dsp.ssr_fft import calib
    from waveflow.dsp.ssr_fft.hw import SsrFft
    from waveflow.simulation.simulation import Simulation

    g = price_graph(from_sketch({"dut": {"blocks": {"f": {"lib": "SsrFft", "L": 1024}}}}), platform)
    r = res(g, "system/dut/f")
    cs = calib.csynth(SsrFft(sim=Simulation(), name="f", L=1024), platform.dir)
    assert r["confidence"] == "EXACT"
    assert (r["lut"], r["ff"], r["dsp"], r["bram"]) == (cs["lut"], cs["ff"], cs["dsp"], cs["bram_18k"])
    assert r["est_clock_ns"] == cs["est_clock_ns"]
    # Every number names its platform, part, clock and tool version.
    assert DEFAULT_PLATFORM in r["platform"] and "250 MHz" in r["platform"] and "2025.1" in r["platform"]


def test_a_configuration_the_platform_has_not_measured_is_unpriced_not_guessed(platform) -> None:
    g = price_graph(from_sketch({"dut": {"blocks": {"f": {"lib": "SsrFft", "L": 4096},
                                                    "g": {"lib": "SsrFft", "L": 1000}}}}), platform)
    f, h = res(g, "system/dut/f"), res(g, "system/dut/g")
    assert f["confidence"] == "UNPRICED" and "ssr_fft_calibrate" in f["note"]
    assert not any(k in f for k in ("lut", "ff", "dsp", "bram"))
    assert h["confidence"] == "UNPRICED" and "power of 4" in h["note"]


def test_a_block_priced_by_its_resource_model(platform) -> None:
    from waveflow.calib.resource_model import compose
    from waveflow.simulation.simulation import Simulation
    from waveflow.streams.arbiter import StreamArbiter

    g = price_graph(from_sketch({"dut": {"blocks": {"a": "StreamArbiter"}}}), platform)
    arb = StreamArbiter(sim=Simulation(), name="a")
    arb.add_rm(platform)
    want = compose(arb)
    r = res(g, "system/dut/a")
    assert r["confidence"] == want.level.value == "EXACT"
    assert (r["lut"], r["ff"]) == (want.total["lut"], want.total["ff"])


def test_a_composite_sums_what_is_priced_and_names_what_is_not(platform) -> None:
    g = price_graph(from_sketch(guide_sketch()), platform)
    fft1, fft2, dut = (res(g, "system/dut/dev1/range_fft"), res(g, "system/dut/dev2/dop_fft"),
                       res(g, "system/dut"))
    assert fft1["confidence"] == fft2["confidence"] == "EXACT"
    for k in ("lut", "ff", "dsp", "bram"):
        assert dut[k] == fft1[k] + fft2[k]
    assert dut["confidence"] == "UNPRICED"           # the weakest part: a kernel with no class yet
    assert dut["priced"] == "2 of 8 blocks"
    assert "power_cfar" in dut["unpriced"] and "missing from this total" in dut["note"]
    assert res(g, "system")["lut"] == dut["lut"]
    # The testbench and the environment are not hardware: nothing on them.
    assert all("resources" not in g.node(f"system/{n}").attrs for n in ("host", "target", "air"))


def test_a_built_fft_is_priced_whole(platform) -> None:
    from waveflow.dsp.ssr_fft.hw import SsrFft
    from waveflow.simulation.simulation import Simulation

    g = price_graph(from_module(SsrFft(sim=Simulation(), name="fft", L=1024)), platform)
    r = g.root.attrs["resources"]
    assert r["confidence"] == "EXACT" and r["lut"] > 0
    assert "unpriced" not in r                       # its tasks are inside the record
    assert all("resources" not in c.attrs for c in g.root.walk() if c is not g.root)


def test_a_built_system_carries_estimate_system(platform) -> None:
    from examples.markov.markov import default_jobs, markov_system
    from waveflow.build.system_estimate import estimate_system

    sysm = markov_system(default_jobs(), link="mm")
    g = price_graph(to_graph(sysm), platform)
    dut = g.root.child("markov_dut")
    want = estimate_system(sysm, platform).to_json()
    got = dut.attrs["system_estimate"]
    assert got["confidence"] == want["level"]
    assert {k: v for k, v in want["total"].items() if v} == {k: got[k] for k in want["total"] if k in got}
    owners = {str(r["owner"]).split(" (", 1)[0] for r in want["rows"]}
    placed = {n.name for n in dut.walk() if "system_estimate" in n.attrs and n is not dut}
    placed |= {e.name for _, e in g.edges() if "system_estimate" in e.attrs}
    assert owners - {"system integration"} <= placed
    # Every block of the DUT says something: a number, or why there is none.
    leaves = [n for n in dut.walk() if not n.children and not n.attrs.get("hub")]
    assert leaves and all("resources" in n.attrs for n in leaves)
    assert "resources" not in g.root.child("host").attrs


def test_the_cli_prices_by_default(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "radar.yaml").write_text(guide_sketch(), encoding="utf-8")
    r = diagram_command("radar.yaml", out="radar.json")
    saved = json.loads(Path(r["written"]).read_text(encoding="utf-8"))
    assert r["resources"]["priced"] == "2 of 8 blocks"
    assert "resources" in saved["root"]["attrs"]
    r = diagram_command("radar.yaml", out="plain.json", price=False)
    assert "resources" not in r
    r = diagram_command("radar.yaml", out="other.json", platform="no_such_platform_x")
    assert "resources" not in r
    assert any("not priced" in w and DEFAULT_PLATFORM in w for w in r["warnings"])   # the known ones


def test_an_unknown_platform_is_refused_not_created() -> None:
    from waveflow.calib.platform import packaged_platforms_dir

    with pytest.raises(ValueError, match="known"):
        load_platform("no_such_platform_y")
    assert not (packaged_platforms_dir() / "no_such_platform_y").exists()


def test_the_card_shows_the_resources(tmp_path, platform) -> None:
    node = _node_playwright()
    if node is None:
        pytest.skip("needs node with playwright (preinstalled in the cloud container)")
    page = write_html(price_graph(from_sketch(guide_sketch()), platform), tmp_path / "radar.html")
    run = subprocess.run([node, str(HERE / "browser_card.js"), str(page), "system/dut/dev1",
                          "system/dut/dev1/range_fft"], capture_output=True, text=True, timeout=180,
                         check=False)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["errors"] == []
    assert "Resources" in out["card"] and "EXACT" in out["card"] and "22216" in out["card"]
    assert "2025.1" in out["card"] and "conf-EXACT" in out["conf"]
