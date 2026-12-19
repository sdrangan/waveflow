"""The emitter example's whole DUT with the real systolic unit at RTL against pysim (``plans/aoa_devices_rtl.md``,
Part E with Part D's unit).

Design 6 (``dut_system.DESIGNS``): one 512-bit bank, two systolic units on the fed engine
(``search_unit.SearchDevice``), one vector unit, catch-up, ``R`` = 4, 16 credits; the 200 blocks of
``timing_workload(seed=1)`` at 2,083 cycles; every device csynth'd by Vitis HLS 2025.1 for ``xczu48dr`` at
4 ns, xsim 2025.1.  Part E's gate on it: ``compare`` clean (the result sink by the example: the shared
front's order); the same result messages as the model (``AoaSystem``, the systolic unit
``SearchUnit(engine="fed")``) and as the DUT's own pysim; each decision time within the design's bound of
the model's (``test_aoa_dut_xsi.bound``); the capture's counters equal; the last result pinned.  The
decision times and the xsim run's cost are recorded by ``examples/aoa_detect/dut_real.py``.

Run: ``pytest tests/examples/test_aoa_dut_real_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import dut_build as db
from examples.aoa_detect.dut_system import counters_of, decision_times, decisions, dut_system, model, results_of

RUN = ("rate", 6)


@pytest.fixture(scope="module")
def work():
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    dag, prefixes = db.build_dag([RUN])
    p = prefixes[RUN]
    res = dag.run(BuildConfig(root_dir=db.root(1), params={}), through=f"{p}compare")
    bad = {k: r.message[-1500:] for k, r in res.items() if not r.success}
    if bad:
        pytest.fail(f"{p}: {bad}")
    return db.work_of(*RUN)


def _bursts(w, name):
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(w / "xsi_run" / "vectors" / name))


def _cycles(w, name):
    return np.fromfile(w / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


@pytest.mark.xsi
def test_compare_is_clean(work):
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]


def _decision_times(work):
    sysm = dut_system(*RUN[:1], design=RUN[1])
    msgs = results_of(_bursts(work, "res"))
    rtl = decision_times(msgs, _cycles(work, "res"), _cycles(work, "samp_acc"), sysm)
    m = model(*RUN)
    pys = {(int(r.block), int(r.channel), int(r.kind)): float(x) for (r, _), x in zip(m.results, m.decision_times())}
    return sysm, msgs, rtl, m, pys


@pytest.mark.xsi
def test_the_same_results_and_counters(work):
    sysm, msgs, _rtl, m, _pys = _decision_times(work)
    assert sorted(decisions(msgs)) == sorted(m.decisions()) and len(msgs) > 200
    c = counters_of(_bursts(work, "out"), sysm.kernel.bank_bits)
    assert (c["blocks"], c["notified"], c["dropped"]) == (
        int(m.cap.counts["blocks"]), int(m.cap.counts["notified"]), int(m.cap.counts["dropped"]))


#: Missed, recorded (``plans/aoa_devices_rtl.md``, Part E with the real unit): 12 of 305 results beyond
#: (readers - 1) bursts -- 9 departures on the design's one vector unit (a pool of one, design 4's
#: mechanism: its jobs served in another order, up to 2,369 cycles) and 3 arrivals by 1 to 22 cycles.
BOUND_MISSED = pytest.mark.xfail(strict=True, reason="a pool of one vector unit: 9 of 151 departures beyond "
                                 "the bound (up to 2,369 cycles: the pool's order), 3 of 154 arrivals by 1 to 22")


@pytest.mark.xsi
@BOUND_MISSED
def test_each_decision_within_the_bound_of_the_models(work):
    from tests.examples.test_aoa_dut_xsi import bound

    _sysm, _msgs, rtl, _m, pys = _decision_times(work)
    d = np.array([rtl[k] - pys[k] for k in sorted(pys)])
    q = np.percentile(np.abs(d), [50, 90, 99, 100])
    print(f"design 6: {len(d)} results; |RTL - pysim| median {q[0]:.0f}, p90 {q[1]:.0f}, p99 {q[2]:.0f}, "
          f"max {q[3]:.0f} of {bound(RUN[1])}; mean {d.mean():.1f} cycles (xsim 2025.1)")
    assert np.abs(d).max() <= bound(RUN[1]), sorted(d)[:5] + sorted(d)[-5:]


@pytest.mark.xsi
def test_the_p99_decision_time_is_the_models(work):
    """What the study reads off the run: the p99 decision time, RTL against the model, within 1 %
    (measured: 5,033.5 against 5,036.0 cycles)."""
    _sysm, _msgs, rtl, _m, pys = _decision_times(work)
    a, b = np.percentile(list(rtl.values()), 99), np.percentile(list(pys.values()), 99)
    assert abs(a - b) <= 0.01 * b, (a, b)


#: The run's result messages and the last one's cycle (xsim 2025.1), recorded 2026-12-03 with the engine's array
#: as RTL (``plans/systolic_core_v2.md``, Phase 2a: a search 30 cycles longer; 419,675 on the HLS core,
#: 2026-11-29).  Exact.
WANT_LAST = (305, 419705)


@pytest.mark.xsi
def test_the_last_result_is_where_it_was(work):
    cyc = _cycles(work, "res")
    assert (len(cyc), int(cyc[-1])) == WANT_LAST
