"""score.py -- an agent run of the site study scored (``prereg.py``): its submissions confirmed at RTL.

    python -m examples.aoa_detect.dse.agent.score <record dir> [...]

For each level, the run's submission is confirmed at RTL on 2,000 blocks (the table's row: pysim stands in for
RTL, as in the replay) and scored as the replay scores a pick: its regret is its block delay p99 over the best
qualifying design's at that level (``replay.optimum``), infinite when it fails the block error or the level.
The run's cost is its own tool time (its ledger) plus the confirmations (``replay_site.rtl_cost`` of each
submission at 2,000 blocks, charged to every arm alike, ``prereg.CONFIRMATION``). The ledger also gives
the incumbent over time, for anytime curves.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from examples.aoa_detect.dse import replay, replay_site as rs
from examples.aoa_detect.dse.agent import prereg
from examples.aoa_detect.dse.agent.adaptor import AoaSiteAdaptor
from examples.aoa_detect.dse.space import Design


def _design(p: dict) -> Design:
    return rs.canon(AoaSiteAdaptor.design_of(p))


def score_ledger(entries: list[dict]) -> dict:
    rs._site_init()
    truth = replay.table("rtl")
    spent = sum(float(e["cost_s"]) for e in entries)
    clock = max([float(e["t_end_s"]) for e in entries] or [0.0])
    subs = [e for e in entries if e["fn"] == "submit"]
    out = {"spent_s": spent, "clock_s": clock, "levels": {}}
    confirm = 0.0
    for lv in prereg.LEVELS:
        sub = next((e for e in subs if (e["args"]["report"] or {}).get("level") == lv), None)
        best = replay.optimum(lv)
        if sub is None:
            out["levels"][str(lv)] = {"submitted": None, "regret": math.inf}
            continue
        d = _design(sub["result"]["params"])
        confirm += rs.rtl_cost(d, rs.FULL)
        t = truth.get(d.key)
        ok = t is not None and t.get("fits") and t["util"] <= lv and t["loss"] <= prereg.MAX_ERROR
        out["levels"][str(lv)] = {"submitted": d.key, "p99": None if t is None else t["p99"],
                                  "block_error": None if t is None else t["loss"],
                                  "util": None if t is None else t["util"],
                                  "regret": (t["p99"] / best) if ok else math.inf}
    out["confirm_s"] = confirm
    out["total_s"] = spent + confirm
    return out


def score_record(rec: Path) -> dict:
    entries = [json.loads(line) for line in (Path(rec) / "ledger.jsonl").read_text().splitlines() if line.strip()]
    return {"record": str(rec), **score_ledger(entries)}


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(json.dumps(score_record(Path(r)), indent=1, default=float))
