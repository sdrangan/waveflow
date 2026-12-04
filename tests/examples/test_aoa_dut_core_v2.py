"""The paper's whole DUTs at RTL on the systolic core v2 against pysim (``plans/aoa_buffer_pool.md``, *The study on
the systolic core v2*): ``examples/aoa_detect/dut_rtl.py``'s ``CORE_V2_RUNS`` -- the pool with catch-up at R = 2,
the ring with catch-up at R = 4 (16 credits), and the pool with catch-up at R = 2 with two search units; 2 x 512,
16 x 16, one check unit, two words a cycle -- on 1,000 blocks of ``siteg`` (full load), seed 1, through the system
flow (Vitis HLS / Vivado / xsim 2025.1, ``xczu48dr`` at 4 ns), against the study's pysim at the RTL's pacing
(``dut_rtl.model``; the search unit timed on the core v2's RTL array, ``units.ENGINE_FED_CYCLES``).

What is exact is gated: every count, the decisions (as a set), the miss and false-alarm rates (so the block
error) and the block delay's median.  The p99 is pinned as measured, within 10 cycles of pysim's.  The per-job
cycles are not gated: as on the HLS core (*At RTL: the paper's two designs*), the notifications run up to 13
cycles sooner at RTL over bursts of messages and the answers of reads overlapping another reader's part by up
to 56 cycles, not all explained (the bar and its classes: ``tests/examples/_dut_bar.py``).

Each run builds through ``compare`` when its root is stale: about half an hour each from an empty root, xsim
1,230 to 1,640 s of it (2,125,060 cycles), so the file takes about 1.5 hours.  Run:
``pytest tests/examples/test_aoa_dut_core_v2.py -m xsi``.
"""
from __future__ import annotations

import pytest

from examples.aoa_detect import dut_rtl as D
from tests.examples import _dut_bar as B

RUNS = list(D.CORE_V2_RUNS)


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


#: The RTL's block delay p99 (cycles from a block's last word to its answer's commit, against the golden), xsim
#: 2025.1, recorded 2026-12-03 on the core v2; pysim's 6,567.00, 6,610.26 and 4,712.04.  Re-recorded the same day
#: with the capture's registered energy tree (``plans/aoa_buffer_pool.md``, *The capture's word energy at 4 ns*):
#: every notification a cycle later, pysim's p99 +1.00 in all three, the RTL's 6,569.76 -> 6,573.0, 6,613.0 (as
#: was) and 4,701.8 -> 4,706.2.
WANT_P99 = {"poolcu_2b_a16_1s1c_r2_s1_b1000": 6573.0, "ringcu_2b_a16_1s1c_r4_c16_s1_b1000": 6613.0,
            "poolcu_2b_a16_2s1c_r2_s1_b1000": 4706.2}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=_id)
def test_the_per_block_metric_is_pysims(measured, run):
    """The rates exactly pysim's, the median too; the p99 within 10 cycles of pysim's, pinned."""
    m = measured[run.name]
    B.check_rates(m)
    r, p = m["block"]["rtl"]["golden"], m["block"]["pysim"]["golden"]
    assert abs(r["delay_p99"] - p["delay_p99"]) <= 10.0
    assert round(r["delay_p99"], 2) == WANT_P99[run.name]
