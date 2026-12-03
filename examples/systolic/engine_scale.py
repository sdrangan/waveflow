"""engine_scale.py -- ``SystolicEngine``'s timing against the array's size: the core's scaling options
(``waveflow.linalg.systolic_engine.CORE_OPTIONS``: ``no_store``, ``systolic_drain``, ``free_run``)
measured alone and together, on the engine and on the emitter search's systolic unit
(``examples/aoa_detect/search_unit.py``), and the engine with all three across array sizes
(``plans/aoa_devices_rtl.md``, "the engine's timing against the array's size").

    python -m examples.systolic.engine_scale build  --root DIR [--points r8c8 ...] [--opts none all ...]
    python -m examples.systolic.engine_scale units  --root DIR [--sides 8 16] [--opts ...]
    python -m examples.systolic.engine_scale impl   --root DIR (--points ... | --sides ...) [--opts ...]
    python -m examples.systolic.engine_scale report --root DIR        # -> examples/systolic/engine_scale.json

``build``: each point's engine with each option set -- csynth (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), then
pysim and XSI through ``compare`` on the search's two commands (``aoa_points``' workloads: the Gram matrix
and the scan, each alone and back to back), or on the engine's ``fed`` workload where the search's
``m = 16`` is not a multiple of the array's side.  ``units``: the systolic unit at that side and options,
its five scenarios through ``compare`` (``search_system_build``).  ``impl``: Vivado 2025.1 out of context
at 4 ns in each build's project (``fed_impl``).  ``report``: csynth, the core's step loop (its depth and
II), the implementation (WNS, the worst path, LUT, FF, DSP, BRAM, URAM) and the cycles, per build.

An option set is named by its tag (:data:`TAGS`); the default (``none``) at the engine points is today's
engine, measured in ``fed_impl.json`` / ``aoa_points.json``, and the units' in ``search_impl.json``.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

from examples.systolic import aoa_points as AP
from examples.systolic import engine_harness as EH

HERE = Path(__file__).resolve().parent
OUT = HERE / "engine_scale.json"
AB = dict(a=EH.reg(12, 4), b=EH.reg(12, 4))
#: The fed engine at each array side: ``Kmax`` 256 in one panel (``Pmax`` 1), ``GRAM`` (``a == b``), ``Nmax``
#: 256, the word that holds ``C`` values (32-bit complex values: 128, 256, 512 bits).  ``r8c8`` and
#: ``r16c16`` are ``aoa_points``' ``r8c8l8_fed`` and ``r16c16l16_fed`` (``r16c16`` is ``fed_impl``'s
#: ``r16c16_512`` too); ``r32c32`` needs ``Mmax`` 32 (``R | Mmax``).
POINTS = {
    "r4c4": dict(Mmax=16, Kmax=256, Nmax=256, Pmax=1, R=4, C=4, L=4, word_bits=128, **AB),
    "r8c8": {**AP.SEARCH, **AP.FED8},
    "r16c16": {**AP.SEARCH, **AP.FED},
    "r32c32": dict(Mmax=32, Kmax=256, Nmax=256, Pmax=1, R=32, C=32, L=32, word_bits=512, **AB),
}
#: The option sets, by tag.
TAGS = {"none": (), "ns": ("no_store",), "sd": ("systolic_drain",), "fr": ("free_run",),
        "all": ("free_run", "no_store", "systolic_drain"),
        # plans/systolic_core_v2.md, candidate (e): the array as RTL beside the HLS (flat pysim)
        "rtl": ("rtl_array",),
        # candidate (b): the same design with the array a free-running HLS task
        "hlsa": ("hls_array",),
        # candidate (a): row groups of ROWS_NR rows, a free-running task each
        "hlsr": ("hls_rows",)}
#: The systolic unit's build directory and top, by side and tag.
UNIT_SIDES = (8, 16)


def _flat(tag: str) -> bool:
    """The option set's engine has no task-level pysim (the free-running array): flat."""
    return bool({"rtl_array", "hls_array", "hls_rows"} & set(TAGS[tag]))


