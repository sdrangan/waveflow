"""The vector unit's device at RTL (``plans/aoa_devices_rtl.md``, Part B).

``examples/aoa_detect/check_system.py`` through the system flow: the device -- the unit's body and its
``MemRStream``, csynth'd by Vitis HLS 2025.1 for ``xczu48dr`` at 4 ns -- reading a ring memory (the
full-rate window, its record) over AMD's crossbar, a ``MemWStream`` filling it, xsim 2025.1.

* **RTL = pysim, values**: the 20 blocks' 480 jobs (three fills of the ring's 8 slots, a run each):
  every ``pb`` the golden's, and the RTL's recordings equal pysim's (``compare``);
* **late**: a slot's header overwritten by a second writer during a job's read -- that job and the
  next of the slot ``LATE``, the other slot's ``OK``;
* **time**: a job alone, from its word's acceptance to its result, at RTL against pysim on the
  measured tail (``units.CHECK_TAIL_CYCLES``), and every job of the values runs alike.

Run: ``pytest tests/examples/test_aoa_check_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import check_build as kb
from examples.aoa_detect.check_system import check, check_system, pysim_job_cycles, rtl_job_cycles
from examples.aoa_detect.check_system_build import RUNS, build_dag, top, work_of
from waveflow.build.build import BuildConfig


@pytest.fixture(scope="module")
def runs():
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    dag, prefixes = build_dag(1)
    out = {}
    for run, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=kb.root_of(1), params={}), through=f"{p}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
        out[run] = work_of(*run)
    return out


def _results(work) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / "res")
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, 2) for b in bursts])
            if bursts else np.zeros((0, 2), dtype=np.uint64))


def _rtl_check(runs, run):
    work = runs[run]
    sysm = check_system(run[1], run[0])
    check(_results(work), sysm.sc, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    return work, sysm


VALUES = [r for r in RUNS if r[1].startswith("values")]


@pytest.mark.xsi
@pytest.mark.parametrize("run", VALUES, ids=lambda r: top(*r))
def test_every_result_is_the_goldens(runs, run):
    _work, sysm = _rtl_check(runs, run)
    assert len(sysm.sc.jobs) == {"values0": 192, "values1": 192, "values2": 96}[run[1]]


@pytest.mark.xsi
def test_an_overwritten_slot_is_late(runs):
    from examples.aoa_detect.schemas import ReadStatus

    _work, sysm = _rtl_check(runs, (1, "late"))
    assert [int(s) for s, _ in sysm.sc.want] == [ReadStatus.OK, ReadStatus.LATE, ReadStatus.LATE,
                                                 ReadStatus.OK]


#: A job alone at one bank, from its word's acceptance to its result's (xsim 2025.1, Vitis HLS
#: 2025.1, ``xczu48dr`` at 4 ns), recorded 2026-11-28.  Exact: a cycle that moves is a behaviour change.
WANT_ALONE = 356


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=lambda r: top(*r))
def test_each_job_takes_pysims_time(runs, run):
    """Every job taken by an idle unit (the first of a run, and each one after the late run's gap)
    against pysim on the measured tail: within a cycle; the job alone exact.  (A job queued behind
    another is taken by the RTL's port at once and by pysim's unit when it is free: those are compared
    by their results' cycles, each within a cycle.)"""
    work = runs[run]
    sysm = check_system(run[1], run[0])
    rtl = rtl_job_cycles(work, sysm)
    sysm.run()
    pys = pysim_job_cycles(sysm)
    assert len(rtl) == len(pys) == len(sysm.sc.jobs)
    res_diff = [r[1] - p[1] for r, p in zip(rtl, pys)]
    print(f"{top(*run)}: RTL {[b - a for a, b in rtl[:4]]}..., pysim {[b - a for a, b in pys[:4]]}...; "
          f"result cycles RTL - pysim in [{min(res_diff)}, {max(res_diff)}] (xsim 2025.1)")
    assert rtl[0][1] - rtl[0][0] == WANT_ALONE
    assert abs((rtl[0][1] - rtl[0][0]) - (pys[0][1] - pys[0][0])) <= 1
    assert max(abs(d) for d in res_diff) <= 1, res_diff
