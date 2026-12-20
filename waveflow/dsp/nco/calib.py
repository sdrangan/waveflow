"""calib.py -- the NCO blocks' resource model (``plans/nco_cordic.md``, Stage 6c): csynth over a
pre-registered set of configurations, DSP and BRAM counted, LUT and FF fitted, judged once on
configurations held out.

    python -m waveflow.dsp.nco.calib list                      # the sets, and each point's label
    python -m waveflow.dsp.nco.calib sweep <dir> [fit|holdout] # csynth each point not yet measured
    python -m waveflow.dsp.nco.calib fit <dir>                 # fit on the fit set, file the model
    python -m waveflow.dsp.nco.calib score <dir>               # the held-out score, once

**Pre-registered.**  :data:`RESOURCE_FIT` and :data:`RESOURCE_HOLDOUT` were written down on
2026-12-20, before any of their builds; the held-out set is scored once (``score`` refuses a second
time), so it is never fitted to.

**The measurement** is csynth's estimate of the block's top (Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e
at 4 ns: :data:`waveflow.dsp.nco.rtl.NCO_PART`), each point built alone in ``<dir>/<label>/`` through
the block's own build DAG (:func:`waveflow.dsp.nco.rtl.build_dag` ``--through csynth``).  A row
(``<dir>/<set>_<i>.json``) holds the configuration, csynth's LUT, FF, DSP and BRAM_18K, its estimated
clock, and its sample loop's II.  A run is a measurement: it is recorded, not repeated by the tests.

**The model** (:func:`predict`):

* **DSP and BRAM are counted** (:func:`counted`), no fitted parameter: DSPs from the multipliers the
  bodies hold (the table's correction, the complex multiply, the gain compensation), a lane each;
  BRAM from the table, a copy a lane (both ports: sin at ``k``, cos at the mirrored ``~k``),
  ``bram_estimate`` on the part.  The per-structure DSP counts were the plan's hypothesis; the fit
  set's csynth corrected them (the table's ``d * 2 pi``), never the held-out set, before ``score``.
* **LUT and FF are fitted**, each on its own subset of :data:`CANDIDATES` (terms the bodies are built
  from: lanes, the CORDIC's adder bits, the output and input widths, the table's correction width,
  the command logic, and three registers HLS adds: SinCos's quarter-turn select carried through the
  CORDIC's stages, the gain multipliers it registers, a lane's phase register and offset), the subset
  of at most :data:`MAX_TERMS` with the lowest leave-one-out error on the fit set
  (:func:`select_basis`), least squares on the relative error.

The bar (the plan's): DSP and BRAM exact on every held-out point; LUT and FF within 5 % mean and
10 % worst.
"""
from __future__ import annotations

import itertools
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from . import model as m

# -- the pre-registered sets (2026-12-20, before any build) ----------------------------------------
# Each point is ``(kind, params)``: a kind of :func:`waveflow.dsp.nco.rtl.make` and its block's
# HwParams.  Ranges: s in {1, 4}; n_iter in {10, 14, 18}; out_w and data_w in {12, 16, 18}; wa in
# {14, 18}; lut_addr in {8, 10, 12}.  The mixer's CORDIC datapath has no sincos, so neither impl nor
# lut_addr reaches it: its points leave them at their defaults.


def _sc(s, impl, out_w, wa, n_iter=16, lut_addr=10):
    return ("sincos", {"s": s, "impl": impl, "out_w": out_w, "wa": wa, "n_iter": n_iter,
                       "lut_addr": lut_addr})


def _mix(s, datapath, data_w, out_w, impl="cordic", n_iter=16, lut_addr=10, gain_comp=1, wa=18):
    return ("nco", {"s": s, "datapath": datapath, "impl": impl, "data_w": data_w, "out_w": out_w,
                    "n_iter": n_iter, "lut_addr": lut_addr, "gain_comp": gain_comp, "wa": wa})


def _src(s, impl, out_w, n_iter=16, lut_addr=10, wa=18):
    return ("nco_src", {"s": s, "impl": impl, "out_w": out_w, "n_iter": n_iter,
                        "lut_addr": lut_addr, "wa": wa})


