"""The capture and power detector in pysim, alone (``docs/examples/aoa_detect/timing.md``, step 1).

The gates: its energies equal the golden's, bit for bit; the ring holds every sample and each slot's
header; with a controller that answers at once as the golden decides, its notifications are exactly the
golden's jobs; a channel waiting for an answer is not notified again; with no credit a notification is
dropped and counted, never waited for.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from examples.aoa_detect.capture import CaptureBench, CaptureKernel, CInt16
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.schemas import ChState, Kind, SlotHeader, Thresholds
from examples.aoa_detect.workload import Emitter, Workload, WorkloadConfig
from waveflow.hw.arrayutils import read_array

NB = 24


def _blocks(seed=5, nb=NB, **kw):
    return list(Workload(WorkloadConfig(seed=seed, **kw)).blocks(nb))


def _thresholds(g):
    return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))


def _golden_answer(g):
    """A controller that answers at once with the golden's decision for that block and channel."""
    decided = {(d.block, d.channel): d.kind for d in g.decisions}

    def answer(m):
        d = decided.get((int(m.block), int(m.channel)))
        if m.kind == Kind.ARRIVAL:
            return ChState.ACTIVE if d == "arrival" else ChState.ABSENT
        return ChState.ABSENT if d == "departure" else ChState.ACTIVE
    return answer


@pytest.mark.parametrize("ring", ["t2p", "window"])
@pytest.mark.parametrize("n_banks", [1, 2, 4])
def test_energies_ring_and_notifications_equal_the_golden(n_banks, ring):
    """``ring="window"``: the same kernel with its ring ports bound to BRAM windows' port B
    (``plans/bram_window_port_b.md``) -- the same binding, the same ring."""
    blocks = _blocks()
    g = AoaGolden(GoldenConfig())
    g.run(blocks)
    b = CaptureBench(kernel_kw={"n_banks": n_banks}, ring=ring).run(blocks, _thresholds(g),
                                                                     _golden_answer(g))
    k = b.k
    assert k.block == NB and len(b.counters) == NB
    # energies, bit for bit
    assert np.array_equal(np.array(k.energies), np.array([g.energy(re, im) for _, re, im in blocks]))
    # notifications: exactly the golden's jobs, in the same blocks
    want = sorted((n, j, {"search": Kind.ARRIVAL, "check": Kind.DEPARTURE}[t]) for n, j, t in g.jobs)
    got = sorted((n, j, kind) for n, j, kind, _ in b.notifications)
    assert got == want and len(got) > 5
    assert k.counts == {"blocks": NB, "notified": len(want), "dropped": 0}
    # the ring: the last R blocks, every channel's samples and every bank's header
    for n, re, im in blocks[-k.R:]:
        slot = n % k.R
        hdr = np.asarray(b.hdr.load(k.header_addr(slot)), dtype=np.uint64)
        assert int(SlotHeader().deserialize(hdr.reshape(1, -1), word_bw=k.bank_bits).block) == n
        for j in range(k.C):
            rows = b.banks[k.bank_of(j)].load_block(k.chan_addr(slot, j), k.chan_words)
            x = read_array(rows, elem_type=CInt16, word_bw=k.bank_bits, shape=k.B * k.n_rx).val
            assert np.array_equal(x["re"].reshape(k.B, k.n_rx), re[j])
            assert np.array_equal(x["im"].reshape(k.B, k.n_rx), im[j])


def test_a_pending_channel_is_not_notified_again():
    """An emitter on for many blocks, and a controller that never answers: one notification only."""
    sc = [Emitter(channel=2, start=1, end=None, phi=0.3, eps=-0.05, snr_db=10.0)]
    blocks = list(Workload(WorkloadConfig(seed=3), script=sc).blocks(10))
    g = AoaGolden(GoldenConfig())
    b = CaptureBench().run(blocks, _thresholds(g), lambda m: None)
    assert [(n, j) for n, j, _, _ in b.notifications] == [(1, 2)]
    assert b.k.counts["dropped"] == 0


