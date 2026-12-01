"""The buffer pool's whole DUT at RTL against pysim (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole
DUT*): ``examples/aoa_detect/dut_rtl.py``'s two pool designs -- R = 2, 2 x 512, 16 x 16, one search and one
check unit, with and without catch-up -- on 200 blocks of the gated site at load 0.25, seed 1, through the
system flow (Vitis HLS / Vivado / xsim 2025.1, ``xczu48dr`` at 4 ns), against the study's pysim (cache v7: the
pool's units charged their measured tails) at the RTL's pacing (``dut_rtl.model``).

The bar and each class's explanation: ``tests/examples/_dut_bar.py``.  The counts, the decisions and the
per-block rates are exact; each job's residual inside its class's bounds, and pinned (a cycle that moves is a
behaviour change).  Run: ``pytest tests/examples/test_aoa_dut_pool.py -m xsi``.
"""
from __future__ import annotations

import pytest

from examples.aoa_detect import dut_rtl as D
from tests.examples import _dut_bar as B

RUNS = list(D.POOL_RUNS)


def _id(run):
    return run.name


@pytest.fixture(scope="module")
def measured():
    return B.measure_runs(RUNS)


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_counts_and_decisions_are_pysims(measured, run):
    m = measured[run.name]
    B.check_counts(m)
    assert m["counts"]["pysim"]["late"] == 0 and m["counts"]["rtl"]["state"] == m["counts"]["pysim"]["notifications"]


#: The RTL's block delay p99 (cycles from a block's last word to its answer's commit -- the controller's state
#: message; against the golden), xsim 2025.1, recorded 2026-12-01 (v7; before, the commit was taken at the
#: controller's take of the result, 7 cycles earlier than pysim's stamp).
WANT_P99 = {"pool_2b_a16_1s1c_r2_s1_b200": 4186.69, "poolcu_2b_a16_1s1c_r2_s1_b200": 4202.69}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_per_block_metric_is_pysims(measured, run):
    """The rates exactly pysim's, the median too; the p99 within a few cycles (the front's lead), pinned."""
    m = measured[run.name]
    B.check_rates(m)
    r, p = m["block"]["rtl"]["golden"], m["block"]["pysim"]["golden"]
    assert abs(r["delay_p99"] - p["delay_p99"]) <= 6.0
    assert round(r["delay_p99"], 2) == WANT_P99[run.name]


#: Each design's residuals, RTL - pysim (xsim 2025.1, v7): the notifications', and the answers' by kind and
#: class, ``{residual: count}``.
WANT_RESIDUALS = {
    "pool_2b_a16_1s1c_r2_s1_b200": {
        "notif": {-5: 1, -2: 5, -1: 2, 0: 69},
        "check/alone": {0: 1, 1: 3, 2: 9, 3: 7, 4: 7}, "check/overlap": {-18: 1, -17: 1, -16: 1, -15: 1, 1: 1, 3: 1},
        "check/queued": {2: 2, 3: 1}, "check/queued+overlap": {-6: 1},
        "search/alone": {2: 9, 3: 10, 4: 7, 5: 6}, "search/overlap": {1: 1, 2: 1, 3: 1, 4: 1},
        "search/queued": {3: 1, 4: 1, 5: 1}, "search/queued+overlap": {-14: 1}},
    "poolcu_2b_a16_1s1c_r2_s1_b200": {
        "notif": {-5: 1, -2: 5, -1: 2, 0: 69},
        "check/alone": {-1: 1, 0: 1, 1: 8, 2: 3, 3: 8, 4: 6},
        "check/overlap": {-18: 1, -17: 1, -16: 1, -15: 1, 2: 1, 4: 1},
        "check/queued": {-1: 1, 3: 1, 4: 1}, "check/queued+overlap": {-9: 1},
        "search/alone": {2: 6, 3: 9, 4: 10, 5: 7}, "search/overlap": {1: 1, 2: 1, 3: 1, 4: 1},
        "search/queued": {4: 1, 5: 1, 6: 1}, "search/queued+overlap": {-13: 1}},
}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_each_job_differs_only_as_explained(measured, run):
    m = measured[run.name]
    B.check_bounds(m)
    assert B.residuals(m) == WANT_RESIDUALS[run.name], B.residuals(m)


#: Each run's last notification (the controller's take) and its counters' last word, xsim 2025.1.
WANT_LAST = {"pool_2b_a16_1s1c_r2_s1_b200": (404023, 457680), "poolcu_2b_a16_1s1c_r2_s1_b200": (404038, 457680)}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_last_cycles_are_exact(measured, run):
    m = measured[run.name]
    assert (m["last"]["notif"], m["last"]["out"]) == WANT_LAST[run.name]