def engine_cls(tag: str):
    from waveflow.linalg.systolic_engine import with_core_options

    return with_core_options(AP.search_engine(), *TAGS[tag])


def workloads(point: str) -> tuple[str, ...]:
    """The search's commands where the array's side divides its ``m = 16``; else the engine's ``fed``."""
    return AP.WORKLOADS if 16 % int(POINTS[point]["R"]) == 0 else ("fed",)


def build_dir(point: str, tag: str) -> str:
    return f"{point}_{tag}"


def unit_dir(A: int, tag: str) -> str:
    return f"unit_a{A}_{tag}"


def build_dag(point: str, tag: str, n_cycles: int = 600_000):
    from waveflow.build.build import BuildDag
    from waveflow.build.system_dag import add_system_steps
    from waveflow.hw.harness import harness
    from waveflow.simulation.simulation import Simulation

    cls = engine_cls(tag)
    cfg = dict(POINTS[point], **({"pysim": "flat"} if _flat(tag) else {}))
    dag = BuildDag()
    dag.add(EH.EngineCodegenStep(name="codegen", cfg={**cfg, "cls": cls}))
    mods = {}
    for kind in workloads(point):
        m = cls(name=EH.KERNEL, sim=Simulation(), **{**EH.CENTRE, **cfg})
        add_system_steps(dag, harness(m, workload=kind, n_cycles=n_cycles), work_dir=EH.WORK_DIR,
                         top=AP.top(kind), prefix=f"{kind}_")
        mods[kind] = m
    return dag, mods