def test_with_no_credit_a_notification_is_dropped_and_counted():
    """One credit, held: the first arrival takes it; every later one is dropped, never waited for."""
    sc = [Emitter(channel=c, start=1 + c, end=None, phi=0.1 * c, eps=-0.05, snr_db=10.0)
          for c in (0, 3, 5)]
    blocks = list(Workload(WorkloadConfig(seed=4), script=sc).blocks(10))
    g = AoaGolden(GoldenConfig())
    b = CaptureBench(kernel_kw={"n_cred": 1}).run(blocks, _thresholds(g), lambda m: None)
    assert [(n, j) for n, j, _, _ in b.notifications] == [(1, 0)]
    # channel 3 from block 4, channel 5 from block 6, each re-tried every block: 6 + 4 drops
    assert b.k.counts["dropped"] == 10
    assert b.k.block == 10                         # the sample path never stalled


def test_notifications_leave_at_the_block_end():
    """With blocks paced at the block period, a notification leaves when the end of the block's model,
    measured at RTL, says (``capture.END_CYCLES``): its block's last word, the decide stage's base, its
    send slot -- an arrival's is ``C + (channel - rr) % C`` -- plus the links' cycle."""
    sc = [Emitter(channel=1, start=2, end=None, phi=0.0, eps=-0.05, snr_db=10.0)]
    blocks = list(Workload(WorkloadConfig(seed=6), script=sc).blocks(6))
    g = AoaGolden(GoldenConfig())
    b = CaptureBench().run(blocks, _thresholds(g), lambda m: None, block_cycles=2083)
    ((n, ch, _, cyc),) = b.notifications
    assert n == 2
    slot = b.k.C + (ch - n % b.k.C) % b.k.C                # rr is the block's index mod C here
    at = 2 * 2083 + 2048 + b.k.decide.end_cycles + slot
    assert at <= cyc <= at + 4


@pytest.mark.parametrize("n_banks", [1, 2, 4])
def test_a_bank_is_a_power_of_two_deep_with_no_padding(n_banks):
    """The headers in their own memory: every bank is R slots of its channels' blocks, 16,384 words."""
    from waveflow.simulation.simulation import Simulation

    k = CaptureKernel(name="cap", sim=Simulation(), n_banks=n_banks)
    assert k.bank_words == 16384
    assert k.chan_addr(k.R - 1, k.C - 1) + k.chan_words == k.bank_words
    with pytest.raises(ValueError, match="power of two"):
        CaptureKernel(name="c2", sim=Simulation(), R=6)


@pytest.mark.parametrize("catch_up", [False, True])
def test_catch_up_recovers_the_edges_a_pending_channel_missed(catch_up):
    """An emitter on for blocks 1-2, off at 3, on again at 4-5, off from 6; every answer takes 1.5
    blocks (as a search does), so the channel is pending through the next block's end.  Without
    catch-up the detector compares only the block it is at when the answer lands, and the edges at
    blocks 4 and 6 are seen late; with it, it notifies the earliest block that crossed, and its
    notifications are exactly the golden's jobs."""
    sc = [Emitter(channel=2, start=1, end=3, phi=0.3, eps=-0.05, snr_db=10.0),
          Emitter(channel=2, start=4, end=6, phi=0.3, eps=-0.05, snr_db=10.0)]
    blocks = list(Workload(WorkloadConfig(seed=7), script=sc).blocks(10))
    g = AoaGolden(GoldenConfig())
    g.run(blocks)
    b = CaptureBench(kernel_kw={"catch_up": catch_up}).run(
        blocks, _thresholds(g), _golden_answer(g), block_cycles=2083, answer_cycles=3200)
    got = [(n, j, k) for n, j, k, _ in b.notifications]
    want = [(n, j, {"search": Kind.ARRIVAL, "check": Kind.DEPARTURE}[t]) for n, j, t in g.jobs]
    assert want == [(1, 2, Kind.ARRIVAL), (3, 2, Kind.DEPARTURE), (4, 2, Kind.ARRIVAL),
                    (6, 2, Kind.DEPARTURE)]
    if catch_up:
        assert got == want
    else:
        assert got[:2] == want[:2] and got != want            # the later edges seen late
        assert all(gn >= wn for (gn, *_), (wn, *_) in zip(got, want))