#: The fit set: each kernel and option, both lane counts, every value of each width axis.
RESOURCE_FIT: tuple = (
    # SinCos, CORDIC
    _sc(1, "cordic", 12, 14, n_iter=10),
    _sc(1, "cordic", 16, 18, n_iter=14),
    _sc(1, "cordic", 18, 18, n_iter=18),
    _sc(4, "cordic", 16, 18, n_iter=10),
    _sc(4, "cordic", 12, 14, n_iter=18),
    _sc(4, "cordic", 18, 18, n_iter=14),
    # SinCos, table
    _sc(1, "lut", 12, 14, lut_addr=8),
    _sc(1, "lut", 16, 18, lut_addr=10),
    _sc(1, "lut", 18, 18, lut_addr=12),
    _sc(4, "lut", 12, 18, lut_addr=10),
    _sc(4, "lut", 16, 18, lut_addr=12),
    _sc(4, "lut", 18, 18, lut_addr=8),
    # the mixer, CORDIC datapath (gain compensation on and off)
    _mix(1, "cordic", 12, 12, n_iter=10),
    _mix(1, "cordic", 16, 16, n_iter=18),
    _mix(1, "cordic", 18, 16, n_iter=14, gain_comp=0),
    _mix(4, "cordic", 16, 16, n_iter=14),
    _mix(4, "cordic", 18, 18, n_iter=10, gain_comp=0),
    _mix(4, "cordic", 12, 16, n_iter=18),
    # the mixer, multiply datapath (its sincos by table or CORDIC)
    _mix(1, "multiply", 16, 16, impl="lut", lut_addr=10),
    _mix(1, "multiply", 12, 12, impl="cordic", n_iter=14),
    _mix(4, "multiply", 18, 18, impl="lut", lut_addr=8),
    _mix(4, "multiply", 16, 16, impl="cordic", n_iter=10),
    _mix(1, "multiply", 18, 16, impl="cordic", n_iter=18),
    _mix(4, "multiply", 12, 16, impl="lut", lut_addr=12),
    # the source
    _src(1, "cordic", 16, n_iter=10),
    _src(4, "cordic", 12, n_iter=18),
    _src(1, "lut", 18, lut_addr=12),
    _src(4, "lut", 16, lut_addr=10),
)

#: Held out, scored once: interior points and combinations the fit set does not hold (wa 16 is
#: between the fit's 14 and 18; n_iter 14 at S = 4 on the multiply datapath; and so on).
RESOURCE_HOLDOUT: tuple = (
    _sc(4, "cordic", 16, 16, n_iter=14),
    _sc(1, "lut", 18, 16, lut_addr=10),
    _mix(1, "cordic", 16, 18, n_iter=14),
    _mix(4, "cordic", 12, 12, n_iter=14, gain_comp=0),
    _mix(4, "multiply", 16, 16, impl="cordic", n_iter=14),
    _src(1, "cordic", 18, n_iter=14),
)

RESOURCE_SETS = {"fit": RESOURCE_FIT, "holdout": RESOURCE_HOLDOUT}

#: The plan's bar on the held-out set (LUT and FF; DSP and BRAM exact).
TARGET_MEAN, TARGET_WORST = 0.05, 0.10

#: The model's name on the packaged platform (``models/<name>/params.json``).
RESOURCE_MODEL = "nco_resources"


# -- a point: its block, its label, its features --------------------------------------------------
def block(point):
    """The block a point names (:func:`waveflow.dsp.nco.rtl.make`) and its top's name."""
    from .rtl import make

    kind, params = point
    kw = dict(params)
    if kind != "nco":
        kw.pop("datapath", None)
    return make(kind, **kw)


def label(point) -> str:
    """A point's folder name: its kind and every parameter."""
    kind, params = point
    return kind + "_" + "_".join(f"{k}{v}" for k, v in sorted(params.items()))


#: Vitis HLS 2025.1 at 4 ns on the xczu48dr (2.92 ns once the 1.08 ns uncertainty is taken) cuts the
#: CORDIC's x/y chain two iterations a stage: an iteration is an adder (0.81-0.96 ns at 12 to 26 bits)
#: and the select on its direction (0.32-0.38 ns), so two fit and three do not, at every width the
#: blocks take (one a stage would need an x/y near 40 bits).  z, an add of a constant, runs three a
#: stage.  Every CORDIC row of the fit set is cut so (its depth: n_iter / 2 and a few).
CORDIC_ITERS_A_STAGE = 2
#: The gain compensation's ``x / K``, ``y / K`` (``rx * kinv()``, ``wf_nco.h``): HLS keeps the product
#: combinational for an x/y operand of :data:`GAIN_MUL_REG_W` bits or fewer and registers it in its DSP
#: for a wider one (latency 1: 120-125 FF a multiplier, and a stage more).  The fit set holds 20 and 21
#: bits (combinational) and 24 and 25 (registered); 22 and 23 are not measured.
GAIN_MUL_REG_W = 21


