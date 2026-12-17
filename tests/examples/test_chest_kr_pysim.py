"""Step C4 of plans/docs_and_first_answer.md Part C: the channel estimator as timed pysim (examples/chest_kr).

Each stage alone and the composite against the golden, every output's bursts counted (an error is fatal,
so nothing after it is answered); then the timing the plan claims: the estimate within one slot of the
DMRS at P = 8, and a FIR too small for the slot holding back the FFTs (samples a receiver would lose).
The timing is seeded, not measured (``chest.SEEDS``): these tests pin the plan, not the RTL.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.chest_kr import chest as ch
from examples.chest_kr import timeline as tl
from waveflow.hw.harness import harness


def _bursts(sysm, port):
    return [np.asarray(b, dtype=np.uint64).reshape(-1) for b in sysm.stand_ins[port].words]


def _assert_golden(sysm):
    for port, want in sysm.golden_outputs().items():
        got = _bursts(sysm, port)
        assert len(got) == len(want), port
        for a, b in zip(got, want):
            np.testing.assert_array_equal(a, np.asarray(b, dtype=np.uint64).reshape(-1))


#: Per scenario: the bursts on m_d (13 data symbols a slot), m_out (a Resp and an estimate a slot; the
#: Resp alone for BAD_TABLE) and m_status (one a slot).
COUNTS = {"test": (26, 4, 2), "stream": (52, 8, 4), "bad_table": (39, 5, 3)}


@pytest.mark.parametrize("kind", list(COUNTS))
def test_the_estimator_matches_the_golden(kind) -> None:
    sysm = harness(ch.ChestEst, workload=kind)
    sysm.run()
    _assert_golden(sysm)
    assert tuple(len(_bursts(sysm, p)) for p in ("m_d", "m_out", "m_status")) == COUNTS[kind]


@pytest.mark.parametrize(("cls", "kind"), [(ch.DmrsLs, "test"), (ch.WienerFir, "test"), (ch.WienerFir, "bad_table")])
def test_each_stage_alone_matches_its_golden(cls, kind) -> None:
    sysm = harness(cls, workload=kind)
    sysm.run()
    _assert_golden(sysm)
    assert all(len(w) for w in sysm.golden_outputs().values())


def test_the_hardware_estimate_is_the_c3_golden() -> None:
    """The stages' arithmetic is C3's: the words ``fir`` sends are ``golden.estimate_wiener_fixed`` on the
    same scenario, quantized input and table."""
    from examples.chest_kr import golden as g
    from examples.chest_kr import workload as wl

    env, snr, n = ch.SCENARIOS["test"]
    s = wl.make_scenario(env=env, snr_db=snr, n_slots=n)
    want = g.estimate_wiener_fixed(s, g.history(env, snr, n))
    for i, sl in enumerate(ch.scenario("test")):
        got = g.to_complex(ch.unpack(ch.h_words(sl), ch.E_H), g.H_FMT).T          # [rx, k]
        np.testing.assert_array_equal(got, want[i])


def test_the_estimate_is_out_within_a_slot_at_p8() -> None:
    """The brief's latency, one slot after the DMRS symbol, at P = 8: a subcarrier every 33 cycles, so
    3,275 x 33 + the first word's lead, every slot alike; the input never held back."""
    _sysm, tr = tl.run(8)
    rows = tl.summary(tr)
    want = (33 + ch.SEEDS["fir.depth"]) + (ch.N_SC - 1) * 33          # the lead, then the fill
    assert [r["latency"] for r in rows] == [want] * len(rows)
    assert want < ch.SLOT_CYCLES
    assert tr.lane("rx.s_in").spans[-1][1] == pytest.approx(len(rows) * ch.SLOT_CYCLES, abs=0.5)


def test_a_fir_too_small_holds_back_the_ffts() -> None:
    """P = 4: a subcarrier every 65 cycles, 213,000 cycles a slot -- more than a slot, so the FIR falls
    behind and, its pilot link full, rx stops taking the FFTs' symbols: in a receiver, samples lost."""
    _sysm, tr = tl.run(4)
    lat = [r["latency"] for r in tl.summary(tr)]
    assert lat[0] > ch.SLOT_CYCLES and lat == sorted(lat)
    assert tr.lane("rx.s_in").spans[-1][1] > len(lat) * ch.SLOT_CYCLES


def test_the_phases_are_seeded_not_calibrated() -> None:
    """No RTL yet: every phase predicts its seed, and the seeds are the ones ``chest.SEEDS`` labels."""
    from waveflow.simulation.simulation import Simulation

    fir = ch.WienerFir(name="fir", sim=Simulation(), macs_per_cycle=8)
    pred = fir.fir_phase.predict()
    assert pred["fill"] == (ch.N_SC - 1) * fir.ii and pred["pilots"] == fir.ii + ch.SEEDS["fir.depth"]
