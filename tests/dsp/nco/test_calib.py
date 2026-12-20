"""The NCO resource model's machinery (``waveflow.dsp.nco.calib``), without Vitis: the pre-registered
sets, the counted DSP and BRAM, the basis selection and the fit/score cycle on synthetic rows; and,
once the sweep has been run and scored on the lab machine, its filed record against the plan's bar.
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


def test_fit_and_score_once_on_synthetic_rows(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    for which, pts in c.RESOURCE_SETS.items():
        for i, row in enumerate(_synthetic(pts, rng)):
            c.row_path(tmp_path, which, i).write_text(json.dumps(row), encoding="utf-8")
    monkeypatch.setattr(c, "model_path", lambda: tmp_path / "model" / "params.json")
    rec = c.calibrate(tmp_path)
    assert "s*cordic_bits" in rec["counters"]["lut"]["basis"]
    assert rec["fit"]["dsp"]["worst"] == 0 and rec["fit"]["bram"]["worst"] == 0
    out = c.score(tmp_path)
    for k in ("lut", "ff"):
        assert out[k]["mean"] < 0.03, (k, out[k])
    with pytest.raises(RuntimeError, match="scored once"):
        c.score(tmp_path)


def test_a_row_for_another_point_is_refused(tmp_path):
    rng = np.random.default_rng(0)
    rows = _synthetic(c.RESOURCE_FIT, rng)
    rows[0], rows[1] = rows[1], rows[0]
    for i, row in enumerate(rows):
        c.row_path(tmp_path, "fit", i).write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="pre-registered"):
        c.rows(tmp_path, "fit")


def test_the_filed_record_meets_the_bar():
    """The lab's record (Vitis HLS 2025.1, xczu48dr at 4 ns), once scored: DSP and BRAM exact on the
    held-out points, LUT and FF within the plan's bar."""
    path = c.model_path()
    if not path.is_file() or "holdout" not in json.loads(path.read_text(encoding="utf-8")):
        pytest.skip("the NCO resource sweep has not been run and scored yet (plans/nco_cordic.md, 6c)")
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert rec["part"].startswith("xczu48dr") and rec["period_ns"] == 4.0
    h = rec["holdout"]
    assert h["dsp"]["worst"] == 0 and h["bram"]["worst"] == 0
    for k in ("lut", "ff"):
        assert h[k]["mean"] <= c.TARGET_MEAN and h[k]["worst"] <= c.TARGET_WORST, (k, h[k])
