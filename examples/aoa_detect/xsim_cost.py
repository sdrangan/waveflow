"""xsim_cost.py -- what an xsim run of the whole DUT costs, phase by phase (the design-space study's request of
2026-11-28: the real systolic unit against Part E's stand-in).

    python -m examples.aoa_detect.xsim_cost      # -> examples/aoa_detect/xsim_cost.json

For each built run (its work directory under ``rtl512/xsi_work``, left by ``dut_build`` / ``dut_real``):
the runner's phases one at a time, each timed alone on this machine (Vivado / xsim 2025.1, the system g++
13.3) -- ``rtl`` (``xvlog`` the Verilog, ``xelab`` the snapshot: the elaboration), ``tb`` (the testbench's
compile and link) and ``run`` (the 200-block simulation, into a vectors directory of its own, so the
build's recordings are untouched) -- and checks the timed run recorded what the build's did.  The two runs:
design 6 (the real systolic units on the fed engine) and design 1 (Part E's stand-ins), both on the
200-block timing trace.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import date
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "xsim_cost.json"
RUNS = {"design6_real": ("rate", 6), "design1_standin": ("rate", 1)}
INPUTS = ("samp", "wcmd", "wdat", "rcmd")


def _env() -> dict:
    from waveflow.toolchain.toolchain import _xsi_runner_vars

    return {**os.environ, **_xsi_runner_vars()}


def time_run(scenario: str, design: int) -> dict:
    from examples.aoa_detect import dut_build as db

    work = db.work_of(scenario, design)
    top = db.top(scenario, design)
    tb = f"{top}_tb"
    out: dict = {"work": str(work.relative_to(HERE)), "top": top}
    env = _env()
    for verb in ("rtl", "tb"):
        t = time.perf_counter()
        r = subprocess.run(["bash", "run.sh", top, tb, verb], cwd=work, env=env, capture_output=True, text=True)
        out[f"{verb}_s"] = round(time.perf_counter() - t, 1)
        if r.returncode:
            raise RuntimeError(f"{top} {verb}: {(r.stdout + r.stderr)[-2000:]}")
    vec = work / "timing_run"
    if vec.exists():
        shutil.rmtree(vec)
    vec.mkdir()
    for name in INPUTS:
        shutil.copytree(work / "xsi_run" / "vectors" / name, vec / name)
    t = time.perf_counter()
    r = subprocess.run(["bash", "run.sh", top, tb, "run", str(vec)], cwd=work, env=env, capture_output=True,
                       text=True)
    out["run_s"] = round(time.perf_counter() - t, 1)
    if r.returncode:
        raise RuntimeError(f"{top} run: {(r.stdout + r.stderr)[-2000:]}")
    built = np.fromfile(work / "xsi_run" / "vectors" / "res" / "cycles.bin", dtype="<u8")
    timed = np.fromfile(vec / "res" / "cycles.bin", dtype="<u8")
    out["same_recording"] = bool(np.array_equal(built, timed))
    out["results"], out["last_cycle"] = int(len(timed)), int(timed[-1])
    out["cycles_per_second"] = round(out["last_cycle"] / out["run_s"])
    return out


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    rec = {"tool": "Vivado / xsim 2025.1", "host": f"the lab machine, {os.cpu_count()} cores",
           "date": date.today().isoformat(), "runs": {}}
    for name, (sc, d) in RUNS.items():
        rec["runs"][name] = time_run(sc, d)
        print(name, json.dumps(rec["runs"][name]), flush=True)
    OUT.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
