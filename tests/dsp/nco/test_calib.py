"""The NCO resource model (``waveflow.dsp.nco.calib``), without Vitis: the measured sets, the counted
DSP and BRAM, the basis selection on synthetic rows, the three levels (EXACT, INTERPOLATED,
EXTRAPOLATED), and the filed record against its ledger (39 csynth runs, Vitis HLS 2025.1,
xczu48dr-ffvg1517-2-e at 4 ns) and the plan's bar.  The record is checked, never re-measured.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from waveflow.dsp.nco import calib as c


def test_the_sets_are_distinct_and_every_point_builds():
    fit = [c.label(p) for p in c.RESOURCE_FIT]
    held = [c.label(p) for p in c.RESOURCE_HOLDOUT]
    assert len(set(fit)) == len(fit) and len(set(held)) == len(held)
    assert not set(fit) & set(held), "a held-out point is in the fit set"
    for p in c.RESOURCE_FIT + c.RESOURCE_HOLDOUT:
        blk, _top = c.block(p)
        assert int(blk.s) == p[1]["s"]


def test_the_fit_set_covers_every_option():
    f = [c.features(p) for p in c.RESOURCE_FIT]
    kinds = {p[0] for p in c.RESOURCE_FIT}
    assert kinds == {"sincos", "nco", "nco_src"}
    assert {x["s"] for x in f} == {1, 4}
    assert any(x["lut"] for x in f) and any(x["cordic_bits"] for x in f)
    assert any(x["multiply"] for x in f) and any(x["gain_comp"] for x in f)
    assert {p[1]["out_w"] for p in c.RESOURCE_FIT} == {12, 16, 18}


def test_held_out_points_lie_inside_the_fit_range():
    """Every held-out term value is inside the range the fit set spans: the model interpolates."""
    fit = [c.features(p) for p in c.RESOURCE_FIT]
    for p in c.RESOURCE_HOLDOUT:
        f = c.features(p)
        for t in c.CANDIDATES:
            vals = [c.term(x, t) for x in fit]
            assert min(vals) <= c.term(f, t) <= max(vals), (c.label(p), t)


def test_the_mixer_cordic_datapath_ignores_the_table():
    a = c.features(c._mix(1, "cordic", 16, 16, impl="cordic"))
    b = c.features(c._mix(1, "cordic", 16, 16, impl="lut", lut_addr=12))
    assert a == b


def test_the_registers_hls_adds():
    """The fitted terms for registers HLS adds (Vitis HLS 2025.1, xczu48dr at 4 ns): SinCos's
    quarter-turn select carried through the CORDIC's stages, and the gain multipliers it registers."""
    sc = c.features(c._sc(1, "cordic", 18, 18, n_iter=18))          # x/y of 26 bits, 9 stages
    assert sc["quarter_carry"] == 2 * 26 * 9                          # fit_2's report: 468 FF
    assert c.features(c._sc(4, "lut", 18, 18))["quarter_carry"] == 0
    assert c.features(c._src(1, "cordic", 18, n_iter=18))["quarter_carry"] == 0
    assert c.features(c._mix(1, "multiply", 16, 16, n_iter=18))["quarter_carry"] == 0
    assert c.features(c._mix(4, "cordic", 16, 16, n_iter=14))["gain_reg"] == 2        # x/y 24 bits
    assert c.features(c._mix(4, "cordic", 12, 16, n_iter=18))["gain_reg"] == 0        # x/y 21 bits
    assert c.features(c._mix(4, "cordic", 16, 16, n_iter=14, gain_comp=0))["gain_reg"] == 0


def test_counted_dsp_and_bram():
    assert c.counted(c.features(c._sc(1, "cordic", 16, 18))) == {"dsp": 0, "bram": 0}
    lut4 = c.counted(c.features(c._sc(4, "lut", 16, 18, lut_addr=10)))  # d of 6 bits: d * 2 pi on a DSP
    assert lut4["dsp"] == 4 * (c.DSP_LUT + c.DSP_LUT_TWO_PI) and lut4["bram"] == 4   # 1024 x 18 a lane
    narrow = c.counted(c.features(c._sc(4, "lut", 16, 18, lut_addr=12)))  # d of 4 bits: in LUTs
    assert narrow["dsp"] == 4 * c.DSP_LUT
    mult = c.counted(c.features(c._mix(4, "multiply", 16, 16, impl="cordic")))
    assert mult == {"dsp": 4 * c.DSP_CMULT, "bram": 0}
    gc = c.counted(c.features(c._mix(1, "cordic", 16, 16, gain_comp=1)))
    assert gc == {"dsp": c.DSP_GAIN, "bram": 0}
    src = c.counted(c.features(c._src(4, "cordic", 16)))                  # the end phase is a register
    assert src == {"dsp": 0, "bram": 0}


