"""timing.py -- the NCO blocks' timing calibration (``plans/nco_cordic.md``, Stage 6b): each measured
configuration's timed phases fitted at RTL, its record filed on the packaged platform.

    python -m waveflow.dsp.nco.timing list                        # the points and where each builds
    python -m waveflow.dsp.nco.timing run <sweep dir> [label ...] # calibrate each point not yet filed

**The points**: the five RTL gates (``tests/gates/nco/``, built in their own folders) and the 34
configurations of the resource ledger (:mod:`waveflow.dsp.nco.calib`, built in ``<sweep dir>/<label>/``
by its sweep).  Each runs its block's build DAG (:func:`waveflow.dsp.nco.rtl.build_dag`,
``calibrate=True``) ``--through calib_phases``: the block's ``workload("calib")`` (``SinCos``: angle
bursts of 8 to 128 words; ``Nco``: nine commands of 8 to 200 words, 48 and 200 held out) traced at RTL
under XSI, paired with pysim, and each span fitted.  csynth is shared with the point's existing build;
a top whose sources changed since is rebuilt (``synth="build"``) and the run says so.

**What is filed**:

* the fit, a record per configuration in the platform's
  :class:`~waveflow.calib.record_store.ModuleStore` (``modules/<module>-<key>/``), which the blocks'
  phases load (``hw._calib_dir``): pysim then runs at the measured timing of a measured configuration;
* the report (``phase_calib.json``: every span's rows, measured against fitted, the held-out ones
  marked) with the point, the top's csynth summary and whether csynth was rebuilt, as
  ``models/nco_timing/ledger/<label>.json`` -- the timing ledger, to model across configurations
  off the lab machine as the resource model is.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import calib as c

#: The model's name on the packaged platform (``models/<name>/ledger/``).
TIMING_MODEL = "nco_timing"


def _gates():
    """``tests/gates/nco/gates.py`` of this checkout, loaded by its path."""
    import importlib.util

    path = Path(__file__).resolve().parents[3] / "tests" / "gates" / "nco" / "gates.py"
    spec = importlib.util.spec_from_file_location("_nco_gates", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def points() -> dict[str, tuple[tuple, str]]:
    """``{label: (point, where)}``: every point, *where* ``"gate:<name>"`` or ``"sweep"``."""
    out: dict[str, tuple[tuple, str]] = {}
    for name, (kind, kw) in _gates().GATES.items():
        p = c.point(kind, **kw)
        out[c.label(p)] = (p, f"gate:{name}")
    for p in c.RESOURCE_FIT + c.RESOURCE_HOLDOUT:
        q = c.point(p[0], **p[1])
        out.setdefault(c.label(q), (q, "sweep"))
    return out


def root_of(where: str, label: str, sweep_dir) -> Path:
    if where.startswith("gate:"):
        return _gates().root_of(where.split(":", 1)[1])
    return Path(sweep_dir) / label


def ledger_dir() -> Path:
    from waveflow.linalg.cost import platform_dir

    return platform_dir() / "models" / TIMING_MODEL / "ledger"


def _csynth_stamp(root: Path) -> float | None:
    hits = sorted(root.glob("*_proj/solution1/syn/report/csynth.xml"))
    return hits[0].stat().st_mtime if len(hits) == 1 else None


def calibrate_point(label: str, p, where: str, sweep_dir, synth: str = "build") -> dict:
    """One point through ``calib_phases``; its ledger entry (also written to :func:`ledger_dir`)."""
    from waveflow.build.build import BuildConfig

    from .rtl import build_dag

    kind, params = p
    kw = {k: v for k, v in params.items() if not (kind != "nco" and k == "datapath")}
    root = root_of(where, label, sweep_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"{root}: no build for {label} (the sweep's or the gate's)")
    before = _csynth_stamp(root)
    dag, top = build_dag(root / "xw", kind, calibrate=True, **kw)
    t0 = time.time()
    res = dag.run(BuildConfig(root_dir=root, params={"synth": synth}), through="calib_phases")
    bad = [f"{n}: {(r.message or '')[:400]}" for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"{label}: " + "; ".join(bad))
    reports = sorted((root / "xw").glob(f"calib_{top}/phase_calib.json"))
    if len(reports) != 1:
        raise FileNotFoundError(f"{root / 'xw'}: {len(reports)} phase_calib.json for calib_{top}")
    entry = {"label": label, "point": [kind, params], "where": where, "top": top,
             "csynth": c.read_csynth(root), "csynth_rebuilt": _csynth_stamp(root) != before,
             "seconds": round(time.time() - t0, 1),
             "phase_calib": json.loads(reports[0].read_text(encoding="utf-8"))}
    out = ledger_dir() / f"{label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(entry, indent=1) + "\n", encoding="utf-8")
    return entry


def run(sweep_dir, labels=None, synth: str = "build") -> dict:
    """Calibrate every point (or *labels*) not yet in the ledger; a failure recorded and the rest
    carried on.  ``{label: "ok" | "ok (kept)" | "FAILED: ..."}``."""
    pts = points()
    todo = list(labels) if labels else list(pts)
    out = {}
    for i, label in enumerate(todo):
        if label not in pts:
            out[label] = "FAILED: not a point (see `list`)"
            continue
        if not labels and (ledger_dir() / f"{label}.json").is_file():
            out[label] = "ok (kept)"
            continue
        p, where = pts[label]
        print(f"[{i + 1}/{len(todo)}] {label} ({where})", flush=True)
        try:
            e = calibrate_point(label, p, where, sweep_dir, synth)
        except Exception as exc:                                 # noqa: BLE001 -- record, carry on
            out[label] = f"FAILED: {exc}"
            print(f"    FAILED: {exc}", flush=True)
            continue
        print(f"    {e['seconds']} s" + (", csynth rebuilt" if e["csynth_rebuilt"] else ""), flush=True)
        out[label] = "ok"
    return out


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    if a[:1] == ["list"]:
        for label, (_p, where) in points().items():
            print(f"{where:28s} {label}")
        return 0
    if a[:1] == ["run"] and len(a) >= 2:
        res = run(a[1], a[2:] or None)
        bad = {k: v for k, v in res.items() if v.startswith("FAILED")}
        print(f"{len(res) - len(bad)} of {len(res)} calibrated" + (f"; failed: {list(bad)}" if bad else ""))
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
