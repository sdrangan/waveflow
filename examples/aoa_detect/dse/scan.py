"""scan.py -- choose the benchmark's workload by a rule fixed before any arm runs (``plans/aoa_agentic.md``).

    python -m examples.aoa_detect.dse.scan [--blocks 1000]

The load is the timing workload's emitter arrivals scaled by ``s`` (``oracle.LOAD_SCAN``; ``s = 1`` is the
timing workload).  For each load, from pysim over every design of the space (v3), at each resource level
of :data:`LEVELS`:

* ``qualifying``: the designs that fit under the level and miss at most :data:`MAX_LOSS` of the golden's
  detections;
* ``front``: the steps of the 2-D Pareto front of (resource level, p99) among the qualifying designs
  across all levels.

**The rule** (the user's decision, 2026-11-29): the **heaviest** load at which every level has at least
:data:`MIN_QUALIFYING` qualifying designs and the front has at least :data:`MIN_FRONT` steps.  It uses
the space only: no arm's result.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from examples.aoa_detect.dse.oracle import LOAD_SCAN, _load
from examples.aoa_detect.dse.space import Design, resources

LEVELS = (0.3, 0.5, 0.8)
MAX_LOSS = 0.01
MIN_QUALIFYING = 20
MIN_FRONT = 5
OUT = Path(__file__).resolve().parent / "cache" / "scan.json"


#: **The rule restated for v4, the three-sector site** (the user's decisions, 2026-11-30, written here
#: before the seeds' sweeps run): the loss target 5% (the study's hard limit); levels 50, 65 and 80% of
#: the part (at C = 12 nothing that meets the target fits under about a third: the 30% level was
#: empty in the gated scan, ``cache/v4/pysim.siteg*.b2000.jsonl``); a front of at least 3 steps (the
#: gated scan's fronts had at most 4); the gated site (``siteg``, ``siteg_load<s>``) at 2,000 blocks;
#: a design's loss and p99 at a load the **mean over three seeds**, since one trace's loss rests on a
#: handful of pulsing episodes.  The ring is counted in block RAM, as built (``space.ring_ramb36``).
RULE_V4 = {"levels": (0.5, 0.65, 0.8), "max_loss": 0.05, "min_qualifying": 20, "min_front": 3,
           "seeds": (1, 2, 3), "blocks": 2000, "prefix": "siteg"}


def summarize_v4(rule: dict = RULE_V4) -> dict:
    """:data:`RULE_V4` on the cache: per load, every design's loss and p99 averaged over the seeds (a
    design missing a seed is left out and counted), the qualifying designs per level and the front."""
    from examples.aoa_detect.dse.oracle import _load

    out = {}
    for s in (1.0, *LOAD_SCAN):
        wl = rule["prefix"] if s == 1.0 else f"{rule['prefix']}_load{s:g}"
        recs = _load("pysim", wl, rule["blocks"], version="v4")
        by: dict = {}
        for (key, seed, _b), r in recs.items():
            if seed in rule["seeds"]:
                by.setdefault(key, {})[seed] = r
        rows, missing = [], 0
        for key, per in by.items():
            if len(per) < len(rule["seeds"]):
                missing += 1
                continue
            r0 = next(iter(per.values()))
            res = resources(Design(**r0["design"]))
            if res["util"] > 1 or any(r.get("loss") is None for r in per.values()):
                continue
            rows.append({"design": r0["design"], "util": res["util"],
                         "loss": float(np.mean([r["loss"] for r in per.values()])),
                         "p99": float(np.mean([r["p99"] for r in per.values()]))})
        if not rows:
            continue
        ok = [r for r in rows if r["loss"] <= rule["max_loss"]]
        per_lv = {f"{lv:g}": sum(1 for r in ok if r["util"] <= lv) for lv in rule["levels"]}
        best = {f"{lv:g}": (round(min(r["p99"] for r in ok if r["util"] <= lv))
                            if per_lv[f"{lv:g}"] else None) for lv in rule["levels"]}
        out[f"{s:g}"] = {"workload": wl, "designs": len(rows), "missing_seeds": missing,
                         "qualifying": per_lv, "best_p99": best, "front": front_steps(ok),
                         "passes": all(v >= rule["min_qualifying"] for v in per_lv.values())
                         and front_steps(ok) >= rule["min_front"]}
    chosen = max((float(s) for s, v in out.items() if v["passes"]), default=None)
    return {"rule": {k: (list(v) if isinstance(v, tuple) else v) for k, v in rule.items()},
            "loads": out, "chosen_load": chosen}


#: **The rule restated for v5, the per-block metric** (the user's decisions, 2026-11-30, written here before
#: the load scan's sweeps finished and before any arm runs; ``plans/aoa_buffer_pool.md``): the space is the
#: ring's and the pool's designs together (``space.designs("v4")`` + ``designs("v4_pool")``); a design's
#: **block error** -- its miss rate (over the occupied blocks) plus its false-alarm rate (over the empty
#: ones), against the golden's own per-block answers -- must be at most 5% (the user's decision,
#: 2026-11-30, after (missed + false alarms) / occupied weighed a false alarm four times a miss at load
#: 0.25, 20% of blocks occupied, and more at lighter loads); its time objective the **block delay p99** (a block's last sample to its
#: committed answer); the levels, counts and seeds as v4's.  Each a mean over the three seeds.
RULE_V5 = {**RULE_V4, "max_error": 0.05, "version": "v10"}
#: The study's load: the heaviest that passes :data:`RULE_V5` on cache v9 with the resource model's rest of a
#: C = 12 design (``space.REST_C12``) and the front counted without float ties (:func:`front_steps`). Full load's
#: front has two steps (the 2- and 4-bank pools at R = 2 now cost the same 28.0%), so it fails; load 0.75 passes
#: with three (the user's decision, 2026-12-04: the rule as written). Until then the study ran at full load.
STUDY_LOAD = 0.75
STUDY_WL = "siteg" if STUDY_LOAD == 1.0 else f"siteg_load{STUDY_LOAD:g}"


def block_error(r: dict) -> float:
    """A record's block error against the golden: its miss rate plus its false-alarm rate."""
    g = r["blk"]["golden"]
    return g["miss_rate"] + g["fa_rate"]


