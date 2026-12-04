"""fed_measure.py -- the fed systolic engine's csynth points, its cost model against them, and the core's
timed phase calibrated at the fed point (``plans/systolic_engine_fed.md``).

    python -m examples.systolic.fed_measure csynth    --root DIR [--points ...]   # csynth each point
    python -m examples.systolic.fed_measure calibrate --root DIR [--points ...]   # file the feeder's phase
      -> examples/systolic/fed_points.json

The points (Vitis HLS 2025.1, ``xczu48dr-ffvg1517-2-e`` at 4 ns, the search's sizes ``Mmax`` 16,
``Nmax`` 256): each extension alone on the 16 x 16 array at 16 lanes -- ``wide512`` (512-bit words),
``gram128`` (``a == b``, so ``GRAM``; 128-bit words), ``long128`` (``Kmax`` 256 in one panel; 128-bit
words) -- and all three together, ``r16c16_512`` (and ``r8c8_256``, the 8 x 8 gate point), against the
engine as built at 16 x 16 (``aoa_points.json``'s ``r16c16l16``).  For each, csynth's estimate (the
clock, DSP, LUT, FF, BRAM), csynth's wall time, and what the engine's cost model
(``SystolicEngine.get_rm``, ``waveflow.linalg.cost``) predicts for it -- at ``Pmax`` 1 the HLS part, which
is what csynth sees (the RTL array beside it is priced on implementation, ``array_resources.py``).
``calibrate`` runs the harness's calibration (``engine_harness.build_dag(calibrate=True)``) at a point of
:func:`calib_points`, fitting the panel phase of the RTL array's feeder (``EngineFeed``) at RTL and filing it
in ``waveflow/linalg/calib`` (``plans/systolic_core_v2.md``, Phase 2a; the HLS core's before).
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

from examples.systolic import engine_csim as EC
from examples.systolic import engine_harness as EH
from examples.systolic.systolic_measure import _resources

HERE = Path(__file__).resolve().parent
OUT = HERE / "fed_points.json"
COUNTERS = ("dsp", "lut", "ff", "bram")
S16 = dict(Mmax=16, Nmax=256, R=16, C=16, L=16)
AB = dict(a=EH.reg(12, 4), b=EH.reg(12, 4))
POINTS = {
    "wide512": dict(S16, Kmax=16, Pmax=16, word_bits=512),
    "gram128": dict(S16, Kmax=16, Pmax=16, word_bits=128, **AB),
    "long128": dict(S16, Kmax=256, Pmax=1, word_bits=128),
    "r16c16_512": EC.FED_POINTS["r16c16_512"],
    "r8c8_256": EC.FED_POINTS["r8c8_256"],
}


def unit_point(A: int) -> dict:
    """The emitter search unit's engine at side *A* (``examples/aoa_detect/search_unit.py``: ``c_gram``,
    ``a = b`` the stored 16-bit integers), as a configuration of the harness's engine."""
    from examples.aoa_detect import search_unit as SU
    from examples.aoa_detect.golden import AoaGolden

    g = AoaGolden()
    f = SU.formats(g)
    return dict(SU.ENGINES[int(A)], a=f["a"], b=f["b"], c=f["c"], cls=SU.unit_engine(g))


#: The RTL run's length where the default 200,000 cycles is too short: the unit's 8 x 8 engine (16-bit
#: operands, 256-bit words) runs the calibration workload in about 520,000.
CALIB_CYCLES = {"unit8": 800_000}


def calib_points() -> dict:
    """Where the RTL array's feeder is calibrated (``Pmax`` 1, ``plans/systolic_core_v2.md`` Phase 2a): the
    two fed points and the search unit's engine at 16 and 8 a side."""
    return {"r16c16_512": POINTS["r16c16_512"], "r8c8_256": POINTS["r8c8_256"],
            "unit16": unit_point(16), "unit8": unit_point(8)}


def _json_cfg(cfg: dict) -> dict:
    return {k: [v.W, v.int_bits] if hasattr(v, "int_bits") else v for k, v in cfg.items()}


def predict(name: str) -> dict:
    """The engine's cost model at point *name*: what csynth synthesizes -- the kernel, whole, less the RTL
    array beside it at ``Pmax`` 1 (priced against implementation, ``array_resources.py``)."""
    from waveflow.linalg import cost

    k = EH.engine(**POINTS[name])
    pred = dict(type(k).get_rm(cost.platform()).predict(k))
    arr = cost.engine_array_of(k)            # in the engine's own share; not in csynth
    less = cost.array_resource_model().predict(arr) if arr is not None else {}
    return {c: round(pred[c] - less.get(c, 0)) for c in ("dsp", "lut", "ff", "bram")}


def _csynth_log(r: Path) -> dict:
    """csynth's own wall time and peak memory, from its log (a cached step reports neither)."""
    import re

    txt = (r / "logs" / "hls_run_tcl.log").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"Total elapsed time: ([\d.]+) seconds; peak allocated memory: ([\d.]+) (GB|MB)", txt)
    if not m:
        return {}
    gb = float(m.group(2)) / (1024.0 if m.group(3) == "MB" else 1.0)
    return {"csynth_seconds": float(m.group(1)), "csynth_peak_gb": round(gb, 2)}


