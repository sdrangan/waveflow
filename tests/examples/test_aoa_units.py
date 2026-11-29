"""The two units in pysim, alone on the ring over the crossbar (``docs/examples/aoa_detect/timing.md``,
step 2).

The gates: every result equals the golden's ``search`` / ``depart_stat``, bit for bit; one read alone
takes the measured time (the window's records, the crossbar's measured settings); two jobs on one bank
share its port and take about twice as long, on two banks they do not; a slot overwritten during a read
is reported late, never used.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.ring import RingLayout
from examples.aoa_detect.schemas import ArrivalJob, DepartureJob, ReadStatus
from examples.aoa_detect.units import CHECK_TAIL_CYCLES, TAIL_CYCLES, UnitBench, systolic_cycles
from examples.aoa_detect.workload import Emitter, Workload, WorkloadConfig

#: One channel's block read alone through the full-rate leaf: 1,233 cycles at RTL, 1,228 in pysim
#: (``timing.md``, xsim 2025.1), from the reader's command to the block's last word.
READ_ALONE = 1228


def _blocks(nb=8, seed=11):
    sc = [Emitter(channel=c, start=0, end=None, phi=-0.6 + 0.17 * c, eps=-0.04 - 0.01 * c,
                  snr_db=-6.0 + 3.0 * c) for c in range(8)]
    return list(Workload(WorkloadConfig(seed=seed), script=sc).blocks(nb))


def _cycles(k, i=0):
    """A unit's i-th job: (read cycles, total cycles), from the job taken."""
    _tx, t0, t_read, t_res = k.log[i]
    return (t_read - t0) * 250e6, (t_res - t0) * 250e6


@pytest.mark.parametrize("n_banks", [1, 4])
def test_results_equal_the_golden(n_banks):
    """Every channel of every slot, a search and a check each: the golden's numbers, bit for bit."""
    lay = RingLayout(n_banks=n_banks)
    g = AoaGolden(GoldenConfig())
    b = UnitBench(units=[("search", {}), ("check", {})], layout=lay, golden=g)
    blocks = _blocks()
    for n, re, im in blocks:
        b.fill(n, re, im)
    s_jobs, c_jobs, want_s, want_c = [], [], [], []
    tx = 0
    for n, re, im in blocks:
        for j in range(lay.C):
            p = g.search(re[j], im[j])
            ell = int(np.argmax(p / g.p_scale))
            want_s.append((tx, ell, int(p[ell])))
            s_jobs.append((0, ArrivalJob(tx_id=tx, channel=j, slot=n % lay.R, block=n)))
            want_c.append((tx, int(g.depart_stat(re[j], im[j], ell))))
            c_jobs.append((0, DepartureJob(tx_id=tx, channel=j, slot=n % lay.R, block=n, ell=ell)))
            tx += 1
    got = b.run([s_jobs, c_jobs], until_cycles=len(s_jobs) * 4000)
    assert [(int(r.tx_id), int(r.ell), int(r.p)) for r, _ in got[0]] == want_s
    assert [(int(r.tx_id), int(r.pb)) for r, _ in got[1]] == want_c
    assert all(r.status == ReadStatus.OK for u in got for r, _ in u)
    assert len({e for _, e, _ in want_s}) > 4            # the directions differ: not a constant


def test_one_read_alone_takes_the_measured_time():
    """A search alone: the read is the measured window's (pysim's 1,228 cycles), then the analytic
    computation; a check alone: the read, then the tail."""
    (n, re, im), = _blocks(nb=1)
    for kind, job, extra in (
            ("search", ArrivalJob(tx_id=1, channel=3, slot=0, block=0), systolic_cycles(16, 256, 256, 8)),
            ("check", DepartureJob(tx_id=1, channel=3, slot=0, block=0, ell=7), CHECK_TAIL_CYCLES)):
        b = UnitBench(units=[(kind, {})])
        b.fill(n, re, im)
        b.run([[(0, job)]])
        read, total = _cycles(b.k[0])
        assert abs(read - READ_ALONE) <= 6, (kind, read)
        assert read + extra <= total <= read + extra + 2, (kind, read, total)


def test_a_16x16_array_searches_faster():
    assert systolic_cycles(16, 256, 256, 8) == 1880
    assert systolic_cycles(16, 256, 256, 16) == 598
    (n, re, im), = _blocks(nb=1)
    b = UnitBench(units=[("search", {"A": 16})])
    b.fill(n, re, im)
    b.run([[(0, ArrivalJob(tx_id=1, channel=0, slot=0, block=0))]])
    read, total = _cycles(b.k[0])
    assert total - read == pytest.approx(598, abs=2)


