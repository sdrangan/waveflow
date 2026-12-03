"""array_resources.py -- the RTL array engine's resource model (``Pmax`` 1, ``plans/systolic_core_v2.md`` Phase 2a).

    python -m examples.systolic.array_resources fit --c2a <campaign root> --calib <calibration root>

At ``Pmax`` 1 the engine is HLS tasks beside a hand-written array (``waveflow/build/rtl/systolic_array.v``), so
it is priced in two halves:

* the HLS part **per task**, as every engine task is (``waveflow/linalg/cost.py``): the two tasks the array
  brought, ``EngineFeed`` (``systolic_engine_array_feed_task``) and ``EngineCollectAcc``
  (``systolic_engine_collect_acc_task``), their DSPs counted and LUT / FF fitted on the csynth (Vitis HLS
  2025.1) of the ``Pmax``-1 engines built for this phase -- ``engine_scale``'s at 4, 8 and 16 a side, the
  resource sweep's ``p1`` (4 x 8, under ``<campaign root>/../c2a_res``) and the emitter search's units at 8
  and 16 (16-bit operands) -- with the three ``Pmax``-1 fed points (``r8c8_256``, ``r16c16_512``, ``long128``)
  held out, scored once by ``fed_measure csynth``;
* the array **per element**, from implementation (Vivado 2025.1, out of context, ``default`` placement): the
  ``systolic_array`` instance's own utilization (``report_utilization -hierarchical``), its DSPs counted (four
  an element) and LUT / FF fitted on its terms (:data:`waveflow.linalg.cost.ARRAY_TERMS`).

The other tasks keep their sweep-fitted models (``engine_resources.py``), and the kernel's own share its
channel model, the ``core -> collect`` FIFO gone (the sums travel the wrapper's wires).  The record
(:data:`RECORD`) holds every point's csynth per task, the implementation per instance where there is one, the
predictions and their errors -- the HLS part against csynth, the array against implementation.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from examples.systolic import engine_harness as EH
from examples.systolic import engine_scale as ES

HERE = Path(__file__).resolve().parent
RECORD = HERE / "array_resources.json"
COUNTERS = ("lut", "ff", "dsp", "bram")
#: The engines measured: name -> (where under which root, the csynth project, how to build the module).
#: The sizes in use, 4 x 4 to 16 x 16 (Phase 1's one 32 x 32 run is the scaling record, ``core_v2.json``).
ENGINE_POINTS = ("r4c4", "r8c8", "r16c16")
#: The fed points (``fed_measure.py``): held out -- the tasks are not fitted on them, and ``fed_measure csynth``
#: scores them once.  Recorded here with their errors.
FED_POINTS = ("r8c8_256", "r16c16_512", "long128")
UNIT_SIDES = (8, 16)


def _sweep_kernel(name: str):
    from examples.systolic import systolic_sweep as SW

    cfg = SW.params(name)
    return EH.engine(**{k: EH.reg(*v) if k in ("a", "b", "c") else v for k, v in cfg.items()})


def points(c2a: Path, calib: Path) -> dict:
    """``{name: (module, csynth solution dir, impl dir or None)}`` for every point whose csynth exists."""
    from examples.systolic import fed_measure as FM

    out = {}
    for p in ENGINE_POINTS:
        d = c2a / ES.build_dir(p, "none")
        out[p] = (ES.engine_module(p, "none"), d / f"{EH.KERNEL}_proj" / "solution1", d / "impl")
    # the resource sweep's one Pmax-1 point (4 x 8, two column groups a row), rebuilt with the array
    out["p1"] = (_sweep_kernel("p1"), c2a.parent / "c2a_res" / "p1" / f"{EH.KERNEL}_proj" / "solution1", None)
    for p in FED_POINTS:
        d = calib / p
        out[p] = (EH.engine(**FM.POINTS[p]), d / f"{EH.KERNEL}_proj" / "solution1", None)
    for a in UNIT_SIDES:
        from examples.aoa_detect.search_unit import unit_top

        d = c2a / ES.unit_dir(a, "none")
        mod = ES.unit_module(a, "none")
        out[f"unit_a{a}"] = (mod, d / f"{unit_top(8, a)}_proj" / "solution1", d / "impl")
    return {k: v for k, v in out.items() if (v[1] / "syn" / "report").is_dir()}


def attribute(mod, sol: Path) -> dict:
    """The csynth report split per task of *mod* (as ``engine_resources.attribute``): ``top`` and
    ``tasks`` (``[{path, cls, task, rtl, counters}]``)."""
    from waveflow.calib.module_key import walk_modules
    from waveflow.calib.record_store import normalize_resources
    from waveflow.calib.synth_report import SUBBLOCK_MARKER, rtl_prefix
    from waveflow.utils.csynthparse import CsynthParser

    parser = CsynthParser(sol_path=str(sol))
    parser.get_total_resources()
    parser.get_module_resources()
    rows = {n: normalize_resources(r) for n, r in parser.module_info.items()}
    top = normalize_resources(parser.total_resources)
    tasks = []
    for path, comp, _ident in walk_modules(mod):
        if getattr(comp, "sub_comps", None) or not hasattr(comp, "kernel_task"):
            continue
        kt = comp.kernel_task()
        pre = rtl_prefix(kt)
        cand = sorted((n for n in rows if n.startswith(pre) and SUBBLOCK_MARKER not in n), key=len)
        if not cand and kt.task_fn in rows:
            cand = [kt.task_fn]
        if not cand:
            # a csynth taken before the format id moved (the lane types joined the traits; the hardware the same,
            # plans/systolic_core_v2.md): the one row of this task's name
            same = [n for n in rows if n.startswith(kt.task_fn + "_") and SUBBLOCK_MARKER not in n
                    and "_Pipeline_" not in n]
            cand = same if len(same) == 1 else []
        if not cand:
            continue
        tasks.append({"path": path, "cls": type(comp).__name__, "task": kt.task_fn, "rtl": cand[0],
                      "counters": {c: int(rows[cand[0]].get(c, 0)) for c in COUNTERS}})
    return {"top": {c: int(top.get(c, 0)) for c in COUNTERS}, "tasks": tasks}


def engine_of(mod):
    """The ``SystolicEngine`` in *mod* (itself, or a unit's)."""
    return mod if hasattr(mod, "array_kind") else mod.eng


def implemented(impl: Path) -> dict | None:
    """The ``default`` placement's hierarchical utilization: the array instance's and the kernel's rows,
    and the whole design's (``core_impl.report``'s ``hier``)."""
    from examples.systolic import core_impl as CI

    rpt = impl / "default" / "util_hier.rpt"
    if not rpt.is_file():
        return None
    rows = CI.hier(rpt)
    top = rows[next(iter(rows))]                  # the wrapper, first
    # the array beside the kernel: ``array`` in the engine's wrapper, ``<engine>_array`` in a unit's
    inst = next((k for k in rows if "/" not in k and (k == "array" or k.endswith("_array"))), None)
    return {"rows": rows, "top": top, "array": rows.get(inst) if inst else None, "array_inst": inst}


def fit(c2a: Path, calib: Path, array: bool = True) -> dict:
    """Fit and file the two tasks' models and, with *array*, the array's (which needs the implementations);
    write :data:`RECORD`."""
    from waveflow.calib.module_key import walk_modules
    from waveflow.linalg import cost

    pts = points(c2a, calib)
    measured = {n: attribute(m, sol) for n, (m, sol, _i) in pts.items()}
    impls = {n: implemented(i) for n, (_m, _s, i) in pts.items() if i is not None}
    impls = {n: v for n, v in impls.items() if v and v["array"]}
    pdir = cost.platform_dir() / "models"
    prov = {"plan": "plans/systolic_core_v2.md, Phase 2a (the cost model)", "tool": cost.TOOL,
            "part": cost.PART, "date": datetime.now().astimezone().date().isoformat()}
    # the two tasks, on csynth
    samples: dict = {t: [] for t in cost.ARRAY_TASKS}
    for n, (m, _s, _i) in pts.items():
        if n in FED_POINTS:
            continue
        comps = {path: comp for path, comp, _id in walk_modules(m)}
        for t in measured[n]["tasks"]:
            if t["task"] in samples:
                samples[t["task"]].append((n, comps[t["path"]], t["counters"]))
    for task, smp in samples.items():
        mdl = cost.new_model(task, type(smp[0][1])).fit(samples=[(c, k) for _n, c, k in smp])
        path = pdir / task / "params.json"
        mdl.save_model(path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["provenance"] = {**prov, "source": "csynth of the Pmax-1 engines (array_resources.py)",
                                 "fit_points": [n for n, _c, _k in smp], "builds": len(smp)}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    # the array, on implementation
    rows = [{"name": n, "array": engine_of(pts[n][0]).array, **{k: impls[n]["array"][k] for k in ("lut", "ff")}}
            for n in impls]
    coef = None
    if array:
        coef = cost.fit_array(rows)
        coef["model"], coef["provenance"] = cost.SYSTOLIC_ARRAY, {
            **prov, "source": "Vivado 2025.1 out of context, default placement: the systolic_array instance",
            "fit_points": [r["name"] for r in rows]}
        (pdir / cost.SYSTOLIC_ARRAY).mkdir(parents=True, exist_ok=True)
        (pdir / cost.SYSTOLIC_ARRAY / "params.json").write_text(json.dumps(coef, indent=2) + "\n",
                                                                  encoding="utf-8")
    cost.array_model_params.cache_clear()
    cost.engine_channel_model.cache_clear()
    # the errors: each task against csynth, the array against implementation, the HLS part's sum
    plat = cost.platform()
    rec: dict = {"plan": prov["plan"], "tool": cost.TOOL, "part": cost.PART, "points": {}}
    for n, (m, _s, _i) in pts.items():
        comps = {path: comp for path, comp, _id in walk_modules(m)}
        tasks = {}
        for t in measured[n]["tasks"]:
            if t["task"] in samples:
                pred = type(comps[t["path"]]).get_rm(plat).predict(comps[t["path"]])
                tasks[t["task"]] = {"measured": t["counters"],
                                    "predicted": {c: int(pred.get(c, 0)) for c in COUNTERS}}
        e = engine_of(m)
        entry = {"role": "held" if n in FED_POINTS else "fit", "csynth_top": measured[n]["top"], "tasks": tasks,
                 "shape": {k: int(getattr(e.array, k)) for k in ("R", "C", "L", "AW", "BW", "ACCW")}}
        if n in impls and array:
            ap = cost.array_resource_model().predict(e.array)
            entry["impl"] = {"array": {**impls[n]["array"], "predicted": ap,
                                       "per_element": {k: impls[n]["array"][k] / (e.array.R * e.array.C)
                                                       for k in ("lut", "ff", "dsp")}},
                             "top": impls[n]["top"], "instances": {
                                 k: v for k, v in impls[n]["rows"].items() if k.count("/") <= 2}}
        if hasattr(m, "array_kind"):
            entry["kernel_predicted"] = dict(type(m).get_rm(plat).predict(m))
        rec["points"][n] = entry
    errs = {}
    for task in cost.ARRAY_TASKS:
        for n, v in rec["points"].items():
            if task in v["tasks"]:
                meas, pred = v["tasks"][task]["measured"], v["tasks"][task]["predicted"]
                errs.setdefault(task, {})[n] = {c: (pred[c] - meas[c]) / meas[c] if meas[c] else 0.0
                                                for c in ("lut", "ff", "dsp")}
    if array:
        errs["systolic_array"] = {n: {c: (v["impl"]["array"]["predicted"][c] - v["impl"]["array"][c])
                                      / v["impl"]["array"][c] for c in ("lut", "ff", "dsp")}
                                  for n, v in rec["points"].items() if "impl" in v}
    rec["errors"] = errs
    rec["coefficients"] = {"systolic_array": coef}
    RECORD.write_text(json.dumps(rec, indent=1, default=float) + "\n", encoding="utf-8")
    return errs


def main(argv=None) -> None:     # pragma: no cover - by hand, after the builds
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("fit", "fit_tasks"))
    ap.add_argument("--c2a", required=True)
    ap.add_argument("--calib", required=True)
    a = ap.parse_args(argv)
    print(json.dumps(fit(Path(a.c2a).resolve(), Path(a.calib).resolve(), array=a.what == "fit"), indent=1))


if __name__ == "__main__":
    main()
