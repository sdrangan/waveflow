"""cov_nomp: the job stream and the golden non-coherent Newtonized OMP on it (floating point, a few slots)."""
import numpy as np
import pytest

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl


@pytest.fixture(scope="module")
def jobs():
    cfg = wl.NrConfig()
    _, slots, jobs = wl.generate(cfg, n_slots=8, seed=3)
    return cfg, slots, jobs


def test_jobs_are_the_unused_subbands(jobs):
    cfg, slots, js = jobs
    for j in js:
        r0, r1 = j.sb * cfg.sb_rbs, (j.sb + 1) * cfg.sb_rbs
        assert not slots[j.slot].own_used[r0:r1].any()
    for sl in slots:
        free = [b for b in range(wl.N_RB // cfg.sb_rbs)
                if not sl.own_used[b * cfg.sb_rbs:(b + 1) * cfg.sb_rbs].any()]
        assert sorted(j.sb for j in js if j.slot == sl.k) == free


def test_truth_is_the_covariance_of_the_data(jobs):
    # the mean of R over the jobs approaches the mean of Q (R is unbiased for Q)
    _, _, js = jobs
    R = np.mean([j.R for j in js], axis=0)
    Q = np.mean([j.Q for j in js], axis=0)
    assert np.linalg.norm(R - Q) / np.linalg.norm(Q) < 0.05


def test_golden_quality(jobs):
    cfg, _, js = jobs
    L = cfg.sb_rbs * wl.SC * wl.SYM
    est = g.Nomp()
    grid = g.Nomp(g.Params(newton_max=0, refine_rounds=0, refine_newton=0))
    nil = d = dg = 0.0
    empty = spurious = 0
    for j in js:
        nil += g.log_eig_dist(j.Q, np.eye(g.N))[0]
        r = est.run(j.R, L)
        d += g.log_eig_dist(j.Q, r.Q())[0]
        dg += g.log_eig_dist(j.Q, grid.run(j.R, L).Q())[0]
        if np.allclose(j.Q, np.eye(g.N)):            # nothing to find: rarely anything reported
            empty += 1
            spurious += r.work.directions > 0
        assert r.work.directions <= est.prm.k_max
    assert d / nil < 0.1                             # Denver, 1-RB jobs: about 0.065
    assert dg / nil > 3 * d / nil                    # Newton is worth most of it
    assert empty > 0 and spurious <= max(2, 0.03 * empty)   # P_FA = 0.01 a job


def test_persistent_interferers_leave_the_rest_unchanged(jobs):
    # the masts draw from their own stream: the neighbour UEs' schedules and the jobs' noise are as before,
    # and a job's truth gains exactly the masts on over its RB
    cfg, slots, js = jobs
    cfg_p = wl.NrConfig(n_persist=3, persist_on_slots=1e9, persist_off_slots=1.0)    # always on
    ues, slots_p, js_p = wl.generate(cfg_p, n_slots=8, seed=3)
    masts = [i for i, u in enumerate(ues) if u.cell == -1]
    assert len(masts) == 3
    assert [s.alloc for s in slots_p] == [s.alloc for s in slots]
    assert all(set(s.pers) == set(masts) for s in slots_p)
    assert len(js_p) == len(js)
    more = [np.trace(jp.Q - j.Q).real for j, jp in zip(js, js_p)]
    assert min(more) >= -1e-9
    on = [any(i in masts for i in jp.ues) for jp in js_p]
    assert any(on) and all(m > 0 for m, o in zip(more, on) if o)
