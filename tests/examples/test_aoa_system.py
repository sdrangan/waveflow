"""The controller with the pools, in the whole DUT in pysim (``docs/examples/aoa_detect/timing.md``, step 3).

The gates: with the blocks paced slowly enough that every job is answered within its block (nothing
late, nothing dropped), the result messages are exactly the golden's decisions, through a pool of one
(wired straight) and of two (a ``StreamDispatch`` and a ``StreamArbiter``, timed at 128 bits); at the
real block rate every notification is still answered exactly once, the units' numbers are still the
golden's, and the decision time has a tail the job time alone does not show.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.schemas import Kind
from examples.aoa_detect.system import AoaSystem
from examples.aoa_detect.workload import Workload, WorkloadConfig, timing_workload

#: A search's decision time with nothing else running: its block's end, the controller, the unit
#: (read 1,228, compute 1,880), the arbiter and the controller again (``timing.md``).
ALONE = 3144


def _answered_once(s: AoaSystem) -> None:
    """(The capture reads its answers at a block's end, so the last blocks' answers may still be on
    their way to it when the run stops: counted where they leave.)"""
    c = s.ctl.counts
    assert s.ctl.pend == {}                                  # every job's result came back
    assert c["searches"] + c["checks"] == c["answered"] == s.cap.counts["notified"]


@pytest.mark.parametrize("n_search,n_check", [(1, 1), (2, 2)])
def test_slow_blocks_give_the_goldens_decisions(n_search, n_check):
    blocks = list(Workload(WorkloadConfig(seed=5)).blocks(40))
    g = AoaGolden(GoldenConfig())
    g.run(blocks)
    s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=n_search, n_check=n_check)
    s.run(blocks, block_cycles=20000)
    want = sorted((d.block, d.channel, d.kind, d.ell) for d in g.decisions)
    assert sorted(s.decisions()) == want and len(want) > 30
    assert s.ctl.counts["late"] == 0 and s.cap.counts["dropped"] == 0
    _answered_once(s)
    # the jobs were the golden's jobs
    assert s.ctl.counts["searches"] + s.ctl.counts["checks"] == len(g.jobs)
    # alone, a search's decision takes ALONE cycles; a check's its read and tail
    arr = [t for (m, _), t in zip(s.results, s.decision_times()) if m.kind == Kind.ARRIVAL]
    assert min(arr) == pytest.approx(ALONE, abs=12)


@pytest.fixture(scope="module")
def timing_runs():
    blocks = list(Workload(timing_workload()).blocks(300))
    g = AoaGolden(GoldenConfig())
    g.run(blocks)
    runs = {}
    for pools in ((1, 1), (4, 2)):
        s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=pools[0], n_check=pools[1])
        runs[pools] = s.run(blocks, tail_blocks=40)
    return g, runs


def test_at_the_block_rate_every_notification_is_answered(timing_runs):
    g, runs = timing_runs
    best = {(d.block, d.channel): d.ell for d in g.decisions if d.kind == "arrival"}
    for s in runs.values():
        _answered_once(s)
        # a search the golden also made on that block found the golden's direction
        same = [(b, c, ell) for b, c, k, ell in s.decisions() if k == "arrival" and (b, c) in best]
        assert len(same) > 50 and all(best[(b, c)] == ell for b, c, ell in same)


def test_the_decision_time_has_a_tail(timing_runs):
    """With one unit a pool, the queue at the units makes the decision time several times a job's time
    in its tail, and some reads come late; with four systolic and two vector units, none are late, and
    the tail still exceeds the job time by the bank and pool contention."""
    _g, runs = timing_runs

    def arrival_times(s):
        return np.array([t for (m, _), t in zip(s.results, s.decision_times()) if m.kind == Kind.ARRIVAL])

    one, four = arrival_times(runs[(1, 1)]), arrival_times(runs[(4, 2)])
    assert runs[(1, 1)].ctl.counts["late"] > 0
    assert np.percentile(one, 90) > 3 * ALONE
    assert runs[(4, 2)].ctl.counts["late"] == 0
    assert np.median(four) == pytest.approx(ALONE, rel=0.02)
    assert 1.2 * ALONE < np.percentile(four, 90) < 2 * ALONE
