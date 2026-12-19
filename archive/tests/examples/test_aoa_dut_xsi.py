"""The emitter example's whole DUT at RTL against pysim (``plans/aoa_devices_rtl.md``, Part E).

``examples/aoa_detect/dut_system.py`` through the system flow (``dut_build``): the front end, the
controller and its pools, the vector units and the systolic stand-ins on the crossbar, every device
csynth'd by Vitis HLS 2025.1 for ``xczu48dr`` at 4 ns, xsim 2025.1.

* **scripted** (the recommended design): 24 blocks of seed 5 at 20,000 cycles -- the result messages the
  golden's decisions, at RTL and in pysim (``AoaSystem``), and ``compare`` clean word for word;
* **block rate**, five designs (``dut_system.DESIGNS``: the recommended, without catch-up, four banks
  behind the one front, pools of one, four systolic units): 200 blocks of ``timing_workload(seed=1)``
  at 2,083 cycles -- RTL against pysim, each: the same result messages (as a set: two close together
  may leave in either order, the shared front's, so ``compare`` leaves the result sink to this check),
  each one's decision time within its design's bound of the model's (:func:`bound`), the capture's
  counters (read back over the bus) equal;
* **the ranking**: the five designs ordered by p99 and by the detections missed against the golden, in
  each backend -- the same order (``dut_designs``);
* each run's last result pinned.

Two cases are expected to fail, strictly, each recorded in ``plans/aoa_devices_rtl.md`` (Part E):
design 3, four 128-bit banks behind the one front, where pysim's front runs a few percent light under
the heaviest contention (321 notifications at RTL, 314 in pysim: the counters and the results differ);
and design 4's bound, where 3 of 306 results exceed it unexplained after two hypotheses.

Run: ``pytest tests/examples/test_aoa_dut_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import dut_build as db
from examples.aoa_detect.dut_system import (DESIGNS, counters_of, decision_times, decisions, dut_system,
                                            model, results_of, top)

RATE_RUNS = [r for r in db.RUNS if r[0] == "rate"]


@pytest.fixture(scope="module")
def runs():
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out, failed = {}, {}
    for nb in sorted({db.banks(d) for _n, d in db.RUNS}):
        dag, prefixes = db.build_dag([r for r in db.RUNS if db.banks(r[1]) == nb])
        for run, p in prefixes.items():
            res = dag.run(BuildConfig(root_dir=db.root(nb), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if any(not k.endswith("compare") for k in bad):
                pytest.fail(f"{p}: {bad}")             # a build or a run that did not complete
            out[run] = db.work_of(*run)
            if bad:
                failed[run] = bad                       # compare's verdict: the run's own gate reads it
    out["_failed"] = failed
    return out


#: The cases expected to fail (strictly): see the module docstring.
DESIGN_3 = pytest.mark.xfail(strict=True, reason="four 128-bit banks behind one front: pysim's front runs "
                             "light under the heaviest contention (321 notifications at RTL, 314 in pysim)")
DESIGN_4_BOUND = pytest.mark.xfail(strict=True, reason="pools of one: 3 of 306 results exceed (2 - 1) bursts "
                                   "(31, 31, 28 cycles), unexplained after two hypotheses")


def _cases(runs_list, marks):
    return [pytest.param(r, marks=marks[r], id=top(*r)) if r in marks else pytest.param(r, id=top(*r))
            for r in runs_list]


def _bursts(work, name):
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(work / "xsi_run" / "vectors" / name))


def _cycles(work, name):
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


def _id(run):
    return top(*run)


@pytest.mark.xsi
@pytest.mark.parametrize("run", _cases(db.RUNS, {("rate", 3): DESIGN_3}))
def test_compare_is_clean(runs, run):
    assert run not in runs["_failed"], runs["_failed"].get(run)
    cmp = json.loads((runs[run] / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]


@pytest.mark.xsi
def test_scripted_the_results_are_the_goldens(runs):
    from examples.aoa_detect.dut_system import scenario
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    sc = scenario("scripted")
    g = AoaGolden(GoldenConfig())
    g.run(sc.blocks)
    want = sorted((d.block, d.channel, d.kind, d.ell) for d in g.decisions)
    msgs = results_of(_bursts(runs[("scripted", 1)], "res"))
    assert len(msgs) == len(want) > 30
    assert sorted(decisions(msgs)) == want
    assert sorted(model("scripted").decisions()) == want


#: A burst through the shared front: 16 beats in about 19 cycles (the full-rate window, xsim 2025.1).
BURST = 19


def bound(design: int) -> int:
    """The block-rate gate's bound on each result's decision time, RTL against the model, in cycles.  The
    blocks' own models hold within a few cycles (through the calibrated vector unit the departures sit at
    +1 at the median); what spreads the rest is the shared front's order -- when the units read the ring
    at once, the AMD crossbar and pysim's front serve their bursts in different orders, and a reader
    finishes up to a burst a waiting reader earlier or later: (readers - 1) bursts."""
    _nb, ns, nc, _cu = DESIGNS[design]
    return (ns + nc - 1) * BURST


@pytest.mark.xsi
@pytest.mark.parametrize("run", _cases(RATE_RUNS, {("rate", 3): DESIGN_3, ("rate", 4): DESIGN_4_BOUND}))
def test_rate_rtl_against_pysim(runs, run):
    """The same result messages; each decision time within the design's bound; the counters equal."""
    name, design = run
    work = runs[run]
    sysm = dut_system(name, design=design)
    msgs = results_of(_bursts(work, "res"))
    rtl = decision_times(msgs, _cycles(work, "res"), _cycles(work, "samp_acc"), sysm)
    m = model(name, design)
    pys = {(int(r.block), int(r.channel), int(r.kind)): float(x)
           for (r, _), x in zip(m.results, m.decision_times())}
    assert sorted(decisions(msgs)) == sorted(m.decisions()) and len(msgs) > 200
    d = np.array([rtl[k] - pys[k] for k in sorted(pys)])
    q = np.percentile(np.abs(d), [50, 90, 99, 100])
    print(f"{_id(run)}: {len(d)} results; |RTL - pysim| median {q[0]:.0f}, p90 {q[1]:.0f}, p99 {q[2]:.0f}, "
          f"max {q[3]:.0f} of {bound(design)}; mean {d.mean():.1f} cycles (xsim 2025.1)")
    assert np.abs(d).max() <= bound(design), sorted(d)[:5] + sorted(d)[-5:]
    c = counters_of(_bursts(work, "out"), sysm.kernel.bank_bits)
    assert (c["blocks"], c["notified"], c["dropped"]) == (
        int(m.cap.counts["blocks"]), int(m.cap.counts["notified"]), int(m.cap.counts["dropped"]))


