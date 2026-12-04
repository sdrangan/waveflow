"""thresholds.py -- the capture's two energy thresholds, searched in pysim: no synthesis, no calibration.

    python -m examples.aoa_detect.dse.thresholds [--jobs 4]

The arrival threshold (``GoldenConfig.pfa_gate``: the energy gate's false-alarm target, which sets
``tau_e``) and the departure ratio (``depart_gate_ratio``: the departure threshold relative to it) are
registers the host writes (``schemas.Thresholds``): a new pair needs no csynth, no implementation, no
re-calibration -- only a simulation. Here they are tuned in pysim, **on the truth** (the golden moves with
them, so it is no reference): on the tuning seeds 4 to 6, each design's pair of lowest mean block error
against the truth; then that pair and the default are scored on the held-out seeds 1 to 3, fixed before any
tuning (``plans/aoa_buffer_pool.md``). Full load (``siteg``), 2,000 blocks a seed, the designs ``DESIGNS``.
Records go to ``cache/<SITE_VERSION>/thresholds.jsonl`` (resumable); the table is printed.
"""
from __future__ import annotations

import argparse
import itertools
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict

import numpy as np

from examples.aoa_detect.dse import oracle
from examples.aoa_detect.dse.oracle import CACHE, SITE_VERSION, _run
from examples.aoa_detect.dse.scan import STUDY_WL
from examples.aoa_detect.dse.space import Design

_P = dict(A=16, n_check=1, n_cred=16, catch_up=True, wpc=2)
#: The front's fast end in each store, and the pool's smallest (the full-load front, cache v7).
DESIGNS = {
    "pool, 2 search, R = 2": Design(n_banks=2, n_search=2, R=2, store="pool", **_P),
    "pool, 1 search, R = 2": Design(n_banks=2, n_search=1, R=2, store="pool", **_P),
    "ring, 2 search, R = 4": Design(n_banks=2, n_search=2, R=4, store="ring", **_P),
}
PFA_GATE = (1e-4, 3e-4, 1e-3, 3e-3, 1e-2)          # 1e-3 the default
#: The departure threshold relative to the arrival one (1.0 the default). The arrival threshold is only 3.7%
#: to 5.9% above the noise's mean energy (pfa_gate 1e-2 to 1e-4, 8,192 degrees of freedom: the noise's
#: spread is 1.6% of its mean), so the ratio matters only near 1: at 0.7 no block of noise falls below the
#: departure threshold and a stream never leaves (block error 99%, a first grid's lesson).
DEPART_RATIO = (0.96, 0.98, 1.0, 1.02, 1.04)
DEFAULT = {"pfa_gate": 1e-3, "depart_gate_ratio": 1.0}
TUNE, TEST, B, WL = (4, 5, 6), (1, 2, 3), 2000, STUDY_WL
#: one file a workload (full load's is ``thresholds.jsonl``, before the study moved to load 0.75)
OUT = CACHE.parent / SITE_VERSION / ("thresholds.jsonl" if WL == "siteg" else f"thresholds.{WL}.jsonl")


def _one(a):
    name, over, seed = a
    oracle._wl_cache.clear()
    r = _run(DESIGNS[name], "pysim", seed, B, WL, golden_over=over)
    r["label"] = name
    return r


def _have() -> list[dict]:
    return [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.is_file() else []


def _key(over: dict) -> tuple:
    return (float(over["pfa_gate"]), float(over["depart_gate_ratio"]))


def _run_all(todo, jobs):
    have = {(r["label"], _key(r["golden_over"]), r["seed"]) for r in _have()}
    todo = [t for t in todo if (t[0], _key(t[1]), t[2]) not in have]
    print(f"{len(todo)} runs", flush=True)
    if not todo:
        return
    with ProcessPoolExecutor(jobs, max_tasks_per_child=1) as ex, OUT.open("a", encoding="utf-8") as f:
        for r in ex.map(_one, todo):
            f.write(json.dumps(r) + "\n")
            f.flush()


def _score(rs: list[dict]) -> dict:
    t = [r["blk"]["truth"] for r in rs]
    return {"error": float(np.mean([x["miss_rate"] + x["fa_rate"] for x in t])),
            "miss": float(np.mean([x["miss_rate"] for x in t])), "fa": float(np.mean([x["fa_rate"] for x in t])),
            "p99": float(np.mean([x["delay_p99"] for x in t])),
            "az_p90": float(np.mean([x["az_p90_deg"] for x in t if x.get("az_p90_deg") is not None] or [np.nan]))}


def results() -> dict:
    by: dict = {}
    for r in _have():
        by.setdefault((r["label"], _key(r["golden_over"])), {})[r["seed"]] = r
    out = {}
    for name in DESIGNS:
        grid = set(itertools.product(map(float, PFA_GATE), map(float, DEPART_RATIO)))
        tune = {k: _score(list(v[s] for s in TUNE)) for (n, k), v in by.items()
                if n == name and k in grid and all(s in v for s in TUNE)}
        if len(tune) < len(PFA_GATE) * len(DEPART_RATIO):
            continue
        best = min(tune, key=lambda k: tune[k]["error"])
        test = {}
        for k in {best, _key(DEFAULT)}:
            v = by.get((name, k), {})
            if all(s in v for s in TEST):
                test[k] = _score([v[s] for s in TEST])
        out[name] = {"tune": tune, "best": best, "test": test}
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    grid = [{"pfa_gate": p, "depart_gate_ratio": q} for p, q in itertools.product(PFA_GATE, DEPART_RATIO)]
    _run_all([(n, g, s) for n in DESIGNS for g in grid for s in TUNE], a.jobs)
    res = results()
    test = [(n, dict(zip(("pfa_gate", "depart_gate_ratio"), k)), s) for n, v in res.items()
            for k in {v["best"], _key(DEFAULT)} for s in TEST]
    _run_all(test, a.jobs)
    for name, v in results().items():
        print(f"{name}: tuned on seeds 4-6 -> pfa_gate {v['best'][0]:g}, depart ratio {v['best'][1]:g}")
        for k, sc in sorted(v["test"].items()):
            tag = "tuned" if k == v["best"] else "default"
            print(f"  seeds 1-3, {tag} {k}: block error vs truth {100 * sc['error']:.2f}% (miss "
                  f"{100 * sc['miss']:.2f}, fa {100 * sc['fa']:.2f}), p99 {sc['p99']:,.0f}")
    print("THRESHOLDS DONE", flush=True)


if __name__ == "__main__":
    main()
