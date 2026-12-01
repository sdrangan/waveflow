"""sweep.py -- evaluate every design of the space under a model, in parallel, into the cache.

    python -m examples.aoa_detect.dse.sweep --model truth [--jobs 4]

The reference front of the benchmark is the truth sweep's Pareto front; the pysim sweep is what the
pysim-guided method spends.  Results go to ``cache/<model>.jsonl``, written by this process only.
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor

from examples.aoa_detect.dse.oracle import (
    CACHE,
    WORKLOAD,
    WORKLOADS,
    _cache_file,
    _load,
    _run,
    is_site,
)
from examples.aoa_detect.dse.space import Design, designs


def _one(args):
    d, model, seed, n, wl = args
    return _run(Design(**d), model, seed, n, wl)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", choices=["pysim", "pysim0", "truth", "truth_meas", "truth_fed"], required=True)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--seed", type=int, default=WORKLOAD["seed"])
    ap.add_argument("--blocks", type=int, default=WORKLOAD["blocks"])
    ap.add_argument("--workload", default="timing", choices=sorted(WORKLOADS))
    ap.add_argument("--space", default=None, choices=["v3", "v4", "v4_pool", "v4_all"],
                    help="the designs (default: v4 on a site workload, else v3); v4_all is the ring's and the pool's")
    a = ap.parse_args(argv)
    have = _load(a.model, a.workload, a.blocks)
    space = a.space or ("v4" if is_site(a.workload) else "v3")
    ds = designs("v4") + designs("v4_pool") if space == "v4_all" else designs(space)
    todo = [d for d in ds if (d.key, a.seed, a.blocks) not in have]
    print(f"{a.model}: {len(todo)} designs to evaluate", flush=True)
    _cache_file(a.model, a.workload, a.blocks).parent.mkdir(exist_ok=True)
    from dataclasses import asdict

    with ProcessPoolExecutor(a.jobs) as ex, _cache_file(a.model, a.workload, a.blocks).open("a", encoding="utf-8") as f:
        for i, r in enumerate(ex.map(_one, [(asdict(d), a.model, a.seed, a.blocks, a.workload) for d in todo])):
            f.write(json.dumps(r) + "\n")
            f.flush()
            if i % 50 == 0:
                print(f"{a.model}: {i + 1}/{len(todo)}", flush=True)
    print(f"{a.model}: done", flush=True)


if __name__ == "__main__":
    main()