def features(point) -> dict:
    """What a configuration's resources can depend on, from the block's own configuration
    (:mod:`waveflow.dsp.nco.model`): the structures its body holds, per lane, and the lane count."""
    blk, _top = block(point)
    kind = point[0]
    if kind == "sincos":
        sc, source, datapath, gain_comp, data_w = blk.cfg, True, None, False, 0
    else:
        cfg = blk.cfg
        sc, source = cfg.sincos, blk.is_source
        datapath = None if source else cfg.datapath
        gain_comp = bool(cfg.gain_comp) and datapath == "cordic"
        data_w = 0 if source else cfg.data_fmt.W
    uses_sincos = datapath != "cordic"                       # the CORDIC datapath rotates directly
    zw = m.z_format(sc.wa, sc.n_iter).W
    xy_w = 0                                                 # the CORDIC's x and y
    if uses_sincos and sc.impl == "cordic":
        xy_w = sc.out_fmt.frac_bits + sc.xy_guard + 2
    if datapath == "cordic":
        xy_w = data_w + 2 + math.ceil(math.log2(max(2, sc.n_iter))) + 2
    cordic_bits = sc.n_iter * (2 * xy_w + zw) if xy_w else 0  # x, y and z adders, every stage
    stages = math.ceil(sc.n_iter / CORDIC_ITERS_A_STAGE) if xy_w else 0
    lut = uses_sincos and sc.impl == "lut"
    tab_w = rad_w = d_w = 0
    if lut:
        tab, d, rad = m.lut_formats(sc)
        tab_w, rad_w, d_w = tab.W, rad.W, d.W
    out_w = (sc.out_fmt if kind == "sincos" else blk.cfg.out_fmt).W
    return {
        "s": int(blk.s), "command": int(kind != "sincos"), "cordic_bits": cordic_bits,
        "lut": int(lut), "tab_w": tab_w, "rad_w": rad_w, "d_w": d_w, "source": int(kind == "nco_src"),
        "lut_depth": (1 << sc.lut_addr) if lut else 0,
        "multiply": int(datapath == "multiply"), "gain_comp": int(gain_comp),
        "out_w": out_w, "data_w": data_w, "tone_w": sc.out_fmt.W if datapath == "multiply" else 0,
        "quarter_carry": 2 * xy_w * stages if kind == "sincos" else 0,
        "gain_reg": 2 * int(gain_comp and xy_w > GAIN_MUL_REG_W),
    }


# -- DSP and BRAM: counted --------------------------------------------------------------------------
#: DSPs a lane, by structure: the table's correction ``s0 + 2 pi d c0``, ``c0 - 2 pi d s0`` (two
#: products); the complex multiply (``cmult3``: three); the gain compensation's ``x / K``, ``y / K``
#: (two).  The plan's hypothesis, corrected from the fit set's csynth (Vitis HLS 2025.1, xczu48dr at
#: 4 ns; plans/nco_cordic.md, 6c) by the term below.  (The tone source's 3 DSPs a block, HLS's closed
#: form of its end phase, ``phi0 + n * dphase``, went with the body's fix: ``nco_src_task`` keeps the end
#: phase in a register.)
DSP_LUT, DSP_CMULT, DSP_GAIN = 2, 3, 2
#: The table's third product, the residual times the constant 2 pi (``d * two_pi()``, ``wf_nco.h``):
#: in LUTs for a ``d`` of :data:`DSP_LUT_D_W` bits or fewer, on a DSP for a wider one.  The fit set
#: holds ``d`` of 4 bits (LUTs: five rows) and of 6 and 8 (a DSP: six rows); 5 bits is not measured.
DSP_LUT_TWO_PI, DSP_LUT_D_W = 1, 4


