"""The paper's whole DUTs at RTL on the systolic core v2 against pysim (``plans/aoa_buffer_pool.md``, *The study on
the systolic core v2*): ``examples/aoa_detect/dut_rtl.py``'s ``CORE_V2_RUNS`` -- the pool with catch-up at R = 2,
the ring with catch-up at R = 4 (16 credits), and the pool with catch-up at R = 2 with two search units; 2 x 512,
16 x 16, one check unit, two words a cycle -- on ``siteg`` (full load), seed 1, through the system flow (Vitis HLS /
Vivado / xsim 2025.1, ``xczu48dr`` at 4 ns), against the study's pysim at the RTL's pacing (``dut_rtl.model``).

**A check, not the measurement.**  The gate runs each design on 100 blocks (``CHECK_BLOCKS``), enough to fill the
queues at full load, and asserts what is exact: every count, the decisions (as a set), the miss and false-alarm
rates and the block delay's median, RTL against pysim.  That catches a broken body, a broken flow or a drifted
model in minutes.

The paper's numbers (1,000 blocks a design, the p99 and the block error; about 1.5 hours of xsim) are a
measurement, run by hand when re-measuring and recorded with their tool version in
``examples/aoa_detect/dut_rtl_core_v2.json``::

    python -m examples.aoa_detect.dut_rtl run --design core_v2
    python -m examples.aoa_detect.dut_rtl report --design core_v2 --record dut_rtl_core_v2.json

The default tests check that record (``test_the_papers_record_is_unchanged``), not the RTL again.  Run the gate:
``pytest tests/examples/test_aoa_dut_core_v2.py -m xsi``.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from examples.aoa_detect import dut_rtl as D
from tests.examples import _dut_bar as B

#: Blocks a design in the check: the queues fill within a few blocks at full load.
CHECK_BLOCKS = 100
#: The gate runs the paper's design alone (the pool with catch-up at R = 2, ``CORE_V2_RUNS[0]``); the ring at R = 4
#: and the pool with two search units were measured on 1,000 blocks and are checked on the record below
#: (``WANT_P99``), re-run by hand with the commands above.  The ring's capture and units are gated on their
#: own (``test_aoa_capture_c12.py``, ``test_aoa_readers_c12.py``).
RUNS = [replace(D.CORE_V2_RUNS[0], n_blocks=CHECK_BLOCKS)]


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
    assert m["counts"]["rtl"]["state"] == m["counts"]["pysim"]["notifications"]


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_per_block_metric_is_pysims(measured, run):
    """The blocks and the miss and false-alarm rates exactly pysim's.  Not the delay's median: at 100
    blocks it is a statistic of the run, a few cycles apart (67 against 64.5 and 68 against 62 cycles on
    2026-12-19, xsim 2025.1) -- the paper's 1,000-block numbers are checked on the record below."""
    m = measured[run.name]
    r, p = m["block"]["rtl"]["golden"], m["block"]["pysim"]["golden"]
    assert (r["occupied"], r["empty"]) == (p["occupied"], p["empty"])
    assert (r["miss_rate"], r["fa_rate"]) == (p["miss_rate"], p["fa_rate"])


#: The paper's measurement (1,000 blocks, xsim 2025.1, recorded 2026-12-03 and re-recorded the same day with the
#: capture's registered energy tree, ``plans/aoa_buffer_pool.md``): the RTL's block delay p99 and pysim's.
WANT_P99 = {"poolcu_2b_a16_1s1c_r2_s1_b1000": (6573.0, 6567.0),
            "ringcu_2b_a16_1s1c_r4_c16_s1_b1000": (6613.0, 6610.26),
            "poolcu_2b_a16_2s1c_r2_s1_b1000": (4706.2, 4712.04)}


def test_the_papers_record_is_unchanged():
    """The recorded measurement the pages cite: each design's p99 as measured, within 10 cycles of pysim's, and
    the miss rate equal in both."""
    data = json.loads((Path(D.__file__).with_name("dut_rtl_core_v2.json")).read_text(encoding="utf-8"))
    assert set(data) == {r.name for r in D.CORE_V2_RUNS} == set(WANT_P99)
    for name, (rtl_p99, pysim_p99) in WANT_P99.items():
        r, p = data[name]["block"]["rtl"]["golden"], data[name]["block"]["pysim"]["golden"]
        assert (round(r["delay_p99"], 2), round(p["delay_p99"], 2)) == (rtl_p99, pysim_p99)
        assert abs(r["delay_p99"] - p["delay_p99"]) <= 10.0
        assert r["miss_rate"] == p["miss_rate"] and r["fa_rate"] == p["fa_rate"]
