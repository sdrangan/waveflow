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


def front_steps(rows: list[dict]) -> int:
    pts = sorted((r["util"], r["p99"]) for r in rows)
    best, n = np.inf, 0
    for _u, p in pts:
        if p < best:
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
        for r in _load("pysim", wl, blocks).values():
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
    a = ap.parse_args(argv)
    res = summarize(a.blocks, a.site, a.prefix)
    (OUT.with_name(f"scan_{a.prefix}.b{a.blocks}.json") if a.site else OUT).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
