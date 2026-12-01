"""The buffer pool's whole DUT at RTL against pysim (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole
DUT*): ``examples/aoa_detect/dut_rtl.py``'s two pool designs -- R = 2, 2 x 512, 16 x 16, one search and one
check unit, with and without catch-up -- on 200 blocks of the gated site at load 0.25, seed 1, through the
system flow (Vitis HLS / Vivado / xsim 2025.1, ``xczu48dr`` at 4 ns), against the study's pysim at the RTL's
pacing (``dut_rtl.model``).

The bar is Part D's (``plans/aoa_site_c12_rtl.md``): the counts exact, each cycle within a cycle or explained.
The counts, the decisions and the per-block metric's rates are exact.  The cycles, at the controller's take
(pysim's controller stamps a notification ``msg_cycles`` after it, a result ``msg_cycles + result_extra``):

* each check answers 24 cycles sooner than pysim, each search 1 -- the pool's units read no header, which the
  study's tails (frozen) still charge (``tests/examples/test_aoa_units_pool.py``) -- and a check behind
  another in its unit adds the other's 24;
* the rest: pysim's front a few cycles a read ahead of the RTL's (searches 0 to 4 later at RTL), and the six
  jobs a design whose read overlapped the other unit's, 15 to 18 cycles sooner at RTL (pysim's front with two
  readers at once);
* notifications: 69 of 77 exact; 4 early ones in a burst (the controller's message cycles, Part B); **4 after
  an idle, two of them 2 cycles early, not explained** (the record's open item).

Each design's residuals are pinned (a cycle that moves is a behaviour change), inside bounds.  Run: ``pytest tests/examples/test_aoa_dut_pool.py -m xsi``.
"""
from __future__ import annotations

from collections import Counter

import pytest

from examples.aoa_detect import dut_rtl as D

RUNS = list(D.POOL_RUNS)


def _id(run):
    return run.name


@pytest.fixture(scope="module")
def measured():
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for run in RUNS:
        dag, p = D.build_dag(run)
        res = dag.run(BuildConfig(root_dir=run.root, params={}), through=f"{p}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
        out[run.name] = D.measure(run)
    return out


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_counts_and_decisions_are_pysims(measured, run):
    """Every notification and answer, each unit's jobs and results, the decisions (as a set), the capture's
    counters read back over the bus: RTL's equal pysim's."""
    m = measured[run.name]
    r, p = m["counts"]["rtl"], m["counts"]["pysim"]
    assert r["notifications"] == p["notifications"] == r["notified"] == p["notified"]
    assert r["state"] == p["answered"] == p["notifications"]
    assert (r["search_jobs"], r["check_jobs"]) == (p["search_jobs"], p["check_jobs"])
    assert (r["search_results"], r["check_results"]) == (r["search_jobs"], r["check_jobs"])
    assert r["decisions"] == p["decisions"] and m["same_decisions"]
    assert (r["blocks"], r["dropped"]) == (p["blocks"], p["dropped"]) and p["late"] == 0


#: The RTL's block delay p99 (cycles from a block's last word to its answer's commit; against the golden),
#: xsim 2025.1, recorded 2026-11-30.
WANT_P99 = {"pool_2b_a16_1s1c_r2_s1_b200": 4180.69, "poolcu_2b_a16_1s1c_r2_s1_b200": 4196.69}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_per_block_metric_is_pysims(measured, run):
    """Against the golden's own per-block answers: the miss and false-alarm rates exactly pysim's; the block
    delay's median pysim's and its p99 under pysim's by at most 10 cycles (the RTL answers sooner)."""
    m = measured[run.name]
    r, p = m["block"]["rtl"]["golden"], m["block"]["pysim"]["golden"]
    assert (r["occupied"], r["empty"]) == (p["occupied"], p["empty"])
    assert (r["miss_rate"], r["fa_rate"]) == (p["miss_rate"], p["fa_rate"])
    assert r["delay_median"] == p["delay_median"]
    assert -10.0 <= r["delay_p99"] - p["delay_p99"] <= 0.0
    assert round(r["delay_p99"], 2) == WANT_P99[run.name]


#: Each design's residuals at the controller's take, RTL - pysim, as measured (xsim 2025.1): notifications,
#: and answers by kind (0 a search, 1 a check), ``{residual: count}``.
WANT_RESIDUALS = {
    "pool_2b_a16_1s1c_r2_s1_b200": {"notif": {-5: 1, -2: 5, -1: 2, 0: 69},
        "search": {-16: 1, 0: 1, 1: 11, 2: 13, 3: 8, 4: 6},
        "check": {-54: 1, -46: 2, -45: 1, -42: 1, -41: 1, -40: 1, -39: 1, -24: 1, -23: 4, -22: 10, -21: 7, -20: 7}},
    "poolcu_2b_a16_1s1c_r2_s1_b200": {"notif": {-5: 1, -2: 5, -1: 2, 0: 69},
        "search": {-15: 1, 0: 1, 1: 7, 2: 11, 3: 13, 4: 7},
        "check": {-57: 1, -49: 1, -45: 1, -44: 1, -42: 1, -41: 1, -40: 1, -39: 1, -25: 1, -24: 1, -23: 8, -22: 4, -21: 9, -20: 6}},
}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_each_job_differs_only_as_explained(measured, run):
    """Notifications never later at RTL and at most 5 cycles sooner; each check answered at least 15 cycles
    sooner (its 24-cycle saving, less the front's few); each search within [-18, 5] (its 1-cycle saving, the
    front's lead, two readers at once) -- and the residuals as recorded."""
    jobs = measured[run.name]["jobs"]
    notif = [j[3] for j in jobs]
    search = [j[4] for j in jobs if j[0] == 0]
    check = [j[4] for j in jobs if j[0] == 1]
    assert all(-5 <= v <= 0 for v in notif), sorted(notif)[:5]
    assert all(v <= -15 for v in check), sorted(check)[-5:]
    assert all(-18 <= v <= 5 for v in search), (min(search), max(search))
    got = {"notif": dict(Counter(round(v) for v in notif)),
           "search": dict(Counter(round(v) for v in search)), "check": dict(Counter(round(v) for v in check))}
    assert got == WANT_RESIDUALS[run.name], got


#: Each run's last notification (the controller's take) and its counters' last word, xsim 2025.1.
WANT_LAST = {"pool_2b_a16_1s1c_r2_s1_b200": (404023, 457680), "poolcu_2b_a16_1s1c_r2_s1_b200": (404038, 457680)}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_last_cycles_are_exact(measured, run):
    m = measured[run.name]
    assert (m["last"]["notif"], m["last"]["out"]) == WANT_LAST[run.name]
