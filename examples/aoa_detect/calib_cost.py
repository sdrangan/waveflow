"""calib_cost.py -- what calibrating the emitter example's devices costs, from empty build roots
(``plans/aoa_devices_rtl.md``, *Record what each calibration costs*).

For each device's gate flow -- the front end's systems (``capture_system_build``), the vector unit's
(``check_system_build``), the controller's (``ctl_system_build``), the systolic engine's search points
(``examples/systolic/aoa_points``) and the whole DUT (``dut_build``) -- this runs the flow through
``compare`` in a fresh, empty root of its own (the gates' cached roots are not touched) and records every
build step's wall time (``BuildResult.elapsed_seconds``): csynth, the system flow's codegen and crossbar
IP, the Verilog top, pysim, the xsim run, ``compare``.  Each device's points and its total, the whole
design's, and the machine's core count go to ``calib_cost.json`` beside this file.

    python -m examples.aoa_detect.calib_cost --root /a/scratch/dir [--devices capture check ...]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "calib_cost.json"


def _kind(step: str) -> str:
    """A step's kind from its name: the system flow's step names after their prefix."""
    for k in ("csynth", "system_rtl", "xbar", "scenario", "pysim", "system_xsi", "compare", "codegen"):
        if step.endswith(k) or f"{k}." in step or step.endswith(f"_{k}"):
            return k
    return step


def _run(dag, root: Path, throughs: list[str], allow_compare: bool = False) -> list[dict]:
    """Run *dag* through each of *throughs*, every step's wall time once.  *allow_compare*: a run whose
    only failure is ``compare`` (the whole DUT's four-bank design, a strict xfail of its gate) counts."""
    from waveflow.build.build import BuildConfig

    steps, seen = [], set()
    for t in throughs:
        res = dag.run(BuildConfig(root_dir=root, params={}), through=t)
        bad = {k: r.message[-400:] for k, r in res.items() if not r.success}
        if allow_compare:
            bad = {k: v for k, v in bad.items() if not k.endswith("compare")}
        if bad:
            raise RuntimeError(f"{t}: {bad}")
        for name, r in res.items():
            if name in seen or not r.elapsed_seconds:
                continue
            seen.add(name)
            steps.append({"step": name, "kind": _kind(name), "seconds": round(float(r.elapsed_seconds), 2)})
    return steps


def capture(root: Path) -> dict:
    from examples.aoa_detect import capture_system_build as csb

    out = {}
    for nb in (1, 4):
        dag, prefixes = csb.build_dag(nb)
        r = root / f"rtl{512 // nb}"
        r.mkdir(parents=True, exist_ok=True)
        out[f"{nb} bank"] = _run(dag, r, [f"{p}compare" for p in prefixes.values()])
    return out


def check(root: Path) -> dict:
    from examples.aoa_detect import check_system_build as ksb

    dag, prefixes = ksb.build_dag(1)
    r = root / "rtl512"
    r.mkdir(parents=True, exist_ok=True)
    return {"1 bank": _run(dag, r, [f"{p}compare" for p in prefixes.values()])}


def controller(root: Path) -> dict:
    from examples.aoa_detect import ctl_system_build as tsb

    dag, p = tsb.build_dag()
    r = root / "rtl512"
    r.mkdir(parents=True, exist_ok=True)
    return {"2 + 2 units": _run(dag, r, [f"{p}compare"])}


def engine(root: Path) -> dict:
    from examples.systolic import aoa_points as ap

    out = {}
    for name in ap.POINTS:
        cfg = {**ap.SEARCH, **ap.POINTS[name]}
        dag, _mod = ap.build_dag(cfg)
        r = root / name
        r.mkdir(parents=True, exist_ok=True)
        out[name] = _run(dag, r, [f"{k}_compare" for k in ap.WORKLOADS])
    return out


def dut(root: Path) -> dict:
    from examples.aoa_detect import dut_build as dbm

    out = {}
    for nb in sorted({dbm.banks(d) for _n, d in dbm.RUNS}):
        dag, prefixes = dbm.build_dag([r for r in dbm.RUNS if dbm.banks(r[1]) == nb])
        r = root / f"rtl{512 // nb}"
        r.mkdir(parents=True, exist_ok=True)
        out[f"{nb} bank"] = _run(dag, r, [f"{p}compare" for p in prefixes.values()], allow_compare=True)
    return out


DEVICES = {"capture": capture, "check": check, "controller": controller, "engine": engine, "dut": dut}


def summary(data: dict) -> dict:
    out = {}
    for dev, points in data.items():
        if not isinstance(points, dict) or dev.startswith("_"):
            continue
        per = {p: round(sum(s["seconds"] for s in steps), 1) for p, steps in points.items()}
        kinds = {}
        for steps in points.values():
            for s in steps:
                kinds[s["kind"]] = round(kinds.get(s["kind"], 0) + s["seconds"], 1)
        out[dev] = {"points": len(per), "seconds_per_point": per, "seconds": round(sum(per.values()), 1),
                    "by_kind": kinds}
    out["_total_seconds"] = round(sum(v["seconds"] for k, v in out.items() if not k.startswith("_")), 1)
    return out


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--devices", nargs="*", default=list(DEVICES))
    a = ap.parse_args(argv)
    base = Path(a.root).resolve()
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    for dev in a.devices:
        root = base / dev
        if root.exists():
            shutil.rmtree(root)                # empty: every step runs
        root.mkdir(parents=True)
        t = time.time()
        data[dev] = DEVICES[dev](root)
        data["_wall"] = {**data.get("_wall", {}), dev: round(time.time() - t, 1)}
        data["_machine"] = {"cores": os.cpu_count(), "tool": "Vitis HLS / Vivado 2025.1",
                            "date": date.today().isoformat()}
        data["_summary"] = summary(data)
        OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print(dev, data["_summary"].get(dev), flush=True)


if __name__ == "__main__":     # pragma: no cover
    main()