def counted(f: dict, part: str | None = None) -> dict:
    """DSP and BRAM_18K for a configuration's :func:`features`: no fitted parameter."""
    from waveflow.calib.device_rules import bram_estimate

    from .rtl import NCO_PART

    table = DSP_LUT + (DSP_LUT_TWO_PI if f["d_w"] > DSP_LUT_D_W else 0)
    dsp = f["s"] * (table * f["lut"] + DSP_CMULT * f["multiply"] + DSP_GAIN * f["gain_comp"])
    bram = 0
    if f["lut"]:
        bram = bram_estimate(f["s"], f["lut_depth"], f["tab_w"], part or NCO_PART).blocks
    return {"dsp": dsp, "bram": bram}


# -- LUT and FF: fitted ----------------------------------------------------------------------------
#: Candidate terms, each a product of :func:`features`: per lane, the logic a body replicates.
CANDIDATES: tuple[str, ...] = (
    "s", "s*cordic_bits", "s*out_w", "s*data_w", "s*lut*tab_w", "s*multiply*tone_w", "command",
    # Registers HLS adds (Vitis HLS 2025.1, xczu48dr at 4 ns; plans/nco_cordic.md, 6c), each kept
    # because it lowered the fit set's leave-one-out error:
    "quarter_carry",    # SinCos's quarter-turn select (quarter_turns' x/y), a phi HLS carries through
                        # every CORDIC stage, once a block: its ``if (!s_in.empty())`` body
    "s*gain_reg",       # the gain multipliers HLS registers in their DSP (GAIN_MUL_REG_W), two a lane
    "s*command",        # a lane's phase register and its offset k * dphase (32 bits each)
)
#: The most terms a basis takes: 7 for FF (each of the three registers above lowered its error).
MAX_TERMS = 7


def term(f: dict, t: str) -> float:
    v = 1.0
    for name in t.split("*"):
        v *= float(f[name])
    return v


