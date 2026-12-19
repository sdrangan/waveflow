"""dut_designs.py -- the composition's ranking: five designs at the block rate, RTL against pysim
(``plans/aoa_devices_rtl.md``, Part E).

For each design of ``dut_system.DESIGNS`` on the ``rate`` scenario (200 blocks of
``timing_workload(seed=1)`` at 2,083 cycles), from the RTL run's recordings (``dut_build``) and from the
pysim model (``AoaSystem``) on the same samples: the decision times (median, p90, p99, max), the
detections missed against the golden (the timing misses of ``score.loss_split``: emitters the
fixed-point golden detects and the system does not), the dropped notifications (the capture's counters,
read back at RTL), the late reads (pysim's: a late read decides nothing, so at RTL it shows only as a
result that is not there), and the wall time of each run.  Then the order of the five by p99 and by loss
in each backend, and their rank correlation (Spearman).

    python -m examples.aoa_detect.dut_designs      -> examples/aoa_detect/dut_designs.json

The RTL runs must be there (``dut_build``, or ``archive/tests/examples/test_aoa_dut_xsi.py``).
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "dut_designs.json"
SCENARIO = "rate"


@lru_cache(maxsize=None)
def _truth():
    """The workload's blocks and truth, and the two goldens' scores (float, fixed) on them."""
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.score import score
    from examples.aoa_detect.workload import Workload, timing_workload

    w = Workload(timing_workload(seed=1))
    blocks = list(w.blocks(200))
    truth = w.finish()
    c = GoldenConfig()
    gf, gx = AoaGolden(GoldenConfig(fixed=False)), AoaGolden(GoldenConfig())
    gf.run(blocks)
    gx.run(blocks)
    return blocks, truth, score(gf.decisions, truth, len(blocks), c.n_rx), score(gx.decisions, truth,
                                                                              len(blocks), c.n_rx)


def as_decisions(msgs):
    """Result messages as the golden's ``Decision`` records (``study.system_decisions``'s form)."""
    from examples.aoa_detect.golden import AoaGolden, Decision, GoldenConfig
    from examples.aoa_detect.schemas import Kind

    g = AoaGolden(GoldenConfig())
    out = []
    for m in msgs:
        ell = int(m.ell)
        if int(m.kind) == Kind.ARRIVAL:
            out.append(Decision(int(m.channel), int(m.block), "arrival", ell, float(g.grid_phi[ell]),
                                float(g.grid_eps[ell]), g.gamma_hat(int(m.p), ell)))
        else:
            out.append(Decision(int(m.channel), int(m.block), "departure", ell))
    return out


def timing_misses(msgs) -> int:
    from examples.aoa_detect.golden import GoldenConfig
    from examples.aoa_detect.score import loss_split, score

    blocks, truth, sf, sx = _truth()
    return int(loss_split(sf, sx, score(as_decisions(msgs), truth, len(blocks), GoldenConfig().n_rx)).timing)


def _stats(x) -> dict:
    x = np.asarray(x, dtype=float)
    return {"median": float(np.median(x)), "p90": float(np.percentile(x, 90)),
            "p99": float(np.percentile(x, 99)), "max": float(x.max()), "n": int(len(x))}


def spearman(a, b) -> float:
    """Spearman's rank correlation of two equal-length sequences (average ranks for ties)."""
    def ranks(v):
        v = np.asarray(v, dtype=float)
        order = np.argsort(v, kind="stable")
        r = np.empty(len(v))
        r[order] = np.arange(len(v), dtype=float)
        for u in np.unique(v):              # ties: the average rank
            r[v == u] = r[v == u].mean()
        return r

    ra, rb = ranks(a), ranks(b)
    if ra.std() == 0 or rb.std() == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def measure(design: int, xsim_seconds: float | None = None) -> dict:
    from examples.aoa_detect import dut_build as db
    from examples.aoa_detect.dut_system import counters_of, decision_times, dut_system, model, results_of
    from waveflow.utils.burst_io import read_burst_bundle

    work = db.work_of(SCENARIO, design)
    v = work / "xsi_run" / "vectors"
    msgs = results_of(list(read_burst_bundle(v / "res")))
    cyc = np.fromfile(v / "res" / "cycles.bin", dtype="<u8").astype(int)
    acc = np.fromfile(v / "samp_acc" / "cycles.bin", dtype="<u8").astype(int)
    sysm = dut_system(SCENARIO, design=design)
    rtl = decision_times(msgs, cyc, acc, sysm)
    t = time.time()
    m = model(SCENARIO, design)
    wall_pysim = time.time() - t
    pys = [float(x) for x in m.decision_times()]
    pmsgs = [r for r, _ in m.results]
    c = counters_of(list(read_burst_bundle(v / "out")), sysm.kernel.bank_bits)
    keys = {(int(r.block), int(r.channel), int(r.kind)): float(x) for r, x in zip(pmsgs, pys)}
    diff = [rtl[k] - keys[k] for k in keys if k in rtl]
    return {"design": design,
            "rtl": {**_stats(list(rtl.values())), "timing_misses": timing_misses(msgs),
                    "dropped": c["dropped"], "notified": c["notified"], "results": len(msgs),
                    "xsim_seconds": xsim_seconds},
            "pysim": {**_stats(pys), "timing_misses": timing_misses(pmsgs),
                      "dropped": int(m.cap.counts["dropped"]), "notified": int(m.cap.counts["notified"]),
                      "late": int(m.ctl.counts["late"]), "results": len(pmsgs), "seconds": round(wall_pysim, 2)},
            "same_results": sorted(rtl) == sorted(keys),
            "rtl_minus_pysim": _stats(np.abs(diff)) if diff else None}


def main(argv=None) -> None:     # pragma: no cover - reads the RTL runs, by hand
    from examples.aoa_detect.dut_system import DESIGNS

    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--times", type=Path, default=HERE / "logs" / "dut_runs.json",
                    help="the runs' step times (each run's system_xsi step is its RTL wall time)")
    a = ap.parse_args(argv)
    xsim = {}
    if a.times.exists():
        for k, r in json.loads(a.times.read_text()).items():
            sc, d = k.split(":")
            x = [v for n, v in r["steps"].items() if n.endswith("system_xsi")]
            if sc == SCENARIO and x:
                xsim[int(d)] = x[0]
    rows = [measure(d, xsim.get(d)) for d in DESIGNS]
    out = {"designs": rows}
    for key in ("p99", "timing_misses"):
        a = [r["rtl"][key] for r in rows]
        b = [r["pysim"][key] for r in rows]
        out[f"order_by_{key}"] = {"rtl": [r["design"] for r in sorted(rows, key=lambda r: r["rtl"][key])],
                                  "pysim": [r["design"] for r in sorted(rows, key=lambda r: r["pysim"][key])],
                                  "spearman": spearman(a, b)}
    OUT.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    for r in rows:
        print(r["design"], DESIGNS[r["design"]], "rtl", {k: r["rtl"][k] for k in ("median", "p99", "max", "timing_misses")},
              "pysim", {k: r["pysim"][k] for k in ("median", "p99", "max", "timing_misses", "late")})
    print({k: v for k, v in out.items() if k.startswith("order")})


if __name__ == "__main__":     # pragma: no cover
    main()