def build(point: str, tag: str, root: Path) -> dict:
    """csynth, then each workload through ``compare``: each command's end at RTL and pysim's cycles."""
    from examples.systolic.systolic_measure import _cycles, _job_ends

    d = Path(root) / build_dir(point, tag)
    d.mkdir(parents=True, exist_ok=True)
    conf = EH.build_config(d)
    dag, mods = build_dag(point, tag)
    out = {"point": point, "opts": list(TAGS[tag]), "tool": conf.vitis_version, "runs": {}}
    for kind, m in mods.items():
        res = dag.run(conf, through=f"{kind}_compare")
        bad = {k: r.message[-800:] for k, r in res.items() if not r.success}
        rec = {"ok": not bad, "failed": bad or None}
        if not bad:
            work = d / EH.WORK_DIR / f"{kind}_{AP.top(kind)}"
            rec["ends"] = _job_ends(m.golden(kind)["s_out"], _cycles(work / "xsi_run" / "vectors", "s_out"), 2)
            rec["pysim_cycles"] = json.loads((work / "pysim.json").read_text(encoding="utf-8"))["cycles"]
        out["runs"][kind] = rec
        print(point, tag, kind, "ok" if not bad else bad, rec.get("ends"), flush=True)
    (d / "build.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


def build_unit(A: int, tag: str, root: Path) -> dict:
    """The systolic unit at side *A* with the option set: its five scenarios through ``compare``; a search
    alone (``late``'s first job) and back to back (``values0``), from its job's acceptance to its result
    and from the block's last word (pysim's read) to its result."""
    import warnings

    import numpy as np

    from examples.aoa_detect import search_system_build as SB
    from examples.aoa_detect.search_system import (
        pysim_job_cycles,
        rtl_job_cycles,
        search_system,
    )
    from waveflow.build.build import BuildConfig

    opts = TAGS[tag]
    d = Path(root) / unit_dir(A, tag)
    dag, prefixes = SB.build_dag(SB.RUNS, A=A, opts=opts)
    out = {"A": A, "opts": list(opts), "scenarios": {}}
    for sc, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=d, params={}), through=f"{p}compare")
        bad = {k: r.message[-800:] for k, r in res.items() if not r.success}
        rec = {"ok": not bad, "failed": bad or None}
        if not bad:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                s = search_system(sc, A=A, opts=opts)
            s.run()
            py, rtl = pysim_job_cycles(s), rtl_job_cycles(SB.work_of(sc, d, A=A, opts=opts), s)
            ends = np.array([b for _a, b in rtl])
            rec.update(jobs=len(rtl), alone=rtl[0][1] - rtl[0][0], rtl_minus_pysim=[
                int(min(r[1] - q[1] for r, q in zip(rtl, py))), int(max(r[1] - q[1] for r, q in zip(rtl, py)))],
                period=float(np.median(np.diff(ends))) if len(ends) > 1 else None,
                read=round((s.device.log[0][2] - s.device.log[0][1]) * 250e6))
        out["scenarios"][sc] = rec
        print("unit", A, tag, sc, "ok" if not bad else bad, {k: rec.get(k) for k in ("alone", "period")}, flush=True)
    late = out["scenarios"].get("late", {})
    if late.get("ok"):
        out["alone"], out["after_block"] = late["alone"], late["alone"] - late["read"]
    v0 = out["scenarios"].get("values0", {})
    if v0.get("ok"):
        out["back_to_back"] = v0["period"]
    (d / "build.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


def _step_loop(proj: Path) -> dict:
    """The core's step loop in csynth's report: its iteration latency (the pipeline's depth) and II."""
    for f in sorted((proj / "solution1" / "syn" / "report").glob("*Pipeline_STEP*_csynth.rpt")):
        m = re.search(r"\|- (STEP\w*)\s*\|\s*(\d+)\|\s*(\d+)\|\s*(\d+)\|\s*(\d+)\|\s*(\d+)\|", f.read_text())
        if m:
            return {"loop": m.group(1), "depth": int(m.group(4)), "ii": int(m.group(5))}
    return {}


def worst_path(proj: Path, top: str) -> dict:
    """The routed timing report's worst path: slack, source and destination (the HLS names), its delay,
    the share that is routing, and its logic levels."""
    f = proj / "solution1" / "impl" / "verilog" / "report" / f"{top}_timing_paths_routed.rpt"
    if not f.is_file():
        return {}
    txt = f.read_text(errors="replace")
    i = txt.find("Slack")
    blk = txt[i:i + 4000]

    def grab(pat, conv=str):
        m = re.search(pat, blk)
        return conv(m.group(1)) if m else None

    def name(s):
        s = s.replace("bd_0_i/hls_inst/inst/", "")
        return re.sub(r"_fu_\d+|_U\d+", "", s)
    return {"slack_ns": grab(r"Slack \((?:MET|VIOLATED)\)\s*:\s*(-?[\d.]+)ns", float),
            "source": name(grab(r"Source:\s+(\S+)") or ""), "destination": name(grab(r"Destination:\s+(\S+)") or ""),
            "delay_ns": grab(r"Data Path Delay:\s+([\d.]+)ns", float),
            "route_pct": grab(r"route [\d.]+ns \(([\d.]+)%\)", float),
            "levels": grab(r"Logic Levels:\s+(\d+)", int), "cells": grab(r"Logic Levels:\s+\d+\s+\(([^)]*)\)")}


def impl3(name: str, root: Path, top: str, module=None, parallel: int = 3, threads: int = 4,
          runs=None) -> dict:
    """``core_impl``'s flow on build *name*: one synthesis, then the three placements (``default``,
    ``explore``, ``alt``), *parallel* at a time; *module* the engine or unit the top was built from
    (its wrapper is rendered beside the build when it has RTL beside it)."""
    from concurrent.futures import ThreadPoolExecutor

    from examples.systolic import core_impl as CI

    d = Path(root) / name
    if module is not None and getattr(module, "rtl_mods", None):
        CI.write_wrapper(d, module)
    if (d / "impl" / "post_synth.dcp").is_file() and (d / "impl" / "synth.json").is_file():
        s = json.loads((d / "impl" / "synth.json").read_text())        # synthesized already: reuse
    else:
        s = CI.synth(d, top, threads=4)   # 4: synthesis's helper processes take about 2.5 GB each
    if not s["ok"]:
        return {"name": name, "synth": s}
    todo = [r for r in (runs or list(CI.RUNS)) if not (d / "impl" / r / "timing.rpt").is_file()]
    with ThreadPoolExecutor(max_workers=parallel) as ex:
        done = list(ex.map(lambda r: CI.run(d, r, threads), todo))
    return {"name": name, "synth": s, "runs": done, "report": CI.report(d)}


def engine_module(point: str, tag: str):
    """The engine *point* with option set *tag*, as its build made it."""
    from waveflow.simulation.simulation import Simulation

    cfg = dict(POINTS[point], **({"pysim": "flat"} if _flat(tag) else {}))
    return engine_cls(tag)(name=EH.KERNEL, sim=Simulation(), **{**EH.CENTRE, **cfg})


def unit_module(A: int, tag: str):
    """The systolic unit at side *A* with option set *tag*, named for its top."""
    from examples.aoa_detect.search_unit import search_device, unit_top
    from waveflow.simulation.simulation import Simulation

    return search_device(8, A, TAGS[tag])(name=unit_top(8, A, TAGS[tag]), sim=Simulation())


V2_OUT = HERE / "core_v2.json"


def report_v2(root: Path) -> dict:
    """``plans/systolic_core_v2.md``'s record: per build (the engine at each point, the unit at each
    side, each option set built), its csynth, its step loop, its cycles at RTL (the engine's command
    ends on the search's workloads; the unit's job alone and back to back) and ``core_impl``'s three
    placements (WNS, failing endpoints, WHS, LUT / FF / DSP / BRAM, the worst paths) ->
    ``examples/systolic/core_v2.json``."""
    from examples.aoa_detect.search_unit import ENGINES, unit_top
    from examples.systolic.systolic_measure import _resources

    root = Path(root)
    data = json.loads(V2_OUT.read_text(encoding="utf-8")) if V2_OUT.exists() else {}
    for kind, names in (("engine", [(build_dir(p, t), EH.KERNEL, _params(POINTS[p], t))
                                    for p in POINTS for t in TAGS]),
                        ("unit", [(unit_dir(A, t), unit_top(8, A, TAGS[t]),
                                   {"A": A, **{k: v for k, v in ENGINES[A].items()}, "opts": list(TAGS[t])})
                                  for A in UNIT_SIDES for t in TAGS])):
        sect = data.setdefault(kind, {})
        for name, top, params in names:
            d = root / name
            proj = d / f"{top}_proj"
            if not (proj / _CSYNTH).is_file():
                continue
            rec = {"top": top, "params": params, "csynth": _resources(proj), "step_loop": _step_loop(proj)}
            if (d / "build.json").is_file():
                b = json.loads((d / "build.json").read_text(encoding="utf-8"))
                if kind == "engine":
                    rec["ends"] = {w: r.get("ends") for w, r in b.get("runs", {}).items()}
                    rec["compare_ok"] = all(r.get("ok") for r in b.get("runs", {}).values())
                    pair = rec["ends"].get("aoa_pair")
                    if pair and len(pair) == 4:
                        rec["search_b2b"] = pair[3] - pair[1]
                else:
                    rec.update({k: b.get(k) for k in ("alone", "after_block", "back_to_back")})
                    rec["compare_ok"] = all(r.get("ok") for r in b.get("scenarios", {}).values())
            if (d / "impl.json").is_file():
                rec["impl"] = json.loads((d / "impl.json").read_text(encoding="utf-8"))
            sect[name] = rec
    data["tool"] = "Vitis HLS / Vivado / xsim 2025.1, xczu48dr-ffvg1517-2-e at 4 ns"
    data["date"] = date.today().isoformat()
    V2_OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return data


def impl(name: str, root: Path, top: str) -> dict:
    from examples.systolic import fed_impl as FI

    return FI.run(name, Path(root), top)


def report_one(name: str, root: Path, top: str, params: dict) -> dict:
    from examples.systolic import fed_impl as FI
    from examples.systolic.systolic_measure import _resources

    d = Path(root) / name
    proj = d / f"{top}_proj"
    rec = {"top": top, "params": params, "csynth": _resources(proj), "step_loop": _step_loop(proj)}
    b = d / "build.json"
    if b.is_file():
        rec["build"] = json.loads(b.read_text(encoding="utf-8"))
    if (d / "impl.seconds").is_file():
        r = FI.report(name, Path(root), top, params)
        rec.update(impl=r["impl"], impl_over_csynth=r["impl_over_csynth"], impl_seconds=r["impl_seconds"],
                   worst_path=worst_path(proj, top))
    return rec


def _params(cfg: dict, tag: str) -> dict:
    return {**{k: [v.W, v.int_bits] if hasattr(v, "int_bits") else v for k, v in cfg.items()},
            "opts": list(TAGS[tag])}


#: A build is reported once its csynth is done.
_CSYNTH = Path("solution1") / "syn" / "report" / "csynth.xml"


def report(root: Path) -> dict:
    from examples.aoa_detect.search_unit import ENGINES, unit_top

    root = Path(root)
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    data.setdefault("engine", {})
    data.setdefault("unit", {})
    for point in POINTS:
        for tag in TAGS:
            if (root / build_dir(point, tag) / f"{EH.KERNEL}_proj" / _CSYNTH).is_file():
                data["engine"][build_dir(point, tag)] = report_one(build_dir(point, tag), root, EH.KERNEL,
                                                                   _params(POINTS[point], tag))
    for A in UNIT_SIDES:
        for tag in TAGS:
            top = unit_top(8, A, TAGS[tag])
            if (root / unit_dir(A, tag) / f"{top}_proj" / _CSYNTH).is_file():
                data["unit"][unit_dir(A, tag)] = report_one(unit_dir(A, tag), root, top,
                                                            {"A": A, **ENGINES[A], "opts": list(TAGS[tag])})
    data["tool"] = "Vitis HLS / Vivado / xsim 2025.1, xczu48dr-ffvg1517-2-e at 4 ns"
    data["date"] = date.today().isoformat()
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return data


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    from examples.aoa_detect.search_unit import unit_top

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("build", "units", "impl", "impl3", "report", "report_v2"))
    ap.add_argument("--root", required=True)
    ap.add_argument("--points", nargs="*", default=[])
    ap.add_argument("--sides", nargs="*", type=int, default=[])
    ap.add_argument("--opts", nargs="*", default=list(TAGS)[1:], choices=list(TAGS))
    ap.add_argument("--parallel", type=int, default=3, help="impl3: placements at a time")
    ap.add_argument("--runs", nargs="*", default=None, help="impl3: the placements (default all three)")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.what == "build":
        for point in a.points:
            for tag in a.opts:
                build(point, tag, root)
    elif a.what == "units":
        for A in a.sides:
            for tag in a.opts:
                build_unit(A, tag, root)
    elif a.what == "impl3":      # plans/systolic_core_v2.md: three placements, one flow for all
        for point in a.points:
            for tag in a.opts:
                print(impl3(build_dir(point, tag), root, EH.KERNEL, engine_module(point, tag),
                            parallel=a.parallel, runs=a.runs), flush=True)
        for A in a.sides:
            for tag in a.opts:
                print(impl3(unit_dir(A, tag), root, unit_top(8, A, TAGS[tag]), unit_module(A, tag),
                            parallel=a.parallel, runs=a.runs), flush=True)
    elif a.what == "impl":
        for point in a.points:
            for tag in a.opts:
                print(impl(build_dir(point, tag), root, EH.KERNEL), flush=True)
        for A in a.sides:
            for tag in a.opts:
                print(impl(unit_dir(A, tag), root, unit_top(8, A, TAGS[tag])), flush=True)
    elif a.what == "report_v2":
        d = report_v2(root)
        print(len(d.get("engine", {})), "engine builds,", len(d.get("unit", {})), "unit builds", flush=True)
    else:
        d = report(root)
        print(len(d["engine"]), "engine builds,", len(d["unit"]), "unit builds", flush=True)


if __name__ == "__main__":     # pragma: no cover
    main()