def _lstsq(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Least squares with an intercept on the relative error (rows weighted by ``1 / y``)."""
    A = np.hstack([np.ones((len(y), 1)), X]) / y[:, None]
    coef, *_ = np.linalg.lstsq(A, np.ones(len(y)), rcond=None)
    return coef


def _loo(X: np.ndarray, y: np.ndarray) -> float:
    """Mean relative leave-one-out error of :func:`_lstsq`."""
    errs = []
    for i in range(len(y)):
        keep = np.arange(len(y)) != i
        c = _lstsq(X[keep], y[keep])
        errs.append(abs(c[0] + X[i] @ c[1:] - y[i]) / y[i])
    return float(np.mean(errs))


def select_basis(feats: list[dict], y, max_terms: int = MAX_TERMS) -> tuple[tuple[str, ...], float]:
    """The subset of :data:`CANDIDATES` (at most *max_terms*) with the lowest leave-one-out error."""
    y = np.asarray(y, dtype=float)
    best: tuple[tuple[str, ...], float] = ((), math.inf)
    for k in range(1, max_terms + 1):
        for sub in itertools.combinations(CANDIDATES, k):
            X = np.array([[term(f, t) for t in sub] for f in feats])
            if np.linalg.matrix_rank(np.hstack([np.ones((len(y), 1)), X])) < k + 1:
                continue                                   # collinear on this set
            e = _loo(X, y)
            if e < best[1]:
                best = (sub, e)
    return best


def fit(rows: list[dict]) -> dict:
    """LUT and FF, each on its own basis (:func:`select_basis`); the model's counters."""
    feats = [r["features"] for r in rows]
    out = {}
    for counter in ("lut", "ff"):
        y = np.array([float(r["csynth"][counter]) for r in rows])
        basis, loo = select_basis(feats, y)
        X = np.array([[term(f, t) for t in basis] for f in feats])
        c = _lstsq(X, y)
        out[counter] = {"basis": list(basis), "intercept": float(c[0]),
                        "coefs": [float(x) for x in c[1:]], "loo_mean": loo}
    return out


def predict(model: dict, f: dict) -> dict:
    """LUT, FF (the fit), DSP and BRAM (counted) for a configuration's :func:`features`."""
    out = {k: v["intercept"] + sum(c * term(f, t) for t, c in zip(v["basis"], v["coefs"]))
           for k, v in model.items()}
    return {**out, **counted(f)}


def errors(pred, meas) -> dict:
    p, q = np.asarray(pred, dtype=float), np.asarray(meas, dtype=float)
    rel = np.abs(p - q) / np.maximum(q, 1)
    return {"rel": [round(float(r), 4) for r in rel], "mean": float(rel.mean()),
            "worst": float(rel.max())}


# -- the measurement -------------------------------------------------------------------------------
def _csynth_xml(root: Path) -> Path:
    hits = sorted(Path(root).glob("*_proj/solution1/syn/report/csynth.xml"))
    if len(hits) != 1:
        raise FileNotFoundError(f"{root}: {len(hits)} csynth reports")
    return hits[0]


def read_csynth(root: Path) -> dict:
    """csynth's estimate of the top at *root*: LUT, FF, DSP, BRAM_18K, the estimated clock, and the
    sample loop's II (``SAMPLES``, or the free-running loop of ``SinCos``)."""
    from waveflow.utils.csynthparse import synth_target

    xml = _csynth_xml(root)
    r = ET.parse(xml).getroot()
    res = r.find("AreaEstimates/Resources")
    if res is None:
        raise ValueError(f"{xml}: no AreaEstimates/Resources")
    out: dict = {k: int(res.findtext(t) or 0)
                 for k, t in (("lut", "LUT"), ("ff", "FF"), ("dsp", "DSP"), ("bram", "BRAM_18K"))}
    tgt = synth_target(xml.parent) or {}
    out["part"] = tgt.get("part")
    out["target_ns"] = tgt.get("target_period_ns")
    out["clock_ns"] = tgt.get("estimated_period_ns")
    out["ii"] = _sample_ii(xml.parent)
    return out


def _sample_ii(report_dir: Path) -> int | None:
    """The achieved II of the pipelined sample loop, from the module reports (the largest, if a body
    has several pipelined loops: the one that paces the samples)."""
    iis = []
    for p in report_dir.glob("*_csynth.xml"):
        for node in ET.parse(p).getroot().iter():
            text = (node.text or "").strip()
            if node.tag.startswith("PipelineII") and text.isdigit():
                iis.append(int(text))
    return max(iis) if iis else None


def measure(point, root) -> dict:
    """csynth of *point* alone at *root* through its block's build DAG; its row."""
    from waveflow.build.build import BuildConfig

    from .rtl import build_dag

    kind, params = point
    kw = {k: v for k, v in params.items() if not (kind != "nco" and k == "datapath")}
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    dag, _top = build_dag(root / "xw", kind, **kw)
    res = dag.run(BuildConfig(root_dir=root, params={"synth": "build"}), through="csynth")
    bad = [f"{n}: {(r.message or '')[:400]}" for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"{label(point)}: " + "; ".join(bad))
    return {"point": [kind, params], "label": label(point), "features": features(point),
            "csynth": read_csynth(root)}


def row_path(directory, which: str, i: int) -> Path:
    return Path(directory) / f"{which}_{i}.json"


def sweep(directory, which: str = "fit") -> dict:
    """Measure every point of set *which* not yet measured in *directory*; resumable (a row on disk
    is kept), a failed point recorded and the rest carried on.  Returns ``{label: "ok" | error}``."""
    out = {}
    for i, point in enumerate(RESOURCE_SETS[which]):
        path = row_path(directory, which, i)
        if path.is_file():
            out[label(point)] = "ok (kept)"
            continue
        print(f"[{which} {i + 1}/{len(RESOURCE_SETS[which])}] {label(point)}", flush=True)
        try:
            row = measure(point, Path(directory) / label(point))
        except Exception as exc:                          # noqa: BLE001 -- record and carry on
            out[label(point)] = f"FAILED: {exc}"
            print(f"    FAILED: {exc}", flush=True)
            continue
        path.write_text(json.dumps(row, indent=1) + "\n", encoding="utf-8")
        c = row["csynth"]
        print(f"    LUT {c['lut']} FF {c['ff']} DSP {c['dsp']} BRAM {c['bram']} "
              f"clock {c['clock_ns']} ns II {c['ii']}", flush=True)
        out[label(point)] = "ok"
    return out


def rows(directory, which: str) -> list[dict]:
    """The set's rows, in its order; a missing or mismatched row is an error."""
    out = []
    for i, point in enumerate(RESOURCE_SETS[which]):
        r = json.loads(row_path(directory, which, i).read_text(encoding="utf-8"))
        if r["label"] != label(point):
            raise ValueError(f"{which}_{i}: measured {r['label']}, pre-registered {label(point)}")
        r["features"] = features(point)                  # a function of the configuration
        out.append(r)
    return out


# -- the record ------------------------------------------------------------------------------------
def model_path() -> Path:
    """Where the model is filed: the packaged platform (:func:`waveflow.linalg.cost.platform_dir`)."""
    from waveflow.linalg.cost import platform_dir

    return platform_dir() / "models" / RESOURCE_MODEL / "params.json"


def _report(model: dict, rs: list[dict]) -> dict:
    out: dict = {"points": [r["label"] for r in rs]}
    for counter in ("lut", "ff", "dsp", "bram"):
        pred = [predict(model, r["features"])[counter] for r in rs]
        meas = [r["csynth"][counter] for r in rs]
        out[counter] = {"measured": meas, "predicted": [round(p, 1) for p in pred],
                        **errors(pred, meas)}
    out["clock_ns"] = [r["csynth"]["clock_ns"] for r in rs]
    out["ii"] = [r["csynth"]["ii"] for r in rs]
    return out


def _file(record: dict) -> Path:
    from waveflow.linalg.cost import PART, TOOL

    from .rtl import NCO_PERIOD_NS

    path = model_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": RESOURCE_MODEL, "part": PART, "period_ns": NCO_PERIOD_NS,
                                "tool": TOOL, **record}, indent=1) + "\n", encoding="utf-8")
    return path


