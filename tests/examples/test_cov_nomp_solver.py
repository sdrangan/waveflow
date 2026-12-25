"""The solver ring's timed pysim (examples/cov_nomp/solver.py): every job answered once, its model the
golden's exactly, and the timing plan's basic behaviour.  The timing is a plan (seeded, not measured)."""
import numpy as np
import pytest

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp import ring_sweep as rs
from examples.cov_nomp import solver as sv
from examples.cov_nomp.bench import workload as wl
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation


@pytest.fixture(scope="module")
def stim():
    cfg = wl.NrConfig(n_persist=3)
    _, _, jobs = wl.generate(cfg, n_slots=4, seed=1)
    return rs.uniform_jobs(jobs, 4, 16)


def _run(stim, **design):
    ring = sv.SolverRing(name="ring", sim=Simulation(), stim=[(t, h, R) for t, h, R, _s in stim], **design)
    sysm = harness(ring, workload="test")
    sysm.run()
    return sysm


def test_every_job_answered_once_with_the_goldens_model(stim):
    sysm = _run(stim, slots=4)
    dut = sysm.dut()
    log = dut.update.done_log
    assert sorted(tx for tx, *_ in log) == sorted(int(h.tx_id) for _t, h, _R, _s in stim)
    # one RESULT on m_out a job: the sink's bursts, each a Pass
    sink = sysm.stand_ins["m_out"]
    assert len(sink.words) == len(stim)
    assert all(w.shape[0] == sv.Pass.nwords_per_inst(sv.W_MSG) for w in sink.words)
    est = g.Nomp()
    by_tx = {int(h.tx_id): (h, R) for _t, h, R, _s in stim}
    ks = []
    for tx, _t, code, _np, _ns, (u, v, p) in log:
        h, R = by_tx[tx]
        r = est.run(np.asarray(R, np.complex64).astype(complex), int(h.l_eff))
        assert code == sv.Code.OK
        assert len(r.u) == len(u) and np.allclose(r.u, u) and np.allclose(r.v, v) and np.allclose(r.p, p)
        ks.append(len(u))
    assert max(ks) >= 2                                   # the run reaches refinement, not only detection
    assert len(dut.update.jobs) == 0 and dut.admit.admitted == len(stim) and not dut.admit.queue.items
    assert len(dut.admit.free) + len(dut.admit.s_crd.data_buffer.items) == 4     # every slot returned


def test_more_macs_are_faster_and_a_deadline_cuts_a_job_short(stim):
    slow = rs.run(stim, slots=4, newton_macs=4, detect_macs=4, update_macs=4)[0]
    fast = rs.run(stim, slots=4, newton_macs=16, detect_macs=16, update_macs=16)[0]
    assert fast[:, 1].max() < slow[:, 1].max()
    # a deadline 0.2 slots after release: the long jobs finish LATE, with fewer steps
    late = [(t, sv.JobHdr(tx_id=h.tx_id, l_eff=h.l_eff, k_max=h.k_max, niter=h.niter, refine=h.refine,
                          deadline=int(t) + 25000), R, s) for t, h, R, s in stim]
    sysm = _run(late, slots=4)
    codes = [code for _tx, _t, code, *_ in sysm.dut().update.done_log]
    assert sv.Code.LATE in codes and sv.Code.OK in codes
    assert len(codes) == len(stim)
