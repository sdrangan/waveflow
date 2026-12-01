"""The ten chosen full-load designs at 10,000 blocks, seeds 1-3, into cache/v6 (resumable)."""
import json, sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from examples.aoa_detect.dse import oracle
from examples.aoa_detect.dse.oracle import _cache_file, _load, _run
from examples.aoa_detect.dse.space import Design
B, WL = 10000, "siteg"
P = dict(n_banks=2, A=16, n_check=1, n_cred=16, catch_up=True, wpc=2)
TEN = [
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
def one(a):
    d, s = a
    oracle._wl_cache.clear()
    return _run(Design(**d), "pysim", s, B, WL)
if __name__ == "__main__":
    have = _load("pysim", WL, B, version="v6")
    todo = [(asdict(d), s) for s in (1, 2, 3) for d in TEN if (d.key, s, B) not in have]
    print(f"{len(todo)} runs", flush=True)
    with ProcessPoolExecutor(int(sys.argv[1]) if len(sys.argv) > 1 else 3, max_tasks_per_child=1) as ex, \
         _cache_file("pysim", WL, B).open("a", encoding="utf-8") as f:
        for i, r in enumerate(ex.map(one, todo)):
            f.write(json.dumps(r) + "\n"); f.flush(); print(f"{i+1}/{len(todo)}", flush=True)
    print("TOP10 DONE", flush=True)
