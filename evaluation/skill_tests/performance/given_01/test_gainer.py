"""The gain block in pysim: each stage alone in its harness, then the composite, against the golden."""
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
