"""The NCO timing calibration's driver (``waveflow.dsp.nco.timing``), without Vitis: its points, and
the calibration DAG's pysim half on each kind (the RTL half runs on the lab machine)."""
from __future__ import annotations

from waveflow.build.build import BuildConfig
from waveflow.dsp.nco import calib as c
from waveflow.dsp.nco import timing as t
from waveflow.dsp.nco.rtl import build_dag


def test_the_points_are_the_gates_and_the_resource_ledger():
    pts = t.points()
    assert len(pts) == 5 + 34
    assert sum(w.startswith("gate:") for _p, w in pts.values()) == 5
    assert {c.label(c.point(k, **q)) for k, q in c.RESOURCE_FIT + c.RESOURCE_HOLDOUT} <= set(pts)


def test_the_calibration_runs_in_pysim(tmp_path):
    for kind, kw in (("sincos", {"s": 1}), ("nco", {"s": 4, "impl": "lut", "datapath": "multiply"}),
                     ("nco_src", {"s": 4})):
        dag, _top = build_dag(tmp_path / kind / "xw", kind, calibrate=True, store_dir=tmp_path / "store",
                              **kw)
        res = dag.run(BuildConfig(root_dir=tmp_path / kind, params={"synth": "check"}),
                      through="calib_golden")
        assert all(r.success for r in res.values()), {k: r.message for k, r in res.items()}