@pytest.mark.xsi
def test_the_five_designs_rank_alike(runs):
    """The plan's question: pysim orders the designs as the RTL does -- by p99 and by the detections
    missed against the golden, the same order in both backends (Spearman 1)."""
    from examples.aoa_detect.dut_designs import measure, spearman

    rows = [measure(d) for _n, d in RATE_RUNS]
    for key in ("p99", "timing_misses"):
        a, b = [r["rtl"][key] for r in rows], [r["pysim"][key] for r in rows]
        print(f"by {key}: RTL {a}, pysim {b} (xsim 2025.1)")
        assert spearman(a, b) > 0.999, (key, a, b)


#: Each run's last result message, xsim 2025.1 (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), recorded
#: 2026-11-29: ``(results, the last one's cycle)``.  Exact: a cycle that moves is a behaviour change.
WANT_LAST = {("scripted", 1): (37, 463735), ("rate", 1): (306, 418863), ("rate", 2): (306, 418860),
             ("rate", 3): (264, 421832), ("rate", 4): (306, 419155), ("rate", 5): (306, 418863)}


@pytest.mark.xsi
@pytest.mark.parametrize("run", db.RUNS, ids=_id)
def test_the_last_result_is_where_it_was(runs, run):
    cyc = _cycles(runs[run], "res")
    assert (len(cyc), int(cyc[-1])) == WANT_LAST[run]