def _synthetic(points, rng):
    """Rows whose LUT and FF are a known law of the candidates, with 1 % noise."""
    out = []
    for p in points:
        f = c.features(p)
        lut = 300 + 1.1 * c.term(f, "s*cordic_bits") + 9 * c.term(f, "s*out_w") + 150 * f["command"]
        ff = 250 + 1.4 * c.term(f, "s*cordic_bits") + 6 * c.term(f, "s*out_w")
        cnt = c.counted(f)
        out.append({"point": list(p), "label": c.label(p), "features": f,
                    "csynth": {"lut": int(lut * (1 + 0.01 * rng.standard_normal())),
                               "ff": int(ff * (1 + 0.01 * rng.standard_normal())),
                               "dsp": cnt["dsp"], "bram": cnt["bram"], "clock_ns": 2.9, "ii": 1,
                               "part": "xczu48dr-ffvg1517-2-e"}})
    return out


def test_the_basis_selection_finds_a_known_law():
    rng = np.random.default_rng(3)
    rows = _synthetic(c.RESOURCE_FIT + c.RESOURCE_HOLDOUT, rng)
    model = c.fit(rows)
    assert "s*cordic_bits" in model["lut"]["basis"] and "s*cordic_bits" in model["ff"]["basis"]
    for k in ("lut", "ff"):
        assert model[k]["loo_mean"] < 0.03, (k, model[k])


def test_the_closed_form_leave_one_out_is_leave_one_out():
    rng = np.random.default_rng(1)
    X, y = rng.uniform(1, 10, (12, 3)), rng.uniform(100, 200, 12)
    brute = []
    for i in range(len(y)):
        keep = np.arange(len(y)) != i
        coef = c._lstsq(X[keep], y[keep])
        brute.append(abs(coef[0] + X[i] @ coef[1:] - y[i]) / y[i])
    assert c._loo(X, y) == pytest.approx(float(np.mean(brute)), rel=1e-9)


def test_a_row_for_another_point_is_refused(tmp_path):
    rng = np.random.default_rng(0)
    rows = _synthetic(c.RESOURCE_FIT, rng)
    rows[0], rows[1] = rows[1], rows[0]
    for i, row in enumerate(rows):
        c.row_path(tmp_path, "fit", i).write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="pre-registered"):
        c.rows(tmp_path, "fit")


# -- the ledger and the filed record ---------------------------------------------------------------
def _record() -> dict:
    path = c.model_path()
    if not path.is_file() or "evaluation" not in json.loads(path.read_text(encoding="utf-8")):
        pytest.skip("the NCO resource model has not been fitted on its ledger (plans/nco_cordic.md, 6c)")
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_ledger_holds_every_measured_point_and_its_reports():
    rows = c.ledger()
    assert len(rows) == len(c.RESOURCE_FIT) + len(c.RESOURCE_HOLDOUT) + 5 == 39   # and the 5 RTL gates
    for r in rows:
        assert r["csynth"]["part"] == "xczu48dr-ffvg1517-2-e" and r["csynth"]["target_ns"] == 4.0
        assert r["csynth"]["ii"] == 1 and r["csynth"]["clock_ns"] < 4.0
        assert (c.ledger_dir() / "reports" / r["label"] / "csynth.xml").is_file(), r["label"]


def test_dsp_and_bram_are_counted_exactly_on_the_ledger():
    for r in c.ledger():
        got = c.counted(r["features"])
        assert (got["dsp"], got["bram"]) == (r["csynth"]["dsp"], r["csynth"]["bram"]), r["label"]


def test_the_filed_fit_is_the_fit_of_its_ledger():
    rec = _record()
    assert rec["part"].startswith("xczu48dr") and rec["period_ns"] == 4.0 and "2025.1" in rec["tool"]
    assert rec["ledger"] == 39
    refit = c.fit(c.ledger())
    for k in ("lut", "ff"):
        assert refit[k]["basis"] == rec["counters"][k]["basis"]
        assert refit[k]["coefs"] == pytest.approx(rec["counters"][k]["coefs"], rel=1e-9)
    assert rec["features"]["neighbours"] == c.NEIGHBOURS


def test_a_measured_point_is_exact():
    _record()
    for r in c.ledger():
        kind, params = r["point"]
        e = c.estimate(kind, **params)
        assert e["confidence"].level.value == "EXACT", r["label"]
        assert {k: e[k] for k in ("lut", "ff", "dsp", "bram")} == \
               {k: r["csynth"][k] for k in ("lut", "ff", "dsp", "bram")}


def test_defaults_and_unused_parameters_find_the_measured_point():
    """A query names only what it sets; the block fills the rest (``point``)."""
    _record()
    e = c.estimate("sincos", s=4, out_w=16, wa=16, n_iter=14)        # holdout_0, impl by default
    assert e["confidence"].level.value == "EXACT" and e["lut"] == 11826


