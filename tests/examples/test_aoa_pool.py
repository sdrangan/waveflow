"""The buffer pool and the per-block metric (``plans/aoa_buffer_pool.md``), in pysim."""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect.dse.space import Design, designs, resources
from examples.aoa_detect.ring import PoolLayout
from examples.aoa_detect.score import BlockAnswers, score_blocks, stream_commit_cycles


@pytest.mark.parametrize("n_banks", [2, 4])
def test_the_pool_fills_the_rings_memories(n_banks):
    for R, bufs, held in ((2, 32, 20), (4, 64, 52), (8, 128, 116)):
        lay = PoolLayout(C=12, n_banks=n_banks, R=R, wpc=2)
        assert lay.n_bufs == bufs and lay.bufs_per_bank == bufs // n_banks and lay.held == held
        assert lay.mem_words == 1 << (R * lay.slot_words - 1).bit_length()     # the ring's, padded
        # every buffer of a channel's bank is a whole block, inside the bank
        for g in range(lay.n_bufs):
            j = g % n_banks
            assert 0 <= lay.chan_addr(g, j) <= lay.mem_words - lay.chan_words
        with pytest.raises(ValueError):
            lay.chan_addr(1, 0)                   # buffer 1 is in bank 1, channel 0 in bank 0


def test_the_pool_space_and_keys():
    ring, pool = designs("v4"), designs("v4_pool")
    assert len(ring) == 432 and len(pool) == 216
    assert all(d.store == "pool" and d.n_cred == 16 for d in pool)
    assert "store" not in ring[0].key and pool[0].key.endswith("store=pool")
    # equal memory at equal R: the same resources
    for d in pool[:12]:
        twin = Design(**{**d.__dict__, "store": "ring"})
        assert resources(d) == resources(twin)


def _answers(present, delays=None):
    p = np.array([present], dtype=bool)
    return BlockAnswers(present=p, sector=np.where(p, 0, -1), az=np.where(p, 0.0, np.nan),
                        stream_active=p.copy())


def test_the_users_example():
    """Truth [0,0,1,1,0,1,1], answers [0,0,0,1,1,1,1]: one miss, one false alarm, and the delays of the
    correctly present blocks are those of slots 3, 5 and 6."""
    ans = _answers([0, 0, 0, 1, 1, 1, 1])
    truth = np.array([[0, 0, 1, 1, 0, 1, 1]], dtype=bool)
    commit = np.array([[0.5, 0.9, 2.3, 1.9, 0.8, 1.2, 1.6]])
    s = score_blocks(ans, truth, commit=commit, n_sect=1)
    assert (s.occupied, s.empty, s.missed, s.false_alarms) == (4, 3, 1, 1)
    assert s.delay_cycles == [1.9, 1.2, 1.6]
    # a deadline of 1.7: slot 3 (1.9) is late, so a miss
    s = score_blocks(ans, truth, commit=commit, deadline=1.7, n_sect=1)
    assert (s.missed, s.late, s.delay_cycles) == (2, 1, [1.2, 1.6])


def test_a_frequency_commits_with_its_last_sector():
    ans = BlockAnswers(present=np.array([[True]]), sector=np.array([[0]]), az=np.array([[0.0]]),
                       stream_active=np.zeros((3, 1), dtype=bool))
    commit = np.array([[10.0], [500.0], [20.0]])             # three sectors, one frequency, one block
    s = score_blocks(ans, np.array([[True]]), commit=commit, n_sect=3)
    assert s.delay_cycles == [500.0]


def test_commit_times_from_the_job_log():
    """Stream 0: a job for block 2 answered at cycle 9,000 (block in at 2,000 a block, decided 50 after):
    blocks 2, 3 and 4 (decided at 6,050 and 8,050, before the answer) wait for it, block 5 does not."""
    block_in = {n: 2000.0 * n for n in range(8)}
    log = [[None, 0, 2, 4050.0, 9000.0, False]]
    c = stream_commit_cycles(log, block_in, 50.0, n_streams=2, n_blocks=8)
    assert list(c[0]) == [50, 50, 9000 - 4000, 9000 - 6000, 9000 - 8000, 50, 50, 50]
    assert set(c[1]) == {50.0}
    # a job never answered leaves its blocks uncommitted
    c = stream_commit_cycles([[None, 1, 6, 12050.0, None, False]], block_in, 50.0, 2, 8)
    assert np.isnan(c[1, 6]) and np.isnan(c[1, 7])


