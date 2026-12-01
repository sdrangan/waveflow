"""The agentic study's harness on the site (``examples/aoa_detect/dse/agent/``, ``plans/aoa_site_replay.md``)."""
from __future__ import annotations

import pytest

pytest.importorskip("optuna")

from examples.aoa_detect.dse import replay, replay_site as rs
from examples.aoa_detect.dse.agent.adaptor import AoaSiteAdaptor
from examples.aoa_detect.dse.agent.policy import G1, service, tpe_through_service
from examples.dse_cg.service import Refused


@pytest.fixture(autouse=True, scope="module")
def _replay_restored():
    """These tests point ``replay``'s globals at the site (``replay_site._site_init``: its space, tables, costs,
    objective and traces).  Put every one back after the module, its dicts and lists by content, so the C = 8
    replay's tests (``test_aoa_replay.py``, which run next) see their own problem."""
    saved = dict(vars(replay))
    contents = {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in saved.items()
                if isinstance(v, (dict, list)) and not k.startswith("__")}
    yield
    for k in [k for k in vars(replay) if k not in saved]:
        delattr(replay, k)
    for k, v in saved.items():
        if k in contents:
            if isinstance(v, dict):
                v.clear()
                v.update(contents[k])
            else:
                v[:] = contents[k]
        setattr(replay, k, v)


def test_the_space_is_the_replays():
    a = AoaSiteAdaptor()
    legal = [p for p in __import__("itertools").product(*[x["values"] for x in a.space()["parameters"]
                                                           if x["kind"] == "design"])]
    names = [x["name"] for x in a.space()["parameters"] if x["kind"] == "design"]
    n = sum(1 for v in legal if a.legal(dict(zip(names, v))) is None)
    assert n == 432 + 216
    assert a.legal(a.fill({"store": "pool", "R": 8})) and a.legal(a.fill({"store": "ring", "R": 1}))
    assert set(a.rebuilds()["R"]) == {"capture"} and set(a.rebuilds()["A"]) == {"search"}


def test_the_tables_cover_every_design_and_trace():
    for name, n in (("rtlsim", 1944), ("pysim", 1944)):
        assert sum(1 for _ in (G1 / f"{name}.jsonl").open()) == n


@pytest.mark.parametrize("arm, rarm", [("rtl", "rtl2000"), ("pysim", "pysim")])
def test_the_service_charges_what_the_replay_charges(arm, rarm):
    """The replay's TPE through the agents' service: the same designs, the same tool time to the second,
    the same pick."""
    rs._site_init()
    r = replay.run_study(rarm, 0.5, 0, 60)
    s = tpe_through_service(arm, 0.5, 0, 60)
    assert s["designs"] == r["designs"] and round(s["clock_s"]) == round(r["explore_s"])
    rk = replay.ranked({k: v for k, v in replay.table("x").items() if k in s["measured"]})
    assert (rk[0] if rk else None) == s["pick"]


def test_one_submission_a_level_synthesis_only_and_calibration_once():
    svc = service("waveflow")
    p = svc.design.fill({"store": "pool", "R": 2})
    svc.pysim(p, {"name": "site", "blocks": 200})
    cal = [e for e in svc.ledger.entries if e.fn == "calibrate"]
    assert len(cal) == 1 and cal[0].cost_s == sum(svc.design.calibration(p).values())
    svc.pysim(p, {"name": "site", "blocks": 500})
    assert len([e for e in svc.ledger.entries if e.fn == "calibrate"]) == 1
    assert not svc.submit(p, {"level": 0.5})["accepted"]          # not synthesized yet
    svc.wait(svc.synth([p]))
    assert svc.submit(p, {"level": 0.5}) == {"accepted": True, "closed": False}
    assert not svc.submit(p, {"level": 0.5})["accepted"]          # one a level
    assert not svc.submit(p, {"level": 0.6})["accepted"]          # not a level
    svc.submit(p, {"level": 0.65})
    assert svc.submit(p, {"level": 0.8}) == {"accepted": True, "closed": True}
    with pytest.raises(Refused):
        svc.pysim(p)


def test_pysim_is_refused_in_the_traditional_arm():
    svc = service("traditional")
    with pytest.raises(Refused):
        svc.pysim(svc.design.fill({}))


def test_a_scripted_run_is_submitted_and_scored(tmp_path):
    """A scripted Waveflow user through the service: pysim a few designs, synthesize the best, submit one a
    level; the scorer confirms each at RTL on 2,000 blocks and charges the confirmations."""
    import json

    from examples.aoa_detect.dse.agent.score import score_ledger

    led = tmp_path / "ledger.jsonl"
    svc = service("waveflow", ledger=led, k=4, budget_s=48 * 3600)
    p = svc.design.fill({"store": "pool", "R": 2})
    r = svc.pysim(p, {"name": "site", "blocks": 2000})
    assert r["fits"] and r["block_error"] <= 0.05
    svc.wait(svc.synth([p]))
    for lv in (0.5, 0.65, 0.8):
        assert svc.submit(p, {"level": lv})["accepted"]
    s = score_ledger([json.loads(x) for x in led.read_text().splitlines()])
    assert s["levels"]["0.5"]["regret"] == 1.0                 # the best at 50% (seed 1, 2,000 blocks)
    assert s["levels"]["0.8"]["regret"] > 1.0                  # a slower design than the best at 80%
    assert s["confirm_s"] == 3 * rs.rtl_cost(rs.canon(svc.design.design_of(p)), 2000)


def test_the_sandbox_holds_the_brief_and_the_skill_only(tmp_path):
    """No documentation page (its section would carry the study's results), no cache, no plan; pysim only in
    the Waveflow arm's brief."""
    import os

    from examples.dse_cg import brief

    for arm in ("traditional", "waveflow"):
        d = tmp_path / arm
        brief.build_sandbox(AoaSiteAdaptor(), arm, d)
        files = sorted(os.path.relpath(os.path.join(r, f), d) for r, _, fs in os.walk(d) for f in fs)
        assert files == [".claude/skills/dse/SKILL.md", ".claude/skills/dse/dselib/__init__.py", "DSE.md"]
        assert ("pysim(" in (d / "DSE.md").read_text()) == (arm == "waveflow")
