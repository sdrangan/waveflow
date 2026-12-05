"""table.py -- the replay tables the agents' service answers from (``examples/dse_cg/service.ReplayBackend``).

    python -m examples.aoa_detect.dse.agent.table

Writes ``examples/aoa_detect/dse/agent/g1/{synth,hls,rtlsim,golden,pysim}.jsonl`` from cache v7 (seed 1; the
traces 200, 500 and 2,000 blocks) and the replay's C = 12 price list (``dse/replay_site.py``), so an agent's
run is charged what the replay charges:

- ``synth``: each part's identity, its cost ``replay_site.synth_cost`` (the capture's measured at C = 12,
  the others C = 8's); its resource numbers zero (the point's are the design's, ``unbuilt_resources``);
- ``rtlsim``: each legal design at each trace length, pysim's per-block numbers (pysim stands in for RTL),
  ``build_s`` the DUT's csynth, system top and elaboration and ``simulate_s`` xsim of the trace, as
  ``replay_site.rtl_cost``; a design that does not fit the part fails at the build, charged its build;
- ``pysim``: the same numbers at pysim's measured seconds (the record's ``wall_s``);
- ``golden``: the golden against the truth on each trace (its own seconds, measured here).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from examples.aoa_detect.dse import replay_site as rs
from examples.aoa_detect.dse.agent.adaptor import BLOCKS, AoaSiteAdaptor
from examples.aoa_detect.dse.costs import COST, XSIM_V3
from examples.aoa_detect.dse.oracle import _load
from examples.aoa_detect.dse.scan import STUDY_WL, block_error
from examples.aoa_detect.dse.space import Design, designs, resources
from examples.dse_cg.service import eval_key

OUT = Path(__file__).resolve().parent / "g1"
SEED, VERSION = 1, "v10"


def _metrics(r: dict) -> dict:
    g = r["blk"]["golden"]
    return {"block_error": block_error(r), "miss_rate": g["miss_rate"], "fa_rate": g["fa_rate"],
            "t_delay_p50": g["delay_median"], "t_delay_p90": g["delay_p90"], "t_delay_p99": g["delay_p99"]}


def _build_s(d: Design) -> float:
    x = XSIM_V3
    return COST["dut_csynth"] + x["system_top"] + x["elaborate"] + d.n_search * x["unit_elaborate"][d.A]


def _params(d: Design) -> dict:
    return {"store": d.store, "n_banks": d.n_banks, "A": d.A, "n_search": d.n_search, "n_check": d.n_check,
            "R": d.R, "n_cred": d.n_cred, "catch_up": bool(d.catch_up)}


def build() -> dict:
    a = AoaSiteAdaptor()
    OUT.mkdir(parents=True, exist_ok=True)
    synth, rtl, pys, gold = {}, {}, {}, {}
    space = designs("v4") + designs("v4_pool")
    recs = {b: _load("pysim", STUDY_WL, b, version=VERSION) for b in BLOCKS}
    for d in space:
        p = a.fill(_params(d))
        assert a.legal(p) is None, (p, a.legal(p))
        for node, (key, kind) in a.parts(p).items():
            ident = a.identities(p)[node]
            synth.setdefault(ident, {"key": ident, "row": {"status": "ok", "part": key, "lut": 0, "ff": 0,
                                                           "dsp": 0, "bram": 0, "uram": 0},
                                     "cost_s": rs.synth_cost(kind)})
        res = resources(d)
        for b in BLOCKS:
            r = recs[b].get((d.key, SEED, b))
            if r is None:
                raise KeyError(f"cache {VERSION} lacks {d.key} at {b} blocks, seed {SEED}")
            w = {"name": "site", "blocks": b}
            run = a.sim_identity(p, w)["run"]
            if res["util"] > 1 or not r.get("fits") or not r.get("blk"):
                rtl[run] = {"key": run, "row": {"status": "failed: does not fit the part",
                                                "util": res["util"], "build_s": _build_s(d), "simulate_s": 0.0}}
                pys[eval_key("pysim", p, "site", {"blocks": b})] = {
                    "key": eval_key("pysim", p, "site", {"blocks": b}),
                    "row": {"status": "ok", "fits": False, "util": res["util"]}, "cost_s": 0.0}
                continue
            m = _metrics(r)
            sim = rs.rtl_cost(d, b) - _build_s(d)
            rtl[run] = {"key": run, "row": {"status": "ok", **m, "util": res["util"],
                                            "build_s": _build_s(d), "simulate_s": sim}}
            k = eval_key("pysim", p, "site", {"blocks": b})
            pys[k] = {"key": k, "row": {"status": "ok", "fits": True, **m, "util": res["util"]},
                      "cost_s": float(r["wall_s"])}
    # the golden against the truth, on each trace: its seconds measured here
    from examples.aoa_detect.dse import oracle
    from examples.aoa_detect.dse.oracle import golden_kw, workload
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    for b in BLOCKS:
        blocks, _t, _r = workload(SEED, b, STUDY_WL)
        t0 = time.perf_counter()
        AoaGolden(GoldenConfig(C=12, **golden_kw(STUDY_WL))).run(blocks)
        secs = time.perf_counter() - t0
        (tp, _th, _ta), gp = oracle._ref_blocks[(SEED, b, STUDY_WL)]
        row = {"status": "ok", "golden_miss_rate": float((tp & ~gp).sum() / max(1, tp.sum())),
               "golden_fa_rate": float((gp & ~tp).sum() / max(1, (~tp).sum()))}
        for d in space:
            p = a.fill(_params(d))
            k = eval_key("golden", p, "accuracy", {"blocks": b})
            gold[k] = {"key": k, "row": row, "cost_s": secs}
    for name, tab in (("synth", synth), ("rtlsim", rtl), ("pysim", pys), ("golden", gold), ("hls", {})):
        (OUT / f"{name}.jsonl").write_text("".join(json.dumps(v, default=float) + "\n" for v in tab.values()))
    return {n: len(t) for n, t in (("synth", synth), ("rtlsim", rtl), ("pysim", pys), ("golden", gold))}


if __name__ == "__main__":
    print(build())