@pytest.mark.parametrize("same_bank", [True, False])
def test_two_reads_on_one_bank_share_its_port(same_bank):
    """A search and a check started together: on one bank (channels 0 and 4) the port is shared burst
    by burst and each read takes about twice as long -- RTL measured 2,430 and 2,449 cycles for two
    readers of one window (``timing.md``); on two banks (channels 0 and 1) each takes the time alone.
    This is what a per-job timing model cannot see."""
    (n, re, im), = _blocks(nb=1)
    b = UnitBench(units=[("search", {}), ("check", {})])
    b.fill(n, re, im)
    other = 4 if same_bank else 1
    b.run([[(0, ArrivalJob(tx_id=1, channel=0, slot=0, block=0))],
           [(0, DepartureJob(tx_id=2, channel=other, slot=0, block=0, ell=3))]])
    reads = [_cycles(k)[0] for k in b.k]
    if same_bank:
        assert all(2380 <= r <= 2480 for r in reads), reads
    else:
        assert all(abs(r - READ_ALONE) <= 8 for r in reads), reads


def test_an_overwritten_slot_is_reported_late():
    """The writer starts block n + R in the slot while the unit reads block n: the header says n + R
    when the unit checks it, so the result is LATE; a slot left alone is OK."""
    blocks = _blocks(nb=1)
    (n, re, im), = blocks
    lay = RingLayout()
    b = UnitBench(units=[("search", {}), ("check", {})])
    b.fill(n, re, im)

    def overwrite():                       # the capture begins block n + R: its header first
        b.hdr.mem[lay.header_addr(0)] = lay.header_word(n + lay.R).reshape(b.hdr.mem[0].shape)

    got = b.run([[(0, ArrivalJob(tx_id=1, channel=0, slot=0, block=0))],
                 [(3000, DepartureJob(tx_id=2, channel=1, slot=0, block=0, ell=3))]],
                events=[(600, overwrite)])
    assert got[0][0][0].status == ReadStatus.LATE           # overwritten during its read
    assert got[1][0][0].status == ReadStatus.LATE           # and every later read of the slot
    b2 = UnitBench(units=[("search", {})])
    b2.fill(n, re, im)
    assert b2.run([[(0, ArrivalJob(tx_id=1, channel=0, slot=0, block=0))]])[0][0][0].status \
        == ReadStatus.OK


@pytest.mark.parametrize("same_bank", [True, False])
def test_four_reads(same_bank):
    """Four units at once: on one bank the reads end at about 4,820 to 4,880 cycles (RTL measured 4,824
    to 4,881 for four readers of one window, ``timing.md``); on four banks each read takes the time
    alone, and only the one header memory is shared (a few cycles)."""
    (n, re, im), = _blocks(nb=1)
    b = UnitBench(units=[("search", {})] * 2 + [("check", {})] * 2)
    b.fill(n, re, im)
    chans = (0, 4, 0, 4) if same_bank else (0, 1, 2, 3)
    b.run([[(0, ArrivalJob(tx_id=u, channel=chans[u], slot=0, block=0))] for u in (0, 1)]
          + [[(0, DepartureJob(tx_id=u, channel=chans[u], slot=0, block=0, ell=3))] for u in (2, 3)])
    reads = [_cycles(k)[0] for k in b.k]
    if same_bank:
        assert all(4790 <= r <= 4910 for r in reads), reads
    else:
        assert all(abs(r - READ_ALONE) <= 8 for r in reads), reads
        assert all(_cycles(k)[1] - _cycles(k)[0] <= CHECK_TAIL_CYCLES + 16 for k in b.k[2:])


def test_the_lane_rule():
    """A tile drains its A x A outputs `lanes` a cycle (SystolicEngine's period rule): with lanes = A it
    never binds; a 16 x 16 array at 8 lanes takes 32 cycles a scan tile."""
    assert systolic_cycles(16, 256, 256, 8, lanes=8) == systolic_cycles(16, 256, 256, 8) == 1880
    assert systolic_cycles(16, 256, 256, 8, lanes=4) == 1880                   # max(16, 16, 4)
    assert systolic_cycles(16, 256, 256, 16, lanes=8) == 289 + 16 * 32 + 33 + TAIL_CYCLES