def test_the_pool_runs_and_conserves_its_buffers():
    """A short trace of the site through the pool and the ring, 4 slots' memory: the pool never reads
    late, never makes the sample path wait for its allocation, holds exactly its outstanding buffers,
    and here decides as the ring does (no late read or drop in either)."""
    from examples.aoa_detect.dse.oracle import WORKLOADS, golden_kw, system_kw, workload
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.system import AoaSystem

    wl, nb = "siteg_load0.25", 80
    blocks, _truth, _ref = workload(1, nb, wl)
    out = {}
    for store in ("ring", "pool"):
        kw = system_kw(Design(n_banks=2, A=16, n_search=1, n_check=1, R=4, n_cred=16, catch_up=False,
                              wpc=2, store=store), "pysim")
        s = AoaSystem(golden=AoaGolden(GoldenConfig(C=12, **golden_kw(wl))), **kw).run(blocks, tail_blocks=20)
        assert s.ctl.counts["late"] == 0 and s.cap.counts["dropped"] == 0
        assert s.ctl.counts["answered"] == s.cap.counts["notified"] > 0
        out[store] = s.decisions()
        if store == "pool":
            d = s.cap.decide
            assert s.cap.samples.alloc_late == 0
            _conserved(d)
    assert out["pool"] == out["ring"]


def _conserved(d):
    held = [int(g) for h in d.holds for _b, g in h]
    free = sum(len(f) for f in d.free)
    assert free + d.outstanding + len(held) + d.C == d.layout.n_bufs
    assert d.outstanding == 0
    assert sorted([*map(int, d.cur), *held, *(g for f in d.free for g in f)]) == list(range(d.layout.n_bufs))


def test_the_pools_catch_up_cuts_the_stale_blocks():
    """Pool catch-up (a pending channel's first crossing block held, checked when the answer makes it
    count): on a short trace of the site, a slow search unit at the smallest memory, it holds and
    notifies blocks, conserves its buffers, and leaves fewer empty blocks reported occupied (against the
    golden's per-block answers) than the pool without it."""
    from examples.aoa_detect.dse.oracle import WORKLOADS, golden_kw, system_kw, workload
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.score import block_answers
    from examples.aoa_detect.study import system_decisions
    from examples.aoa_detect.system import AoaSystem
    from examples.aoa_detect.workload import timing_workload

    wl, nb = "siteg_load0.25", 200
    blocks, _truth, _ref = workload(1, nb, wl)
    wcfg = timing_workload(seed=1, **WORKLOADS[wl])
    g = AoaGolden(GoldenConfig(C=12, **golden_kw(wl)))
    g.run(blocks)
    gp = block_answers(g.decisions, nb, wcfg).present
    fa = {}
    for cu in (False, True):
        kw = system_kw(Design(n_banks=2, A=8, n_search=1, n_check=1, R=2, n_cred=16, catch_up=cu,
                              wpc=2, store="pool"), "pysim")
        s = AoaSystem(golden=AoaGolden(GoldenConfig(C=12, **golden_kw(wl))), **kw).run(blocks, tail_blocks=30)
        d = s.cap.decide
        assert s.ctl.counts["late"] == 0 and s.cap.samples.alloc_late == 0
        assert s.ctl.counts["answered"] == s.cap.counts["notified"]
        if cu:
            assert d.pool_counts["caught_up"] > 0 and d.pool_counts["held"] >= d.pool_counts["caught_up"]
        _conserved(d)
        ans = block_answers(system_decisions(s), nb, wcfg)
        fa[cu] = int((ans.present & ~gp).sum())
    assert fa[True] < fa[False]


def test_a_caught_up_channel_holds_the_block_it_is_caught_up_at():
    """The pool's catch-up on a pulsing emitter (160 blocks of the site, seed 1, R = 2, 2 search units):
    a channel caught up at a block's end holds that block, which is after the new job's (traced in
    ``plans/aoa_buffer_pool.md``, *Why the pool with catch-up misses about 2%*). The golden's present blocks
    missed: 10 before the fix, 6 with it (no false alarm); a chain of two holds (``pool_holds = 2``, a pysim
    study) misses none and reports 3 empty blocks present -- the chain falls behind the toggling either way."""
    from examples.aoa_detect.dse.oracle import WORKLOADS, golden_kw, system_kw, workload
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.score import block_answers
    from examples.aoa_detect.study import system_decisions
    from examples.aoa_detect.system import AoaSystem
    from examples.aoa_detect.workload import timing_workload

    wl, nb = "siteg", 160
    blocks, _truth, _ref = workload(1, nb, wl)
    wcfg = timing_workload(seed=1, **WORKLOADS[wl])
    g = AoaGolden(GoldenConfig(C=12, **golden_kw(wl)))
    g.run(blocks)
    gp = block_answers(g.decisions, nb, wcfg).present
    kw = system_kw(Design(n_banks=2, A=16, n_search=2, n_check=1, R=2, n_cred=16, catch_up=True, wpc=2,
                          store="pool"), "pysim")
    for k, (miss, fa) in ((1, (6, 0)), (2, (0, 3))):
        s = AoaSystem(golden=AoaGolden(GoldenConfig(C=12, **golden_kw(wl))), pool_holds=k, **kw).run(
            blocks, tail_blocks=30)
        a = block_answers(system_decisions(s), nb, wcfg).present
        assert (int((gp & ~a).sum()), int((a & ~gp).sum())) == (miss, fa)
        d = s.cap.decide                  # every buffer accounted for (jobs may still be out at the end)
        held = sum(len(h) for h in d.holds)
        assert sum(len(f) for f in d.free) + d.outstanding + held + d.C == d.layout.n_bufs
        assert s.cap.counts["dropped"] == 0
