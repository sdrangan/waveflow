"""calib.py -- the NCO blocks' resource model (``plans/nco_cordic.md``, Stage 6c): a ledger of csynth
measurements, DSP and BRAM counted, LUT and FF looked up where measured and fitted where not.

    python -m waveflow.dsp.nco.calib list                      # the measured points and their labels
    python -m waveflow.dsp.nco.calib sweep <dir> [fit|holdout] # csynth each point not yet measured
    python -m waveflow.dsp.nco.calib file-gates                # file the RTL gates' csynth (built)
    python -m waveflow.dsp.nco.calib fit [<rows dir>]          # fit on the ledger, evaluate, file it
    python -m waveflow.dsp.nco.calib estimate <kind> k=v ...   # one configuration, with its confidence

**The measurement** is csynth's estimate of the block's top (Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e
at 4 ns: :data:`waveflow.dsp.nco.rtl.NCO_PART`), each point built alone in ``<dir>/<label>/`` through
the block's own build DAG (:func:`waveflow.dsp.nco.rtl.build_dag` ``--through csynth``).  A row
(``<set>_<i>.json``) holds the configuration, csynth's LUT, FF, DSP and BRAM_18K, its estimated clock
and its sample loop's II.  The rows and their csynth XML reports are filed as the **ledger**, beside the
model (``models/nco_resources/ledger/``, its ``README.md`` says when and from what each was built): 39
points, :data:`RESOURCE_FIT` and :data:`RESOURCE_HOLDOUT` (the second set was held out at first; it has
since been seen, so it is a ledger set like the first, and the evaluation holds out by cross-validation
instead), and the five RTL gates' own csynth (``added_*``, :func:`file_gates`).  A run is a measurement: it is recorded, not repeated by the tests.

**The model** (:func:`estimate`) answers at one of three levels
(:class:`~waveflow.calib.confidence.ConfidenceLevel`):

* ``EXACT`` -- the configuration is in the ledger: its measured counters.
* ``INTERPOLATED`` -- it is not, but every parameter that reaches its hardware lies inside the range
  measured for its structure (``s`` at a measured value: no fold tests a lane count in between) (the kind, the mixer's datapath, the sine's implementation and the gain
  compensation: :func:`structure`), and its regime (:func:`regime`: whether HLS registers the gain
  multipliers, whether the table's ``d * 2 pi`` is on a DSP) is one measured there.  The linear fit,
  scaled by the ratio of measured to fitted at the nearest measured point of the same structure and
  regime (:data:`NEIGHBOURS`).
* ``EXTRAPOLATED`` -- outside that: the linear fit alone, the parameters or regime that crossed the
  edge, and the command that measures the point.

**DSP and BRAM are counted** (:func:`counted`), no fitted parameter: DSPs from the multipliers the
bodies hold (the table's correction, the complex multiply, the gain compensation), a lane each; BRAM
from the table, a copy a lane, ``bram_estimate`` on the part.  The count matches all 39 ledger points.

**LUT and FF are fitted** on the whole ledger, each on its own subset of :data:`CANDIDATES` (at most
:data:`MAX_TERMS`, the subset with the lowest leave-one-out error: :func:`select_basis`), least squares
on the relative error.  The candidate terms were written after the fit set's csynth reports had been
read (three of them name registers HLS adds), so the fit is not a test of them.

**The evaluation** (:func:`evaluate`, filed with the model) holds points out two ways, the basis chosen
afresh inside each fold: leave one point out, and leave out every point with one value of one
parameter (``n_iter`` = 14, ``out_w`` = 16, ...: "that value was never measured").  Each held-out point
is predicted at the level the model would give it, from the points left in, and the errors are kept by
level and method (the linear fit alone, and with the neighbour correction).  The correction is used
only where the evaluation shows it lowers the error: at ``INTERPOLATED``.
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

# -- the measured sets (written down 2026-12-20, before any build) ---------------------------------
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

#: The second set: interior points and combinations the first does not hold (wa 16 is between the
#: first's 14 and 18; n_iter 14 at S = 4 on the multiply datapath; and so on).  Pre-registered as a
#: held-out set; seen since, so a ledger set like the first (the module's docstring).
RESOURCE_HOLDOUT: tuple = (
    _sc(4, "cordic", 16, 16, n_iter=14),
    _sc(1, "lut", 18, 16, lut_addr=10),
    _mix(1, "cordic", 16, 18, n_iter=14),
    _mix(4, "cordic", 12, 12, n_iter=14, gain_comp=0),
    _mix(4, "multiply", 16, 16, impl="cordic", n_iter=14),
    _src(1, "cordic", 18, n_iter=14),
)

RESOURCE_SETS = {"fit": RESOURCE_FIT, "holdout": RESOURCE_HOLDOUT}

#: The plan's bar (LUT and FF; DSP and BRAM exact), here on the ``INTERPOLATED`` predictions of the
#: evaluation (:func:`evaluate`).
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
    """Mean relative leave-one-out error of :func:`_lstsq`, in closed form: on the weighted problem
    (rows divided by ``y``) a point's leave-one-out residual is its residual over ``1 - h``, ``h`` its
    leverage, and that residual is the relative error."""
    A = np.hstack([np.ones((len(y), 1)), X]) / y[:, None]
    q, _r = np.linalg.qr(A)
    h = (q * q).sum(axis=1)
    if np.any(h > 1 - 1e-9):
        return math.inf                                  # a point the others cannot predict at all
    coef, *_ = np.linalg.lstsq(A, np.ones(len(y)), rcond=None)
    return float(np.mean(np.abs((A @ coef - 1) / (1 - h))))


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


# -- the three levels: the ledger, the structure, the neighbour ------------------------------------
#: The parameters of each kind (the defaults filled from the block: :func:`point`).
PARAMS = {"sincos": ("s", "impl", "out_w", "wa", "n_iter", "lut_addr"),
          "nco": ("s", "datapath", "impl", "data_w", "out_w", "n_iter", "lut_addr", "gain_comp", "wa"),
          "nco_src": ("s", "impl", "out_w", "n_iter", "lut_addr", "wa")}
#: The scale of each numeric parameter in the distance to a neighbour (about a step of the sweep);
#: ``s`` by its log.
SCALE = {"s": 2.0, "n_iter": 8.0, "out_w": 6.0, "wa": 4.0, "data_w": 6.0, "lut_addr": 4.0}
#: How many of the nearest measured points of the same structure and regime correct an
#: ``INTERPOLATED`` prediction (by the ratio of measured to fitted, weighted by inverse distance).
#: One, from the evaluation (2026-12-20, the 34-point ledger): of 1, 2 and 3, one had the lowest FF
#: error at ``INTERPOLATED``, two the lowest LUT error, by less than a tenth of a percent.  Still so on
#: the 39-point ledger (2026-12-21): one the lowest FF, the fit alone the lowest LUT by 0.03 %.
NEIGHBOURS = 1


def point(kind: str, **params) -> tuple:
    """A configuration as the ledger keys it: *kind* and every parameter of the block, the defaults
    filled from the block itself (:func:`waveflow.dsp.nco.rtl.make`)."""
    if kind not in PARAMS:
        raise ValueError(f"unknown NCO block {kind!r}: one of {sorted(PARAMS)}")
    return point_of(block((kind, params))[0])


def structure(p) -> tuple:
    """What a configuration's hardware is built from: the kind, the mixer's datapath, the sine's
    implementation (none on the CORDIC datapath, which rotates directly) and the gain compensation
    (only the CORDIC datapath has it)."""
    kind, q = p
    datapath = q.get("datapath") if kind == "nco" else None
    impl = None if datapath == "cordic" else q["impl"]
    gain = q.get("gain_comp") if datapath == "cordic" else None
    return (kind, datapath, impl, gain)


def relevant(p) -> tuple[str, ...]:
    """The numeric parameters that reach a configuration's hardware (``n_iter`` only where there is
    a CORDIC, ``lut_addr`` only where there is a table, ``data_w`` only on the mixer)."""
    _kind, datapath, impl, _gain = structure(p)
    keys = ["s", "out_w", "wa"]
    if datapath is not None:
        keys.append("data_w")
    keys.append("lut_addr" if impl == "lut" else "n_iter")
    return tuple(keys)


def regime(f: dict) -> tuple[bool, bool]:
    """The thresholds a configuration's :func:`features` can cross, past which HLS builds another
    circuit: the gain multipliers registered in their DSP (:data:`GAIN_MUL_REG_W`), and the table's
    ``d * 2 pi`` on a DSP (:data:`DSP_LUT_D_W`)."""
    return (f["gain_reg"] > 0, f["d_w"] > DSP_LUT_D_W)


def distance(a, b) -> float:
    """Between two configurations of one structure, over the parameters that reach the hardware."""
    d = 0.0
    for k in relevant(a):
        va, vb = a[1][k], b[1][k]
        if k == "s":
            va, vb = math.log2(va), math.log2(vb)
        d += ((va - vb) / SCALE[k]) ** 2
    return math.sqrt(d)


def ledger_dir() -> Path:
    """The ledger filed beside the model: ``rows/`` and ``reports/``, and its ``README.md``."""
    return model_path().parent / "ledger"


def added_path(directory, p) -> Path:
    """Where ``calib measure`` files a point outside the two sets: ``added_<label>.json``."""
    return Path(directory) / f"added_{label(p)}.json"


def ledger(directory=None) -> list[dict]:
    """Every measured row from *directory* (the filed ledger's ``rows/`` by default): both sets, then
    any point measured since (``added_*.json``)."""
    d = Path(directory) if directory is not None else ledger_dir() / "rows"
    out = rows(d, "fit") + rows(d, "holdout")
    for path in sorted(d.glob("added_*.json")):
        r = json.loads(path.read_text(encoding="utf-8"))
        p = (r["point"][0], r["point"][1])
        if path.name != added_path(d, p).name or r["label"] != label(p):
            raise ValueError(f"{path}: its row is for {r['label']}")
        r["features"] = features(p)
        out.append(r)
    return out


def tier(p, f: dict, measured: list[dict]) -> tuple[str, list[str]]:
    """The level a prediction for configuration *p* (its :func:`features` *f*) gets against the rows
    *measured*, and what put it outside, if anything."""
    from waveflow.calib.confidence import ConfidenceLevel as L

    key = label(p)
    if any(r["label"] == key for r in measured):
        return L.EXACT.value, []
    same = [r for r in measured if structure(r["point"]) == structure(p)]
    if not same:
        return L.EXTRAPOLATED.value, ["structure"]
    outside = []
    for k in relevant(p):
        vals = [r["point"][1][k] for r in same]
        untested = k == "s" and p[1][k] not in vals      # no fold held a lane count out
        if untested or not min(vals) <= p[1][k] <= max(vals):
            outside.append(k)
    if regime(f) not in {regime(r["features"]) for r in same}:
        outside.append("regime")
    return (L.EXTRAPOLATED if outside else L.INTERPOLATED).value, outside


def neighbours(p, f: dict, measured: list[dict], k: int = NEIGHBOURS) -> list[dict]:
    """The *k* nearest measured rows of *p*'s structure and regime."""
    same = [r for r in measured
            if structure(r["point"]) == structure(p) and regime(r["features"]) == regime(f)]
    return sorted(same, key=lambda r: distance(r["point"], p))[:k]


def _corrected(model: dict, p, f: dict, measured: list[dict], counter: str,
               k: int = NEIGHBOURS) -> tuple[float, list[str]]:
    """The fit of *counter*, scaled by the measured-to-fitted ratio of *p*'s nearest neighbours."""
    base = predict(model, f)[counter]
    nb = neighbours(p, f, measured, k)
    if not nb:
        return base, []
    w = np.array([1.0 / max(distance(r["point"], p), 1e-6) for r in nb])
    ratio = np.array([r["csynth"][counter] / predict(model, r["features"])[counter] for r in nb])
    return base * float((w * ratio).sum() / w.sum()), [r["label"] for r in nb]


# -- the evaluation --------------------------------------------------------------------------------
#: The parameters held out a value at a time (:func:`evaluate`).
HELD_PARAMS = ("n_iter", "out_w", "data_w", "wa", "lut_addr")


def splits(rs: list[dict]) -> list[tuple[str, list[dict], list[dict]]]:
    """The evaluation's folds, ``(name, train, test)``: each point alone, then each value of each of
    :data:`HELD_PARAMS` (the points it reaches; a value held by half the ledger or more is skipped,
    as too little would be left to fit)."""
    out = [(f"point {r['label']}", [x for x in rs if x is not r], [r]) for r in rs]
    for par in HELD_PARAMS:
        for v in sorted({r["point"][1][par] for r in rs if par in relevant(r["point"])}):
            test = [r for r in rs if par in relevant(r["point"]) and r["point"][1][par] == v]
            if 2 * len(test) < len(rs):
                out.append((f"{par}={v}", [x for x in rs if x not in test], test))
    return out


def evaluate(rs: list[dict]) -> dict:
    """Hold points out (:func:`splits`), fit on the rest (the basis chosen afresh), and predict each
    held-out point at the level :func:`tier` gives it from the rest: by the fit alone and corrected by
    1, 2 and 3 neighbours.  The relative errors, by kind of fold, level, counter and method."""
    acc: dict = {}
    for name, train, test in splits(rs):
        fold = "point" if name.startswith("point") else "value"
        model = fit(train)
        for r in test:
            lvl, _out = tier(r["point"], r["features"], train)
            for counter in ("lut", "ff"):
                meas = r["csynth"][counter]
                preds = {"linear": predict(model, r["features"])[counter]}
                for k in (1, 2, 3):
                    preds[f"neighbours_{k}"] = _corrected(model, r["point"], r["features"], train,
                                                          counter, k)[0]
                for meth, pv in preds.items():
                    acc.setdefault(fold, {}).setdefault(lvl, {}).setdefault(counter, {}) \
                       .setdefault(meth, []).append(abs(pv - meas) / meas)
    return {fold: {lvl: {"n": len(next(iter(next(iter(c.values())).values()))),
                         **{counter: {meth: {"mean": round(float(np.mean(e)), 4),
                                             "worst": round(float(np.max(e)), 4)}
                                      for meth, e in ms.items()}
                            for counter, ms in c.items()}}
                   for lvl, c in by.items()}
            for fold, by in acc.items()}


# -- the answer ------------------------------------------------------------------------------------
def _record() -> dict | None:
    path = model_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _measure_command(p) -> str:
    kind, q = p
    args = " ".join(f"{k}={v}" for k, v in q.items())
    return (f"python -m waveflow.dsp.nco.calib measure <work dir> {kind} {args}  (Vitis HLS 2025.1; "
            f"then copy the row into the ledger's rows/ and its reports/, and run `calib fit`)")


def point_of(blk) -> tuple:
    """A built block's configuration as the ledger keys it (:func:`point`)."""
    from .hw import SinCos

    kind = "sincos" if isinstance(blk, SinCos) else ("nco_src" if blk.is_source else "nco")
    full = {}
    for k in PARAMS[kind]:
        v = getattr(blk, k)
        full[k] = v if isinstance(v, str) else int(v)
    return (kind, full)


def estimate(kind: str, **params) -> dict:
    """LUT, FF, DSP and BRAM_18K for one configuration (csynth's estimate, Vitis HLS 2025.1,
    xczu48dr at 4 ns), with its :class:`~waveflow.calib.confidence.Confidence` under ``"confidence"``:
    ``EXACT`` from the ledger, else ``INTERPOLATED`` or ``EXTRAPOLATED`` (the module's docstring)."""
    return estimate_point(point(kind, **params))


def estimate_point(p) -> dict:
    """:func:`estimate` for a configuration :func:`point` or :func:`point_of` gave."""
    from waveflow.calib.confidence import Confidence, ConfidenceLevel

    f = features(p)
    rec = _record()
    if rec is None:
        return {**counted(f), "lut": 0, "ff": 0,
                "confidence": Confidence.uncalibrated(f"{RESOURCE_MODEL} has not been fitted")}
    measured = ledger()
    lvl, outside = tier(p, f, measured)
    facts: dict = {"model": RESOURCE_MODEL, "predicts": "the top's csynth estimate",
                   "part": rec["part"], "period_ns": rec["period_ns"], "tool": rec["tool"]}
    if lvl == ConfidenceLevel.EXACT.value:
        row = next(r for r in measured if r["label"] == label(p))
        out = {k: int(row["csynth"][k]) for k in ("lut", "ff", "dsp", "bram")}
        facts.update(summary=f"{RESOURCE_MODEL}: measured ({label(p)})", ledger=label(p),
                     clock_ns=row["csynth"]["clock_ns"], ii=row["csynth"]["ii"])
        return {**out, "confidence": Confidence(level=ConfidenceLevel.EXACT, facts=facts)}
    model = rec["counters"]
    ev = rec.get("evaluation", {}).get("value", {}).get(lvl, {})
    out = dict(counted(f))
    if lvl == ConfidenceLevel.INTERPOLATED.value:
        nbs: list[str] = []
        for counter in ("lut", "ff"):
            v, nbs = _corrected(model, p, f, measured, counter)
            out[counter] = round(v)
        meth = f"neighbours_{NEIGHBOURS}"
        facts.update(summary=f"{RESOURCE_MODEL}: fitted inside the measured range, corrected by "
                             f"{', '.join(nbs)}", neighbours=nbs)
    else:
        for counter in ("lut", "ff"):
            out[counter] = round(predict(model, f)[counter])
        meth = "linear"
        facts.update(summary=f"{RESOURCE_MODEL}: extrapolated past the measured {outside}",
                     outside=outside, measure=_measure_command(p))
    facts["expected_error"] = {c: ev[c][meth] for c in ("lut", "ff") if c in ev}
    facts["dsp_bram"] = f"counted (exact on all {len(measured)} ledger points)"
    if lvl == ConfidenceLevel.EXTRAPOLATED.value:
        facts["dsp_bram"] += "; not checked past their range (an operand past 18 bits can take a " \
                             "second DSP)"
    return {**out, "confidence": Confidence(level=ConfidenceLevel(lvl), facts=facts)}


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


def file_build(root, p, directory=None) -> dict:
    """File a point already built through ``csynth`` at *root* (an RTL gate's folder, say) in the
    ledger, nothing rebuilt: its row ``rows/added_<label>.json`` and its csynth XML reports
    ``reports/<label>/`` (*directory*, the filed ledger by default).  Returns the row."""
    import shutil

    d = Path(directory) if directory is not None else ledger_dir()
    row = {"point": [p[0], p[1]], "label": label(p), "features": features(p),
           "csynth": read_csynth(Path(root))}
    reports = d / "reports" / label(p)
    reports.mkdir(parents=True, exist_ok=True)
    for x in sorted(_csynth_xml(Path(root)).parent.glob("*.xml")):
        shutil.copy2(x, reports / x.name)
    (d / "rows").mkdir(parents=True, exist_ok=True)
    added_path(d / "rows", p).write_text(json.dumps(row, indent=1) + "\n", encoding="utf-8")
    return row


def file_gates(directory=None) -> dict:
    """:func:`file_build` for each of the block's RTL gates (``tests/gates/nco/``), from its own
    csynth (``python -m waveflow.scripts.xsi_prereqs --only nco`` builds them).  ``{gate: row}``."""
    from .timing import _gates

    g = _gates()
    return {name: file_build(g.root_of(name), point(kind, **kw), directory)
            for name, (kind, kw) in g.GATES.items()}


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


def calibrate(directory=None) -> dict:
    """Fit LUT and FF on every ledger row (*directory*, the filed ledger's ``rows/`` by default),
    check the counted DSP and BRAM against them, run the evaluation, and file the model."""
    rs = ledger(directory)
    for r in rs:
        part = r["csynth"].get("part")
        if part and not str(part).startswith("xczu48dr"):
            raise ValueError(f"{r['label']}: built for {part}, not the xczu48dr")
    model = fit(rs)
    report = _report(model, rs)
    if report["dsp"]["worst"] or report["bram"]["worst"]:
        raise ValueError("the counted DSP or BRAM misses a ledger point: correct the rule first "
                         f"(dsp {report['dsp']['rel']}, bram {report['bram']['rel']})")
    record = {"counters": model, "counted": {"dsp_lut": DSP_LUT, "dsp_lut_two_pi": DSP_LUT_TWO_PI,
                                             "dsp_lut_d_w": DSP_LUT_D_W, "dsp_cmult": DSP_CMULT,
                                             "dsp_gain": DSP_GAIN},
              "features": {"cordic_iters_a_stage": CORDIC_ITERS_A_STAGE, "gain_mul_reg_w": GAIN_MUL_REG_W,
                           "max_terms": MAX_TERMS, "neighbours": NEIGHBOURS},
              "ledger": len(rs), "fit": report, "evaluation": evaluate(rs),
              "targets": {"mean": TARGET_MEAN, "worst": TARGET_WORST, "on": "value folds, INTERPOLATED"},
              "note": "the candidate terms were written after the csynth reports were read",
              "plan": "plans/nco_cordic.md Stage 6c"}
    _file(record)
    return record


# -- the filed model, as the blocks' model (``SinCos.get_rm``, ``Nco.get_rm``) ---------------------
def resource_model(for_platform=None):
    """The blocks' resource model as a :class:`~waveflow.calib.resource_model.ResourceModel`: what
    ``get_rm`` returns, so ``estimate_system`` prices a block by :func:`estimate_point`."""
    from waveflow.linalg.cost import check_platform, platform

    check_platform(for_platform)
    return NcoResourceModel(name=RESOURCE_MODEL, platform=platform())


from waveflow.calib.resource_model import ResourceModel as _ResourceModel


class NcoResourceModel(_ResourceModel):
    """A block's LUT, FF, DSP and BRAM_18K (its top's csynth estimate) by :func:`estimate_point`:
    measured where the ledger has it, fitted where not, at the level :func:`tier` gives."""

    def declared_counters(self) -> tuple:
        return ("lut", "ff", "dsp", "bram")

    def predict(self, comp, **runtime) -> dict:  # type: ignore[override]  # a mapping, as ResourceModel
        e = estimate_point(point_of(comp))
        return {k: int(e[k]) for k in self.declared_counters()}

    def confidence(self, comp, **runtime):
        return estimate_point(point_of(comp))["confidence"]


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
    if a[:1] in (["measure"], ["estimate"]) and len(a) >= (3 if a[0] == "measure" else 2):
        cmd, rest = a[0], a[1:]
        where = Path(rest.pop(0)) if cmd == "measure" else None
        kind, kv = rest[0], dict(x.split("=", 1) for x in rest[1:])
        params = {k: (v if v in ("cordic", "lut", "multiply") else int(v)) for k, v in kv.items()}
        if cmd == "estimate":
            e = estimate(kind, **params)
            conf = e.pop("confidence")
            print(json.dumps({**e, "level": conf.level.value, "facts": conf.facts}, indent=1))
            return 0
        assert where is not None
        p = point(kind, **params)
        row = measure(p, where / label(p))
        added_path(where, p).write_text(json.dumps(row, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(row["csynth"]))
        return 0
    if a[:1] == ["file-gates"] and len(a) == 1:
        for name, row in file_gates().items():
            print(f"{name}: {row['label']} {json.dumps(row['csynth'])}")
        return 0
    if a[:1] == ["fit"] and len(a) in (1, 2):
        r = calibrate(a[1] if len(a) == 2 else None)
        print(json.dumps({"basis": {k: r["counters"][k]["basis"] for k in ("lut", "ff")},
                          "evaluation": r["evaluation"]}, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