def summarize_v5(rule: dict = RULE_V5) -> dict:
    """:data:`RULE_V5` on ``cache/v5``: per load, every design's block error and block delay p99 averaged
    over the seeds, the qualifying designs per level (ring and pool counted together, and each apart) and
    the front of (utilization, delay p99)."""
    out = {}
    for s in (1.0, *LOAD_SCAN):
        wl = rule["prefix"] if s == 1.0 else f"{rule['prefix']}_load{s:g}"
        recs = _load("pysim", wl, rule["blocks"], version=rule["version"])
        by: dict = {}
        for (key, seed, _b), r in recs.items():
            if seed in rule["seeds"]:
                by.setdefault(key, {})[seed] = r
        rows, missing = [], 0
        for key, per in by.items():
            if len(per) < len(rule["seeds"]):
                missing += 1
                continue
            r0 = next(iter(per.values()))
            d = Design(**r0["design"])
            res = resources(d)
            if res["util"] > 1 or any("blk" not in r for r in per.values()):
                continue
            dl = [r["blk"]["golden"]["delay_p99"] for r in per.values()]
            if any(x is None for x in dl):
                continue
            rows.append({"design": r0["design"], "store": d.store, "util": res["util"],
                         "error": float(np.mean([block_error(r) for r in per.values()])),
                         "p99": float(np.mean(dl))})
        if not rows:
            continue
        ok = [r for r in rows if r["error"] <= rule["max_error"]]
        per_lv = {f"{lv:g}": sum(1 for r in ok if r["util"] <= lv) for lv in rule["levels"]}
        by_store = {st: {f"{lv:g}": sum(1 for r in ok if r["util"] <= lv and r["store"] == st)
                         for lv in rule["levels"]} for st in ("ring", "pool")}
        best = {f"{lv:g}": (round(min(r["p99"] for r in ok if r["util"] <= lv))
                            if per_lv[f"{lv:g}"] else None) for lv in rule["levels"]}
        out[f"{s:g}"] = {"workload": wl, "designs": len(rows), "missing_seeds": missing,
                         "qualifying": per_lv, "qualifying_by_store": by_store, "best_p99": best,
                         "front": front_steps(ok), "lowest_error": min(r["error"] for r in rows),
                         "passes": all(v >= rule["min_qualifying"] for v in per_lv.values())
                         and front_steps(ok) >= rule["min_front"]}
    chosen = max((float(s) for s, v in out.items() if v["passes"]), default=None)
    return {"rule": {k: (list(v) if isinstance(v, tuple) else v) for k, v in rule.items()},
            "loads": out, "chosen_load": chosen}