def tasks(name: str, proj: Path) -> dict:
    """Per task, csynth's counters and the model's (``engine_resources.attribute``'s split)."""
    from waveflow.calib.record_store import normalize_resources
    from waveflow.calib.synth_report import SUBBLOCK_MARKER, rtl_prefix
    from waveflow.linalg import cost
    from waveflow.utils.csynthparse import CsynthParser

    k = EH.engine(**POINTS[name])
    parser = CsynthParser(sol_path=str(proj / "solution1"))
    parser.get_total_resources()
    parser.get_module_resources()
    rows = {n: normalize_resources(r) for n, r in parser.module_info.items()}
    top = normalize_resources(parser.total_resources)
    out, used = {}, {c: 0 for c in COUNTERS}
    arr = cost.engine_array_of(k)
    apred = {c: int(cost.array_resource_model().predict(arr).get(c, 0)) for c in COUNTERS} if arr is not None \
        else None
    for path, comp, model in type(k).get_rm(cost.platform()).parts(k):
        pred = {c: int(model.predict(comp).get(c, 0)) for c in COUNTERS}
        if getattr(comp, "sub_comps", None):
            if comp is k and apred is not None:      # the array is in the share; csynth has none of it
                out["array"] = {"model": apred}
                pred = {c: pred[c] - apred[c] for c in COUNTERS}
            out["share"] = {"model": pred}
            continue
        kt = comp.kernel_task()
        pre = rtl_prefix(kt)
        cand = sorted((n for n in rows if n.startswith(pre) and SUBBLOCK_MARKER not in n), key=len)
        if not cand and kt.task_fn in rows:       # one instantiation: csynth keeps the bare name
            cand = [kt.task_fn]
        meas = {c: int(rows[cand[0]].get(c, 0)) for c in COUNTERS}
        used = {c: used[c] + meas[c] for c in COUNTERS}
        out[kt.task_fn] = {"csynth": meas, "model": pred}
    out["share"]["csynth"] = {c: int(top.get(c, 0)) - used[c] for c in COUNTERS}
    return out


def csynth(name: str, root: Path) -> dict:
    r = root / name
    r.mkdir(parents=True, exist_ok=True)
    res = EH.build_dag(POINTS[name], workload="fed").run(EH.build_config(r), through="csynth")
    bad = {k: v.message[-600:] for k, v in res.items() if not v.success}
    proj = r / f"{EH.KERNEL}_proj"
    meas = _resources(proj) if not bad else None
    pred = predict(name)
    err = ({c: round((pred[c] - meas[c]) / meas[c], 4) if meas[c] else None for c in pred}
           if meas else None)
    return {"params": _json_cfg(POINTS[name]), "ok": not bad, "failed": bad or None,
            "csynth": meas, **_csynth_log(r), "model": pred, "model_error": err,
            "tasks": tasks(name, proj) if meas else None}


def calibrate(name: str, root: Path) -> dict:
    r = root / name
    r.mkdir(parents=True, exist_ok=True)
    t = time.time()
    cfg = calib_points()[name]
    res = EH.build_dag(cfg, workload="fed", calibrate=True, n_cycles=CALIB_CYCLES.get(name, 200_000)).run(
        EH.build_config(r), through="calib_phases")
    bad = {k: v.message[-1500:] for k, v in res.items() if not v.success}
    core = EH.engine(**cfg).core
    return {"ok": not bad, "failed": bad or None, "seconds": round(time.time() - t, 1),
            "panel_288": round(core.panel.predict(steps=288)["panel"], 2) if not bad else None}


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("csynth", "calibrate"))
    ap.add_argument("--root", required=True)
    ap.add_argument("--points", nargs="*", default=None,
                    help="default: every csynth point, or every calibration point (calib_points)")
    a = ap.parse_args(argv)
    a.points = a.points or list(POINTS if a.what == "csynth" else calib_points())
    root = Path(a.root).resolve()
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    conf = EH.build_config(root)
    data.setdefault("tool", conf.vitis_version)
    data.setdefault("points", {})
    for name in a.points:
        if a.what == "csynth":
            rec = csynth(name, root)
            data["points"][name] = {**data["points"].get(name, {}), **rec, "date": date.today().isoformat()}
        else:       # the feeder's calibrations, by point (the unit engines are no csynth point)
            rec = {**calibrate(name, root), "date": date.today().isoformat()}
            data.setdefault("calibrations", {})[name] = rec
        OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print(name, json.dumps(rec)[:600], flush=True)
    if a.what == "csynth":
        data["score"] = score(data["points"])
        OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print("score", json.dumps(data["score"]))


#: The engine's resource targets (``engine_resources.py``, from ``linalg_cal.py``'s ``validate``): DSP and
#: BRAM exact on 90 % of the builds, LUT and FF within 10 % on the mean.
EXACT_SHARE, MEAN_TARGET = 0.90, 0.10


def score(points: dict) -> dict:
    """The cost model at the fed points, scored as ``engine_resources.score`` scores its held-out
    ones -- once, and not refitted on a miss (``plans/calib_2025_1.md``, rule 2)."""
    errs = [p["model_error"] for p in points.values() if p.get("model_error")]
    out = {c: {"exact_share": sum(e[c] == 0 for e in errs) / len(errs)} for c in ("dsp", "bram")}
    out.update({c: {"mean": round(sum(abs(e[c]) for e in errs) / len(errs), 4),
                    "worst": round(max(abs(e[c]) for e in errs), 4)} for c in ("lut", "ff")})
    out["met"] = {"dsp_bram": all(out[c]["exact_share"] >= EXACT_SHARE for c in ("dsp", "bram")),
                  "lut_ff": all(out[c]["mean"] <= MEAN_TARGET for c in ("lut", "ff"))}
    return {**out, "builds": len(errs), "date": date.today().isoformat()}


if __name__ == "__main__":     # pragma: no cover
    main()
