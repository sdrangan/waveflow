"""The black-box optimizer replay (examples/aoa_detect/dse/replay.py): its clock and its picks."""
import math

import pytest

import examples.aoa_detect.dse.replay as R
from examples.aoa_detect.dse.space import Design, designs


@pytest.fixture(autouse=True)
def _v2():
    """The committed v2 caches (500 blocks, the v2 truth stand-in); v3 is restored after."""
    import examples.aoa_detect.dse.oracle as oracle
    from examples.aoa_detect.dse.space import RESOURCE_MODEL

    saved = (oracle.MODEL_VERSION, oracle.CACHE, RESOURCE_MODEL["version"])
    R._init("truth", version="v2", full=500, short=(200, 100, 50))
    yield
    oracle.MODEL_VERSION, oracle.CACHE, RESOURCE_MODEL["version"] = saved
    R._TABLES.clear()


def test_sweep_charges_every_block_once_and_finds_the_optimum():
    r = R.run_study("sweep", 0.5, 0, 0)
    configs = {}
    for d in designs():
        configs.update(R.block_configs(d))
    synth = sum(R.synth_cost(k) for k in configs.values())
    assert r["blocks_built"] == len(configs)
    assert r["explore_s"] > synth                     # synthesis, then calibration and pysim on top
    assert r["confirms"] == R.MAX_CONFIRMS
    assert r["regret"] == 1.0                          # the whole space in pysim, the shortlist at RTL


def test_rtl_cost_grows_with_the_trace_and_the_units():
    small, big = Design(n_search=1, n_check=1), Design(n_search=4, n_check=4)
    assert R.rtl_cost(small, 500) > R.rtl_cost(small, 50)
    assert R.rtl_cost(big, 200) - R.rtl_cost(small, 200) == pytest.approx(26.0)


@pytest.mark.parametrize("arm", ["rtl500", "pysim"])
def test_tpe_arm_runs_and_its_trace_is_on_the_clock(arm):
    pytest.importorskip("optuna")
    r = R.run_study(arm, 0.5, 0, 30)
    assert 0 < r["designs"] <= 30
    assert r["trace"] and all(c > 0 for c, _g in r["trace"])
    assert r["total_s"] >= r["explore_s"]
    assert r["regret"] >= 1.0 or math.isinf(r["regret"])
