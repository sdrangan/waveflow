"""The agentic study's harness on the site (``examples/aoa_detect/dse/agent/``, ``plans/aoa_site_replay.md``)."""
from __future__ import annotations

import pytest

pytest.importorskip("optuna")

from examples.aoa_detect.dse import replay, replay_site as rs
from examples.aoa_detect.dse.agent.adaptor import AoaSiteAdaptor
from examples.aoa_detect.dse.agent.policy import G1, service, tpe_through_service
from examples.dse_cg.service import Refused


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
