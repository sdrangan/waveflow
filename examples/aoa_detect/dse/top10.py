"""Ten chosen designs at 10,000 blocks, seeds 1-3, at the study's load (``scan.STUDY_WL``), into the site cache
(resumable). ``TEN_FULL`` were full load's, before the study moved to load 0.75 (2026-12-04)."""
import json, sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from examples.aoa_detect.dse import oracle
from examples.aoa_detect.dse.oracle import _cache_file, _load, _run
from examples.aoa_detect.dse.space import Design
from examples.aoa_detect.dse.scan import STUDY_WL
B, WL = 10000, STUDY_WL
P = dict(n_banks=2, A=16, n_check=1, n_cred=16, catch_up=True, wpc=2)
TEN_FULL = [
    Design(**{**P, "n_search": 2, "R": 1, "store": "pool"}),
    Design(**{**P, "n_search": 2, "n_check": 2, "R": 1, "store": "pool"}),
    Design(**{**P, "n_search": 2, "R": 2, "store": "pool"}),
    Design(**{**P, "n_search": 1, "R": 2, "store": "pool"}),
    Design(**{**P, "n_banks": 4, "n_search": 1, "R": 2, "store": "pool"}),
    Design(**{**P, "n_search": 2, "R": 4, "store": "ring"}),
    Design(**{**P, "n_search": 2, "n_check": 2, "n_cred": 4, "R": 4, "store": "ring"}),
    Design(**{**P, "n_search": 2, "R": 8, "store": "ring"}),
    Design(**{**P, "n_banks": 4, "n_search": 1, "n_cred": 4, "R": 4, "store": "ring"}),
    Design(**{**P, "n_banks": 4, "n_search": 1, "R": 4, "store": "ring"}),
]
#: Load 0.75 (cache v9): the front's three steps (the pool at R = 2 with catch-up, the paper's; the pool and the
#: ring without catch-up, at the bar), the paper's ring, the fastest with catch-up in each store at <= 65% and
#: <= 80%, the ring's lowest error, the ring without catch-up with 16 credits, the 4-bank pool at the same cost.
TEN = [
    Design(**{**P, "n_search": 1, "R": 2, "store": "pool"}),
    Design(**{**P, "n_search": 2, "R": 2, "store": "pool", "catch_up": False}),
    Design(**{**P, "n_search": 2, "n_cred": 4, "R": 4, "store": "ring", "catch_up": False}),
    Design(**{**P, "n_search": 1, "R": 4, "store": "ring"}),
    Design(**{**P, "n_search": 2, "R": 2, "store": "pool"}),
    Design(**{**P, "n_search": 2, "R": 1, "store": "pool"}),
    Design(**{**P, "n_search": 2, "R": 4, "store": "ring"}),
    Design(**{**P, "n_search": 2, "R": 8, "store": "ring"}),
    Design(**{**P, "n_search": 2, "R": 4, "store": "ring", "catch_up": False}),
    Design(**{**P, "n_banks": 4, "n_search": 1, "R": 2, "store": "pool"}),
]
if WL == "siteg":
    TEN = TEN_FULL


def one(a):
    d, s = a
    oracle._wl_cache.clear()
    return _run(Design(**d), "pysim", s, B, WL)
if __name__ == "__main__":
    have = _load("pysim", WL, B)
    todo = [(asdict(d), s) for s in (1, 2, 3) for d in TEN if (d.key, s, B) not in have]
    print(f"{len(todo)} runs", flush=True)
    with ProcessPoolExecutor(int(sys.argv[1]) if len(sys.argv) > 1 else 3, max_tasks_per_child=1) as ex, \
         _cache_file("pysim", WL, B).open("a", encoding="utf-8") as f:
        for i, r in enumerate(ex.map(one, todo)):
            f.write(json.dumps(r) + "\n"); f.flush(); print(f"{i+1}/{len(todo)}", flush=True)
    print("TOP10 DONE", flush=True)