def test_the_levels_of_unmeasured_points():
    _record()
    inside = c.estimate("nco", s=4, datapath="cordic", data_w=16, out_w=16, n_iter=12)
    assert inside["confidence"].level.value == "INTERPOLATED"
    assert inside["confidence"].facts["neighbours"]
    lanes = c.estimate("nco_src", s=2)                                 # no lane count between 1 and 4
    assert lanes["confidence"].level.value == "EXTRAPOLATED"
    assert lanes["confidence"].facts["outside"] == ["s"]
    wide = c.estimate("nco", s=4, datapath="cordic", data_w=24, out_w=24)
    f = wide["confidence"].facts
    assert wide["confidence"].level.value == "EXTRAPOLATED" and set(f["outside"]) == {"data_w", "out_w"}
    assert "calib measure" in f["measure"] and "data_w=24" in f["measure"]


def test_an_unmeasured_regime_is_extrapolated():
    """Without the gain-compensated mixers whose multipliers HLS registers (x/y past
    GAIN_MUL_REG_W), a point in that regime is extrapolated even inside every parameter's range."""
    rows = [r for r in c.ledger() if not r["features"]["gain_reg"]]
    p = c.point("nco", s=4, datapath="cordic", data_w=16, out_w=16, n_iter=14)
    lvl, outside = c.tier(p, c.features(p), rows)
    assert lvl == "EXTRAPOLATED" and "regime" in outside


def test_an_added_row_joins_the_ledger(tmp_path):
    for src in (c.ledger_dir() / "rows").glob("*.json"):
        (tmp_path / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    p = c.point("nco_src", s=2)
    row = _synthetic([p], np.random.default_rng(0))[0]
    c.added_path(tmp_path, p).write_text(json.dumps(row), encoding="utf-8")
    assert len(c.ledger(tmp_path)) == 40
    other = c.point("nco_src", s=1, out_w=14)
    c.added_path(tmp_path, other).write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="its row is for"):
        c.ledger(tmp_path)


def test_the_filed_evaluation_against_the_bar():
    """The evaluation filed with the model (each value of each parameter held out, the basis chosen
    afresh in each fold), at INTERPOLATED, by the method the model uses there.  DSP and BRAM are
    exact (above).  LUT and FF meet the plan's bar, mean and worst.  FF's worst was 16 % on the
    34-point ledger (the gain-compensated CORDIC mixer at s = 4, fit_15, whose x/y chain HLS starts a
    stage later); the RTL gate ``mix_cordic_s1``, filed since, is a measured neighbour in its regime
    (0.4 %), and the worst is now 9.5 % (the table SinCos at s = 4, lut_addr 10 held out).  The
    neighbour correction is kept for FF, where it helps; on LUT it is within a tenth of a percent of
    the fit alone (:data:`waveflow.dsp.nco.calib.NEIGHBOURS`)."""
    rec = _record()
    ev = rec["evaluation"]["value"]["INTERPOLATED"]
    meth = f"neighbours_{c.NEIGHBOURS}"
    assert ev["n"] >= 10
    for counter in ("lut", "ff"):
        assert ev[counter][meth]["mean"] <= c.TARGET_MEAN, counter
        assert ev[counter][meth]["worst"] <= c.TARGET_WORST, counter
    assert ev["ff"][meth]["mean"] <= ev["ff"]["linear"]["mean"]
    assert ev["lut"][meth]["mean"] <= ev["lut"]["linear"]["mean"] + 0.001


def test_the_block_model_prices_a_block():
    _record()
    from waveflow.dsp.nco.rtl import make

    blk, _top = make("sincos", s=4, impl="cordic", out_w=16, wa=16, n_iter=14)
    rm = type(blk).get_rm(None)
    assert rm.predict(blk) == {"lut": 11826, "ff": 3021, "dsp": 0, "bram": 0}
    assert rm.confidence(blk).level.value == "EXACT"


def test_estimate_on_the_command_line(capsys):
    _record()
    assert c.main(["estimate", "nco_src", "s=2"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["level"] == "EXTRAPOLATED" and out["facts"]["outside"] == ["s"]


def test_a_built_point_is_filed_with_its_row_and_reports(tmp_path):
    """``file_build`` (``calib file-gates``) reads a finished csynth and files it: a filed point's own
    reports, laid out as a build, give back its row exactly, and the reports are copied beside it."""
    import shutil

    r = c.ledger()[0]
    p = c.point(r["point"][0], **r["point"][1])
    src = c.ledger_dir() / "reports" / r["label"]
    build = tmp_path / "build" / "x_proj" / "solution1" / "syn" / "report"
    shutil.copytree(src, build)
    row = c.file_build(tmp_path / "build", p, tmp_path / "ledger")
    assert row["csynth"] == r["csynth"] and row["label"] == r["label"]
    assert json.loads(c.added_path(tmp_path / "ledger" / "rows", p).read_text()) == row
    assert sorted(x.name for x in (tmp_path / "ledger" / "reports" / r["label"]).iterdir()) == \
           sorted(x.name for x in src.iterdir())
