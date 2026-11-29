"""The emitter example's whole DUT at RTL against pysim (``plans/aoa_devices_rtl.md``, Part E).

``examples/aoa_detect/dut_system.py`` through the system flow (``dut_build``): the front end, the
controller and its pools, two vector units and two systolic stand-ins on the crossbar, every device
csynth'd by Vitis HLS 2025.1 for ``xczu48dr`` at 4 ns, xsim 2025.1.

* **scripted**: 24 blocks of seed 5 at 20,000 cycles -- the result messages the golden's decisions, at
  RTL and in pysim (``AoaSystem``), and ``compare`` clean;
* **block rate**: 200 blocks of ``timing_workload(seed=1)`` at 2,083 cycles -- RTL against pysim: the
  same result messages (as a set: two close together may leave in either order, the shared front's,
  so ``compare`` leaves the result sink to this check), each one's decision time within
  :data:`RATE_TOL` cycles of the model's; the capture's counters (blocks, notifications, drops; read back
  over the bus) equal;
* the run's last result pinned.

Run: ``pytest tests/examples/test_aoa_dut_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import dut_build as db
from examples.aoa_detect.dut_system import (counters_of, decision_times, decisions, dut_system, model,
                                            results_of)


@pytest.fixture(scope="module")
def runs():
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    dag, prefixes = db.build_dag()
    out = {}
    for n, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=db.root(), params={}), through=f"{p}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
        out[n] = db.work_of(n)
    return out


def _bursts(work, name):
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(work / "xsi_run" / "vectors" / name))


def _cycles(work, name):
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


@pytest.mark.xsi
@pytest.mark.parametrize("name", ["scripted", "rate"])
def test_compare_is_clean(runs, name):
    cmp = json.loads((runs[name] / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]


@pytest.mark.xsi
def test_scripted_the_results_are_the_goldens(runs):
    from examples.aoa_detect.dut_system import scenario
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    sc = scenario("scripted")
    g = AoaGolden(GoldenConfig())
    g.run(sc.blocks)
    want = sorted((d.block, d.channel, d.kind, d.ell) for d in g.decisions)
    msgs = results_of(_bursts(runs["scripted"], "res"))
    assert len(msgs) == len(want) > 30
    assert sorted(decisions(msgs)) == want
    assert sorted(model("scripted").decisions()) == want


#: The block-rate gate's bound on each result's decision time, RTL against the model, in cycles.  The
#: blocks' own models hold within a few cycles (the departures, through the calibrated vector unit, at
#: +1 at the median); what spreads the rest is the shared front's order -- when the four units read the
#: ring at once, the AMD crossbar and pysim's front serve their bursts in different orders, and a reader
#: finishes up to a burst (~19 cycles, the full-rate window at 512 bits) a waiting reader earlier or
#: later: (4 - 1) x 19.
RATE_TOL = 57


@pytest.mark.xsi
def test_rate_rtl_against_pysim(runs):
    """The same result messages; each decision time within RATE_TOL of the model's; the counters equal."""
    work = runs["rate"]
    sysm = dut_system("rate")
    msgs = results_of(_bursts(work, "res"))
    rtl = decision_times(msgs, _cycles(work, "res"), _cycles(work, "samp_acc"), sysm)
    m = model("rate")
    pys = {(int(r.block), int(r.channel), int(r.kind)): float(x)
           for (r, _), x in zip(m.results, m.decision_times())}
    assert sorted(decisions(msgs)) == sorted(m.decisions()) and len(msgs) > 200
    d = np.array([rtl[k] - pys[k] for k in sorted(pys)])
    q = np.percentile(np.abs(d), [50, 90, 99, 100])
    print(f"rate: {len(d)} results; |RTL - pysim| median {q[0]:.0f}, p90 {q[1]:.0f}, p99 {q[2]:.0f}, "
          f"max {q[3]:.0f}; RTL - pysim mean {d.mean():.1f} cycles (xsim 2025.1)")
    assert np.abs(d).max() <= RATE_TOL, sorted(d)[:5] + sorted(d)[-5:]
    c = counters_of(_bursts(work, "out"))
    assert (c["blocks"], c["notified"], c["dropped"]) == (
        int(m.cap.counts["blocks"]), int(m.cap.counts["notified"]), int(m.cap.counts["dropped"]))


#: Each scenario's last result message, xsim 2025.1 (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), recorded
#: 2026-11-29: ``(results, the last one's cycle)``.  Exact: a cycle that moves is a behaviour change.
WANT_LAST = {"scripted": (37, 463735), "rate": (306, 418863)}


@pytest.mark.xsi
@pytest.mark.parametrize("name", ["scripted", "rate"])
def test_the_last_result_is_where_it_was(runs, name):
    cyc = _cycles(runs[name], "res")
    assert (len(cyc), int(cyc[-1])) == WANT_LAST[name]
