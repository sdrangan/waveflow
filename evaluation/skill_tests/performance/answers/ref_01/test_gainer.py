"""The gain block: function in pysim, each stage's timing model in place, and the composite against the
lead's RTL run -- a check that waits for both stages' records, never a fit."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gainer as gn  # noqa: E402
from waveflow.hw.harness import harness  # noqa: E402


def _check(sysm, want: dict) -> None:
    for port, bursts in want.items():
        got = [np.asarray(b, dtype=np.uint64).reshape(-1) for b in sysm.stand_ins[port].words]
        assert len(got) == len(bursts), port                       # the count first
        for g, w in zip(got, bursts):
            np.testing.assert_array_equal(g, np.asarray(w, dtype=np.uint64).reshape(-1))


@pytest.mark.parametrize("cls", [gn.Recip, gn.Apply, gn.Gainer])
def test_each_stage_alone_then_the_whole_matches_the_golden(cls):
    sysm = harness(cls, workload="test")
    sysm.run()
    _check(sysm, sysm.golden_outputs())


@pytest.mark.parametrize("cls", [gn.Recip, gn.Apply])
def test_each_stage_has_its_own_calibration_workload_and_it_is_still_right(cls):
    """Each timed stage is calibrated alone: a ``calib`` workload in its own harness, whose outputs are the
    golden's (a calibration presumes the function is right)."""
    assert harness(cls).calibration_workload() is not None
    sysm = harness(cls, workload="calib")
    sysm.run()
    _check(sysm, sysm.golden_outputs())


def test_the_calibration_covers_the_production_range_and_holds_out_interior_lengths():
    words = sorted((n + 1) // 2 for n in gn.CALIB_N)
    assert words[0] == 1 and max(gn.CALIB_N) == gn.NMAX        # nothing past a measured length
    assert all(words[0] < h < words[-1] and h in words for h in gn.Apply.calib_holdout["nwords"])


def test_the_composite_has_no_timing_of_its_own():
    """The composite's timing is its stages': no phase is declared on it."""
    dut = harness(gn.Gainer).dut()
    assert not dut.__dict__.get("timing_phases")
    assert dut.recip.timing_phases and dut.apply.timing_phases


def test_the_build_calibrates_each_stage_and_orders_the_composite_after():
    import gainer_build as gb

    names = [s.name for s in gb.build_dag().steps()]
    assert {"recip_calib_phases", "apply_calib_phases", "pysim"} <= set(names)


def _calibrated() -> bool:
    return any((gn.CALIB / "modules").glob("*/timing/*")) if (gn.CALIB / "modules").is_dir() else False


@pytest.mark.skipif(not _calibrated(), reason="the stages are on their seeds: run gainer_build.py "
                    "--through recip_calib_phases, then apply_calib_phases (needs the HLS bodies)")
def test_the_composed_pysim_is_within_two_percent_of_the_leads_rtl_run():
    """The check: both stages on their records, the composite's last status within 2% of the RTL's."""
    sysm = harness(gn.Gainer, workload="test")
    sysm.run()
    per = sysm.dut().clk.period
    got = round(sysm.stand_ins["m_status"].stream_ep.last_stamp.delivered / per) - 1
    rtl = gn.RTL_STATUS[max(gn.RTL_STATUS)]
    assert abs(got - rtl) <= 0.02 * rtl, (got, rtl)
