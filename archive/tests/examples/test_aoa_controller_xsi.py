"""The controller's device at RTL (``plans/aoa_devices_rtl.md``, Part C).

``examples/aoa_detect/ctl_system.py`` through the system flow: the device -- the controller's body and
both pools' ``StreamDispatch`` and ``StreamArbiter``, one top csynth'd by Vitis HLS 2025.1 for
``xczu48dr`` at 4 ns -- with a stand-in on each unit port (``UnitScript``), xsim 2025.1.

* **RTL = pysim**: every state message, job and result message, word for word and in order per stream
  (``compare``), and every job dispatched to the unit pysim dispatched it to (each stand-in checks its
  jobs against the dry run's and stops the run on one that is not);
* **the reference**: every notification answered once with the state the reference state machine says,
  the result messages its decisions;
* **time**: a notification to its job at a unit, a result to its state message: RTL against pysim on
  the measured model (``controller.MSG_CYCLES``, ``RESULT_EXTRA_CYCLES``); the run's last cycles exact.

Run: ``pytest tests/examples/test_aoa_controller_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import ctl_build as cb
from examples.aoa_detect.ctl_system import check, ctl_system, pysim_latencies, rtl_latencies
from examples.aoa_detect.ctl_system_build import build_dag, work_of
from waveflow.build.build import BuildConfig


@pytest.fixture(scope="module")
def run():
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    dag, p = build_dag()
    res = dag.run(BuildConfig(root_dir=cb.root(), params={}), through=f"{p}compare")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        pytest.fail(f"{p}compare: {bad}")
    return work_of()


def _bursts(work, name):
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(work / "xsi_run" / "vectors" / name))


@pytest.mark.xsi
def test_the_outputs_equal_pysim_and_the_reference(run):
    sysm = ctl_system()
    check(_bursts(run, "state"), _bursts(run, "result"), sysm.plan, where="XSI: ")
    cmp = json.loads((run / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]


@pytest.mark.xsi
def test_every_job_went_to_pysims_unit(run):
    p = ctl_system().plan
    for name, want in p.jobs.items():
        got = _bursts(run, f"{name}_job")
        assert len(got) == len(want), name
        assert all(np.array_equal(np.asarray(a).reshape(-1), np.asarray(b).reshape(-1))
                   for a, b in zip(got, want)), name


#: The run's last state message and last result message, xsim 2025.1 (Vitis HLS 2025.1, ``xczu48dr`` at
#: 4 ns), recorded 2026-11-28.  Exact: a cycle that moves is a behaviour change.
WANT_LAST = {"state": 31626, "result": 31093}


@pytest.mark.xsi
def test_each_message_takes_pysims_time(run):
    """Each of the 48 notifications to its job, each of the 48 results to its state message: within 3
    cycles of pysim (the controller's and the dispatcher's polling firings fall a cycle or two apart),
    on average within half a cycle; the last cycles exact."""
    sysm = ctl_system()
    rtl = rtl_latencies(run, sysm)
    sysm.run()
    pys = pysim_latencies(sysm)
    for k in ("notif", "result"):
        assert sorted(rtl[k]) == sorted(pys[k]) and len(pys[k]) == 48, k
        d = [rtl[k][tx] - pys[k][tx] for tx in pys[k]]
        print(f"{k}: RTL - pysim in [{min(d)}, {max(d)}], mean {sum(d) / len(d):.2f} (xsim 2025.1)")
        assert max(abs(x) for x in d) <= 3, (k, d)
        assert abs(sum(d) / len(d)) <= 0.5, (k, d)
    v = run / "xsi_run" / "vectors"
    last = {n: int(np.fromfile(v / n / "cycles.bin", dtype="<u8")[-1]) for n in WANT_LAST}
    assert last == WANT_LAST
