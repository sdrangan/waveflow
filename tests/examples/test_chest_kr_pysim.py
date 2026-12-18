"""Step C4 of plans/docs_and_first_answer.md Part C: the channel estimator as timed pysim (examples/chest_kr).

Each stage alone and the composite against the golden, every output's bursts counted (an error is fatal,
so nothing after it is answered); then the timing: the estimate within one slot of the DMRS at P = 8, and a
FIR too small for the slot holding back the FFTs (samples a receiver would lose).  At P = 8 each stage is
timed by its own calibration record (step C6, ``plans/chest_kr_rtl.md``: fitted alone at RTL in its shell,
Vitis HLS / xsim 2025.1); a size with no record falls back to the seeds (``chest.SEEDS``).  The RTL itself
is ``test_chest_kr_xsi.py``.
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


#: The digest of each scenario's ``m_out`` words (Resp and H_hat), as C6 computed them with ``cmult`` in
#: both stages.  C6b moved LS to ``cmult_sign`` and the FIR to ``cmult3``, both exact: the same bits.
M_OUT_SHA256 = {"test": "caf3743b173ea53a", "bad_table": "ce3a885b2292dc4f", "stream": "72bd5867fdcdd4e0"}


@pytest.mark.parametrize("kind", list(M_OUT_SHA256))
def test_the_estimate_is_the_bits_c6_computed(kind) -> None:
    import hashlib

    h = hashlib.sha256()
    for w in ch.expected(kind)["m_out"]:
        h.update(np.ascontiguousarray(w, dtype=np.uint64).tobytes())
    assert h.hexdigest()[:16] == M_OUT_SHA256[kind]


def test_the_estimate_is_out_within_a_slot_at_p8() -> None:
    """The brief's latency, one slot after the DMRS symbol, at P = 8: the last pilot's lead (a subcarrier's
    33 MAC cycles and the pipeline, fitted: 45) then a subcarrier every 33 cycles, 3,275 x 33 -- 108,120
    cycles, every slot alike; the input never held back."""
    sysm, tr = tl.run(8)
    rows = tl.summary(tr)
    fir = sysm.dut().fir.fir_phase.predict()
    want = fir["pilots"] + fir["fill"]                                # the lead, then the fill
    assert fir["fill"] == (ch.N_SC - 1) * 33
    assert want == 108_120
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


def _stage(cls, p: int = 8):
    """A stage as it sits in the estimator at P = *p*."""
    from waveflow.simulation.simulation import Simulation

    est = ch.ChestEst(name="chest_est", sim=Simulation(), macs_per_cycle=p)
    return next(c for c in est.sub_comps.values() if isinstance(c, cls))


@pytest.mark.parametrize("cls", [ch.DmrsLs, ch.WienerFir])
def test_each_stage_is_timed_by_its_own_calibration(cls) -> None:
    """At P = 8 every phase of each stage comes from a record in ``chest.CALIB``, fitted alone at RTL in the
    stage's calibration shell (``chest_build --through <stage>_calib_phases``, ``context="internal"``) and
    filed under its identity -- found from the stage as it sits in the estimator, not from a seed."""
    from waveflow.calib.phases import stored_phases
    from waveflow.calib.record_store import ModuleStore

    stage = _stage(cls)
    rec = stored_phases(ModuleStore(ch.CALIB), stage)
    assert rec is not None, f"{cls.__name__}: no calibration record in {ch.CALIB}"
    assert "vitis" in rec.provenance.tool and rec.payload["context"] == "internal"
    assert set(rec.payload["phases"]) == set(stage.timing_phases)
    for name, phase in stage.timing_phases.items():
        for span, params in rec.payload["phases"][name].items():
            assert phase.predict()[span] == pytest.approx(params["intercept"]), (name, span)
            assert rec.payload["max_abs_residual"][name][span] == 0, (name, span)


#: The fitted values (Vitis HLS / xsim 2025.1), each against its seed: the FIR's pipeline was assumed 16
#: deep and is 12 (``fir.pilots`` 45, not 49); LS, a product by the pilot's sign (``cmult_sign``), takes 1
#: cycle, not 2 (C6's ``cmult`` took 4).
FITTED = {("rx", "tag", "cmd"): 119, ("rx", "tag", "signs"): 1, ("rx", "data", "lat"): 0,
          ("rx", "pilots", "lat"): 1, ("fir", "resp", "pilots"): 1, ("fir", "fir", "pilots"): 45,
          ("fir", "fir", "table"): 1686, ("fir", "fir", "fill"): 108_075, ("fir", "status", "status"): 1,
          ("fir", "bad", "bad"): 0}


def test_the_fitted_values_are_the_ones_the_page_quotes() -> None:
    stages = {"rx": _stage(ch.DmrsLs), "fir": _stage(ch.WienerFir)}
    got = {(s, ph, sp): v for s, m in stages.items() for ph, p in m.timing_phases.items()
           for sp, v in p.predict().items()}
    assert got == FITTED


@pytest.mark.parametrize("p", [4, 16])
def test_a_size_with_no_record_falls_back_to_the_seeds(p) -> None:
    """Only P = 8 was calibrated: another size is another piece of RTL (P is a template argument), with no
    record, so its FIR is timed by the seeds -- a plan again, labelled so."""
    fir = _stage(ch.WienerFir, p)
    pred = fir.fir_phase.predict()
    assert pred["fill"] == (ch.N_SC - 1) * fir.ii and pred["pilots"] == fir.ii + ch.SEEDS["fir.depth"]
    assert fir.resp_phase.predict()["pilots"] == ch.SEEDS["fir.resp"]