def front_steps(rows: list[dict]) -> int:
    pts = sorted((r["util"], r["p99"]) for r in rows)
    best, n = np.inf, 0
    for _u, p in pts:
        # a step must be faster by at least half a cycle: two designs of one timing (e.g. an extra check
        # unit) differ in the mean p99 by float rounding only, and are one point, not two (found 2026-12-04)
        if p < best - 0.5:
            best, n = p, n + 1
    return n


def summarize(blocks: int, site: bool = False, prefix: str = "site") -> dict:
    """The rule's numbers at each load, from the cache; ``site``: the v4 three-sector site's workloads
    (``site``, ``site_load<s>``) instead of v3's (``timing``, ``load<s>``)."""
    out = {}
    for s in (1.0, *LOAD_SCAN):
        if site:
            wl = prefix if s == 1.0 else f"{prefix}_load{s:g}"
        else:
            wl = "timing" if s == 1.0 else f"load{s:g}"
        rows = []
        for r in _load("pysim", wl, blocks, version="v4").values():
            res = resources(Design(**r["design"]))
            if res["util"] <= 1 and r.get("loss") is not None:
                rows.append({**r, **res})
        if not rows:
            continue
        ok = [r for r in rows if r["loss"] <= MAX_LOSS]
        per = {f"{lv:g}": sum(1 for r in ok if r["util"] <= lv) for lv in LEVELS}
        best = {f"{lv:g}": (round(min(r["p99"] for r in ok if r["util"] <= lv))
                            if per[f"{lv:g}"] else None) for lv in LEVELS}
        out[f"{s:g}"] = {
            "workload": wl, "designs": len(rows), "jobs_per_block": round(float(np.mean(
                [r["n_jobs"] for r in rows if r.get("n_jobs")])) / blocks, 3),
            "qualifying": per, "best_p99": best, "front": front_steps(ok),
            "passes": all(v >= MIN_QUALIFYING for v in per.values()) and front_steps(ok) >= MIN_FRONT,
        }
    chosen = max((float(s) for s, v in out.items() if v["passes"]), default=None)
    return {"rule": {"levels": LEVELS, "max_loss": MAX_LOSS, "min_qualifying": MIN_QUALIFYING,
                     "min_front": MIN_FRONT, "blocks": blocks}, "site": site, "loads": out,
            "chosen_load": chosen}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--blocks", type=int, default=1000)
    ap.add_argument("--site", action="store_true", help="the v4 three-sector site's workloads")
    ap.add_argument("--prefix", default="site", help="the site's workloads: site, or siteg (gated)")
    ap.add_argument("--v4", action="store_true", help="RULE_V4: the restated rule over three seeds")
    ap.add_argument("--v5", action="store_true", help="RULE_V5: the rule on the per-block metric, ring and pool")
    a = ap.parse_args(argv)
    if a.v5:
        res = summarize_v5()
        OUT.with_name("scan_v5.json").write_text(json.dumps(res, indent=1))
        print(json.dumps(res, indent=1))
        return
    if a.v4:
        res = summarize_v4()
        OUT.with_name("scan_v4.json").write_text(json.dumps(res, indent=1))
        print(json.dumps(res, indent=1))
        return
    res = summarize(a.blocks, a.site, a.prefix)
    (OUT.with_name(f"scan_{a.prefix}.b{a.blocks}.json") if a.site else OUT).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
