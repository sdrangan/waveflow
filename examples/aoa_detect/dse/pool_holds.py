"""pool_holds.py -- the pool's catch-up with a chain of K held blocks a channel: block error against delay.

    python -m examples.aoa_detect.dse.pool_holds [--jobs 3]

The design is one (``DESIGN``: the pool at R = 2, two search units, one check unit, catch-up on) at full
load (``siteg``), seeds 1 to 3, 2,000 blocks; K = 1 is the design as built (its record is the sweep's), K =
2, 4 and 8 a pysim study (``capture._CaptureStage.pool_holds``; ``plans/aoa_buffer_pool.md``, *More than one
held block*). Records go to ``cache/<SITE_VERSION>/pool_holds.jsonl`` (resumable); the table is printed.
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict

import numpy as np

from examples.aoa_detect.dse import oracle
from examples.aoa_detect.dse.oracle import CACHE, SITE_VERSION, _load, _run
from examples.aoa_detect.dse.scan import STUDY_WL, block_error
from examples.aoa_detect.dse.space import Design

DESIGN = Design(n_banks=2, A=16, n_search=2, n_check=1, R=2, n_cred=16, catch_up=True, wpc=2, store="pool")
KS, SEEDS, B, WL = (2, 4, 8), (1, 2, 3), 2000, STUDY_WL
#: one file a workload (full load's is ``pool_holds.jsonl``, before the study moved to load 0.75)
OUT = CACHE.parent / SITE_VERSION / ("pool_holds.jsonl" if WL == "siteg" else f"pool_holds.{WL}.jsonl")


def _one(a):
    k, s = a
    oracle._wl_cache.clear()
    return _run(DESIGN, "pysim", s, B, WL, pool_holds=k)


def table() -> list[dict]:
    have = [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.is_file() else []
    sweep = _load("pysim", WL, B)
    rows = []
    for k in (1, *KS):
        if k == 1:
            rs = [sweep[(DESIGN.key, s, B)] for s in SEEDS if (DESIGN.key, s, B) in sweep]
        else:
            rs = [r for r in have if r["pool_holds"] == k and r["seed"] in SEEDS and r["workload"] == WL]
        if len(rs) < len(SEEDS):
            continue
        g = [r["blk"]["golden"] for r in rs]
        rows.append({"K": k, "error": float(np.mean([block_error(r) for r in rs])),
                     "miss": float(np.mean([x["miss_rate"] for x in g])),
                     "fa": float(np.mean([x["fa_rate"] for x in g])),
                     "p90": float(np.mean([x["delay_p90"] for x in g])),
                     "p99": float(np.mean([x["delay_p99"] for x in g]))})
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args(argv)
    have = [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.is_file() else []
    done = {(r["pool_holds"], r["seed"]) for r in have}
    todo = [(k, s) for k in KS for s in SEEDS if (k, s) not in done]
    print(f"{len(todo)} runs", flush=True)
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as ex, OUT.open("a", encoding="utf-8") as f:
        for r in ex.map(_one, todo):
            f.write(json.dumps(r) + "\n")
            f.flush()
    for r in table():
        print(f"K = {r['K']}: block error {100 * r['error']:.2f}% (miss {100 * r['miss']:.2f}, "
              f"false alarm {100 * r['fa']:.2f}), delay p90 {r['p90']:,.0f}, p99 {r['p99']:,.0f} cycles")
    print("POOL HOLDS DONE", flush=True)


if __name__ == "__main__":
    main()
