"""What a whole DUT at RTL is held to against pysim (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole
DUT* and *At RTL: the six designs*), shared by ``test_aoa_dut_pool.py`` and ``test_aoa_dut_six.py``.

The bar is Part D's (``plans/aoa_site_c12_rtl.md``): the counts and the per-block rates exact, each cycle within a
cycle or explained.  pysim is the study's model (``dut_rtl.model``, cache v7's) at the RTL's pacing; each job's
residual is RTL - pysim at the controller's take (a pool of several: where its result leaves its unit), read by
its class (``dut_rtl.job_classes``):

* a job alone, or queued behind its own kind: **pysim's front a few cycles a read ahead of the RTL's**
  (``docs/examples/aoa_detect/timing.md``; the units' own harness, a plain memory, is exact) -- the RTL answers
  -1 to +6 cycles after pysim;
* a job whose read overlapped another reader's: besides, **how the two readers were served** -- pysim's front
  and crossbar with two readers at once against the RTL's (Part D's design 4 parted under three): -18 to +6;
* notifications: never later at RTL, at most 5 cycles sooner (the controller's own cycles, Part B; four after an
  idle not explained, the record's open item).
"""
from __future__ import annotations

from collections import Counter

import pytest

from examples.aoa_detect import dut_rtl as D

#: Each class's residuals (cycles, RTL - pysim), the bounds its explanation sets (above).
CLASS_BOUNDS = {"alone": (-1, 6), "queued": (-1, 6), "overlap": (-18, 6), "queued+overlap": (-18, 6)}
NOTIF_BOUNDS = (-5, 0)


def measure_runs(runs) -> dict:
    """Each run's system flow through ``compare`` (built if stale), then :func:`dut_rtl.measure`."""
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for run in runs:
        dag, p = D.build_dag(run)
        res = dag.run(BuildConfig(root_dir=run.root, params={}), through=f"{p}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
        out[run.name] = D.measure(run)
    return out


def check_counts(m: dict) -> None:
    """Every notification and answer, each pool's jobs and results, the decisions (as a set), the capture's
    counters read back over the bus: RTL's equal pysim's."""
    r, p = m["counts"]["rtl"], m["counts"]["pysim"]
    assert r["notifications"] == p["notifications"] == r["notified"] == p["notified"]
    assert r["state"] == p["answered"]
    assert (r["search_jobs"], r["check_jobs"]) == (p["search_jobs"], p["check_jobs"])
    assert (r["search_results"], r["check_results"]) == (r["search_jobs"], r["check_jobs"])
    assert r["decisions"] == p["decisions"] and m["same_decisions"]
    assert (r["blocks"], r["dropped"]) == (p["blocks"], p["dropped"])


def check_rates(m: dict) -> None:
    """Against the golden's own per-block answers: the blocks, the miss and false-alarm rates (and so the block
    error) exactly pysim's; the block delay's median pysim's."""
    r, p = m["block"]["rtl"]["golden"], m["block"]["pysim"]["golden"]
    assert (r["occupied"], r["empty"]) == (p["occupied"], p["empty"])
    assert (r["miss_rate"], r["fa_rate"]) == (p["miss_rate"], p["fa_rate"])
    assert r["delay_median"] == p["delay_median"]


def residuals(m: dict) -> dict:
    """The notifications' residuals and the answers' by class (``{residual: count}``)."""
    return {"notif": dict(sorted(Counter(round(j[3]) for j in m["jobs"]).items())),
            **{k: {int(r): n for r, n in v.items()} for k, v in m["by_class"].items()}}


def check_bounds(m: dict) -> None:
    """Every residual inside the bounds its class's explanation sets."""
    lo, hi = NOTIF_BOUNDS
    notif = [j[3] for j in m["jobs"]]
    assert all(lo <= v <= hi for v in notif), sorted(notif)[:5]
    for k, hist in m["by_class"].items():
        lo, hi = CLASS_BOUNDS[k.split("/")[1]]
        bad = {r: n for r, n in hist.items() if not lo <= int(r) <= hi}
        assert not bad, (k, bad)
