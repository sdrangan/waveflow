"""Step 4: the whole design scored against the truth, and the proxies (``docs/examples/aoa_detect/results.md``).

On a short run of the timing workload: the timing loss is the channel's blind time -- a 512-bit ring in
one bank with a 16 x 16 array loses fewer emitters than four 128-bit banks with an 8 x 8 array -- and
where the memory is the bottleneck, pysim's decision-time tail is longer than the proxies' that leave
it out.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect.study import queue_waits, run_point, summary
from examples.aoa_detect.workload import Workload, timing_workload

NB = 300


@pytest.fixture(scope="module")
def workload():
    w = Workload(timing_workload(seed=1))
    blocks = list(w.blocks(NB))
    return blocks, w.finish()


def test_queue_waits():
    assert list(queue_waits(np.array([0.0, 0.0, 0.0]), 2, 10.0)) == [0.0, 0.0, 10.0]
    assert list(queue_waits(np.array([0.0, 20.0]), 1, 10.0)) == [0.0, 0.0]


def test_the_loss_is_blind_time_and_the_proxies_miss_it(workload):
    blocks, truth = workload
    base = run_point(2, 1, A=8, blocks=blocks, truth=truth)
    best = run_point(2, 2, A=16, blocks=blocks, truth=truth, n_banks=1)
    for p in (base, best):
        s = summary(p)
        assert s["false_alarms"] == 0 and s["late"] == 0 and s["dropped"] == 0
        assert s["emitters"] > 200
        t = s["search_time_med_p90_p99_max"]
        assert t["pysim"][1] > t["alone"][1] and t["trace"][1] >= t["alone"][1]
    t = summary(best)["search_time_med_p90_p99_max"]
    assert t["pysim"][1] > 1.3 * t["trace"][1]      # the one port: a tail no queue at the units has
    assert base.timing_misses > 0
    assert best.timing_misses < base.timing_misses / 2
    assert summary(best)["search_time_med_p90_p99_max"]["alone"][0] < 1000      # a search alone
