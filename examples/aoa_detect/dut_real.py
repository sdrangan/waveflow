"""dut_real.py -- the whole DUT with the real systolic unit at RTL against pysim, and what xsim costs
(``plans/aoa_devices_rtl.md``, Part E with Part D's unit; the design-space study's request of 2026-11-28).

    python -m examples.aoa_detect.dut_real run        # the system flow through compare (dut_build REAL_RUNS)
    python -m examples.aoa_detect.dut_real report     # -> examples/aoa_detect/dut_real.json

Design 6 (``dut_system.DESIGNS``): one 512-bit bank, two systolic units on the fed engine
(``search_unit.SearchDevice``: one ``SystolicEngine`` 16 x 16, 512-bit words, ``GRAM``, ``Kmax`` 256, and its
sequencer), one vector unit, catch-up, ``R`` = 4, 16 credits -- on the 200-block timing trace
(``timing_workload(seed=1)``, 2,083 cycles a block).  ``report`` reads the run (xsim 2025.1) and records
every result message's decision time at RTL beside the model's (``AoaSystem``, the systolic unit's time
``units.ENGINE_FED_CYCLES``) and the DUT's own pysim's (the devices' models), their percentiles, each
result's end, the capture's counters, and the xsim run's cost: the Verilog compile (``xvlog``), the
elaboration (``xelab``) and the simulation, by the files' times.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "dut_real.json"
RUN = ("rate", 6)


def run() -> dict:
    """The system flow through ``compare`` for :data:`RUN`, its wall time by step."""
    from examples.aoa_detect import dut_build as db
    from waveflow.build.build import BuildConfig

    dag, prefixes = db.build_dag([RUN])
    p = prefixes[RUN]
    res = dag.run(BuildConfig(root_dir=db.root(1), params={}), through=f"{p}compare")
    return {k: {"ok": r.success, "seconds": round(getattr(r, "elapsed_seconds", 0) or 0, 1),
                "message": "" if r.success else r.message[-1500:]} for k, r in res.items()}


def _cycles(work: Path, name: str) -> np.ndarray:
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


def _bursts(work: Path, name: str) -> list:
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(work / "xsi_run" / "vectors" / name))


def xsim_cost(work: Path) -> dict:
    """The run's xsim phases by its files' times: ``xvlog`` (the compile; its log's start to end is not
    kept, so from the testbench binary to the log), ``xelab`` (the elaboration: the compile's log to the
    elaboration's) and the simulation (the elaboration's log to the last recording)."""
    t = {n: (work / n).stat().st_mtime for n in ("xvlog.log", "xelab.log") if (work / n).exists()}
    vec = work / "xsi_run" / "vectors"
    last = max(f.stat().st_mtime for f in vec.rglob("cycles.bin"))
    tb = min((f.stat().st_mtime for f in work.glob("*_tb.bin")), default=None)
    out = {"elaboration_s": round(t["xelab.log"] - t["xvlog.log"], 1),
           "simulation_s": round(last - t["xelab.log"], 1)}
    if tb is not None and tb < t["xvlog.log"]:
        out["xvlog_s"] = round(t["xvlog.log"] - tb, 1)
    return out


def _pct(x) -> dict:
    x = np.asarray(x, dtype=float)
    return {k: round(float(np.percentile(x, q)), 1) for k, q in (("p50", 50), ("p90", 90), ("p99", 99))} | {
        "max": float(x.max()), "mean": round(float(x.mean()), 1), "n": int(len(x))}


def _bound() -> int:
    """Part E's bound on each result's decision time, RTL against the model: (readers - 1) bursts of the
    shared front (``archive/tests/examples/test_aoa_dut_xsi.bound``: 19 cycles a burst)."""
    from examples.aoa_detect.dut_system import DESIGNS

    _nb, ns, nc, _cu = DESIGNS[RUN[1]]
    return (ns + nc - 1) * 19


def report() -> dict:
    import warnings

    from examples.aoa_detect import dut_build as db
    from examples.aoa_detect.dut_system import (counters_of, decision_times, decisions, dut_system, model,
                                                results_of)

    work = db.work_of(*RUN)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sysm = dut_system(*RUN[:1], design=RUN[1])
    msgs = results_of(_bursts(work, "res"))
    res_cyc, samp_acc = _cycles(work, "res"), _cycles(work, "samp_acc")
    rtl = decision_times(msgs, res_cyc, samp_acc, sysm)
    m = model(RUN[0], RUN[1])
    mod = {(int(r.block), int(r.channel), int(r.kind)): float(x) for (r, _), x in zip(m.results, m.decision_times())}
    # the DUT's own pysim: the devices' models, word for word what compare holds the RTL to
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ps = dut_system(*RUN[:1], design=RUN[1])
    ps.run()
    pmsgs = results_of(ps.res.words)
    per = 1.0 / 250e6
    pres = [round(t / per) for t, _w in ps.res.arrivals]
    nw = sysm.kernel.C * sysm.kernel.B
    first = 400   # dut_system.SAMPLES_START
    # pysim's block ends: the samples' acceptance as its driver paces them (the RTL's, recorded)
    pys = {}
    last = np.asarray(samp_acc, dtype=np.int64).reshape(-1, nw)[:, -1]
    for msg, c in zip(pmsgs, pres):
        pys[int(msg.block), int(msg.channel), int(msg.kind)] = int(c) - int(last[int(msg.block)])
    keys = sorted(mod)
    same = sorted(decisions(msgs)) == sorted(m.decisions()) == sorted(decisions(pmsgs))
    d_model = np.array([rtl[k] - mod[k] for k in keys])
    d_pysim = np.array([rtl[k] - pys[k] for k in keys if k in pys])
    c = counters_of(_bursts(work, "out"), sysm.kernel.bank_bits)
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    from examples.aoa_detect.schemas import Kind

    kinds = {int(Kind.ARRIVAL): "arrival", int(Kind.DEPARTURE): "departure"}
    over = [k for k in keys if abs(rtl[k] - mod[k]) > _bound()]
    return {
        "design": {"banks": 1, "search_units": 2, "check_units": 1, "catch_up": True, "R": 4, "credits": 16,
                   "unit": "real: SearchDevice on SystolicEngine 16x16, 512-bit, GRAM, Kmax 256"},
        "trace": "timing_workload(seed=1), 200 blocks at 2,083 cycles", "tool": "xsim / Vitis HLS 2025.1",
        "date": date.today().isoformat(),
        "compare_trace_mismatches": cmp.get("trace_mismatches"),
        "same_results": same, "results": len(msgs),
        "decision_time_cycles": {"rtl": _pct(list(rtl.values())), "model": _pct(list(mod.values())),
                                 "dut_pysim": _pct(list(pys.values()))},
        "rtl_minus_model": _pct(np.abs(d_model)) | {"signed_mean": round(float(d_model.mean()), 1)},
        "bound_cycles": _bound(),
        "over_bound": {"n": len(over), "arrival": sum(1 for k in over if k[2] == int(Kind.ARRIVAL)),
                       "departure": sum(1 for k in over if k[2] == int(Kind.DEPARTURE))},
        "by_kind": {kinds[kd]: {"rtl": _pct([rtl[k] for k in keys if k[2] == kd]),
                                "model": _pct([mod[k] for k in keys if k[2] == kd]),
                                "rtl_minus_model": _pct([abs(rtl[k] - mod[k]) for k in keys if k[2] == kd])}
                    for kd in (int(Kind.ARRIVAL), int(Kind.DEPARTURE))},
        "rtl_minus_dut_pysim": _pct(np.abs(d_pysim)) | {"signed_mean": round(float(d_pysim.mean()), 1)},
        "counters": {"rtl": c, "model": {k: int(v) for k, v in m.cap.counts.items()
                                         if k in ("blocks", "notified", "dropped")}},
        "results_detail": [{"block": k[0], "channel": k[1], "kind": kinds.get(k[2], k[2]),
                            "rtl": rtl[k], "model": round(mod[k], 1), "dut_pysim": pys.get(k)} for k in keys],
        "last_result_cycle": int(res_cyc[-1]), "first_samples_cycle": first,
        "xsim": xsim_cost(work),
    }


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    a = ap.parse_args(argv)
    if a.what == "run":
        print(json.dumps(run(), indent=1))
        return
    rec = report()
    OUT.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in rec.items() if k != "results_detail"}, indent=1))


if __name__ == "__main__":     # pragma: no cover
    main()