def calibrate(directory) -> dict:
    """Fit LUT and FF on the fit set's rows in *directory*, and file the model with the fit set's
    errors (DSP and BRAM counted: a mismatch there is the rule's, to be corrected before scoring)."""
    rs = rows(directory, "fit")
    for r in rs:
        part = r["csynth"].get("part")
        if part and not str(part).startswith("xczu48dr"):
            raise ValueError(f"{r['label']}: built for {part}, not the xczu48dr")
    model = fit(rs)
    record = {"counters": model, "counted": {"dsp_lut": DSP_LUT, "dsp_lut_two_pi": DSP_LUT_TWO_PI,
                                             "dsp_lut_d_w": DSP_LUT_D_W, "dsp_cmult": DSP_CMULT,
                                             "dsp_gain": DSP_GAIN},
              "features": {"cordic_iters_a_stage": CORDIC_ITERS_A_STAGE, "gain_mul_reg_w": GAIN_MUL_REG_W,
                           "max_terms": MAX_TERMS},
              "fit": _report(model, rs), "plan": "plans/nco_cordic.md Stage 6c"}
    _file(record)
    return record


def score(directory) -> dict:
    """The held-out score, once: the filed model against the held-out rows in *directory*."""
    path = model_path()
    record = json.loads(path.read_text(encoding="utf-8"))
    if "holdout" in record:
        raise RuntimeError(f"{path}: the held-out set is scored once, and it has been")
    out = _report(record["counters"], rows(directory, "holdout"))
    out["targets"] = {"mean": TARGET_MEAN, "worst": TARGET_WORST, "dsp_bram": "exact"}
    record["holdout"] = out
    _file({k: v for k, v in record.items() if k not in ("model", "part", "period_ns", "tool")})
    return out


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    if a[:1] == ["list"]:
        for which, pts in RESOURCE_SETS.items():
            for i, p in enumerate(pts):
                print(f"{which}_{i}: {label(p)}")
        return 0
    if a[:1] == ["sweep"] and len(a) in (2, 3):
        res = sweep(a[1], a[2] if len(a) == 3 else "fit")
        bad = {k: v for k, v in res.items() if v.startswith("FAILED")}
        print(f"{len(res) - len(bad)} of {len(res)} measured" + (f"; failed: {list(bad)}" if bad else ""))
        return 1 if bad else 0
    if a[:1] == ["fit"] and len(a) == 2:
        r = calibrate(a[1])
        print(json.dumps({"counters": r["counters"],
                          **{k: {x: r["fit"][k][x] for x in ("mean", "worst")}
                             for k in ("lut", "ff", "dsp", "bram")}}, indent=1))
        return 0
    if a[:1] == ["score"] and len(a) == 2:
        out = score(a[1])
        print(json.dumps({k: {x: out[k][x] for x in ("mean", "worst")}
                          for k in ("lut", "ff", "dsp", "bram")}, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
