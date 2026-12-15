"""The FFT correlator (``examples/fft_corr``, ``plans/ssr_fft_as_block.md`` Stage 3): two forward
``SsrFft``s of one configuration, a conjugate multiply, an inverse ``SsrFft``, framed by a command-response
receiver and transmitter.

pysim: the chain is close to the correlation it implements (``float_check``), a lagged copy peaks at its
lag; each stage alone and the correlator on three scenarios against the golden, every output's bursts
counted -- an error mid-scenario stops the correlator, so the command after it is never answered.  The
generated top: the two forward FFTs are two C++ copies.  At RTL (``-m xsi``): every recording equal to
pysim's on each scenario.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

import examples.fft_corr.fft_corr as fc
from examples.fft_corr.fft_corr_build import HERE, SCENARIOS, TOP, build_dag, gen_top
from tests.examples._system_run import WORK, compared_clean, recorded_names, system_run
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation


def _bursts(sysm, port):
    return [np.asarray(b, dtype=np.uint64).reshape(-1) for b in sysm.stand_ins[port].words]


def _assert_golden(sysm):
    for port, want in sysm.golden_outputs().items():
        got = _bursts(sysm, port)
        assert len(got) == len(want), port
        for g, w in zip(got, want):
            np.testing.assert_array_equal(g, np.asarray(w, dtype=np.uint64).reshape(-1))


def test_the_chain_is_the_correlation():
    """The bit-exact chain against ``ifft(fft(x) conj(fft(y)))`` in floating point, on the frames that do
    not saturate: a lagged copy within 0.1% of its peak, independent noise within 1%."""
    lagged, noise = fc.scenario("test")[0], fc.scenario("test")[1]
    assert fc.float_check(lagged.x[0], lagged.y[0]) < 1e-3
    for x, y in zip(noise.x, noise.y):
        assert fc.float_check(x, y) < 1e-2


def test_a_lagged_copy_peaks_at_its_lag():
    """``y`` is ``x`` delayed by ``LAG``: ``z[k] = sum x[n+k] conj(y[n])`` peaks at ``k = -LAG``, index
    ``L - LAG``."""
    c = fc.scenario("test")[0]
    z = fc.z_value(*fc.frame_golden(*fc._split(c.x[0]), *fc._split(c.y[0])))
    assert int(np.argmax(np.abs(z))) == fc.L - fc.LAG


#: Per scenario, the bursts on m_out and m_status: a response header and a data burst per answered command
#: (the header alone for n = 0), a status each; nothing after the first error.
COUNTS = {"test": (8, 4), "long": (4, 2), "early": (4, 2), "bad_n": (3, 2), "stream": (16, 8)}


@pytest.mark.parametrize("kind", list(COUNTS))
def test_the_correlator_matches_the_golden(kind):
    sysm = harness(fc.FftCorr, workload=kind)
    sysm.run()
    _assert_golden(sysm)
    n_out, n_st = COUNTS[kind]
    assert len(_bursts(sysm, "m_out")) == n_out
    assert len(_bursts(sysm, "m_status")) == n_st


@pytest.mark.parametrize("kind", list(COUNTS))
@pytest.mark.parametrize("cls", [fc.CorrRx, fc.ConjMult, fc.CorrTx], ids=["rx", "mult", "tx"])
def test_each_stage_alone_matches_its_golden(cls, kind):
    sysm = harness(cls, workload=kind)
    sysm.run()
    _assert_golden(sysm)
    assert all(len(w) for w in sysm.golden_outputs().values())


def test_the_two_forward_ffts_are_two_copies(tmp_path: Path):
    """One configuration, two instances: the second is numbered copy 1, its own C++ functions and so its
    own static state; the inverse is a different configuration and keeps its name.  Each FFT is one call
    in the top, beside the three stages' tasks."""
    gen_top(fc.FftCorr(name="fft_corr", sim=Simulation()), tmp_path)
    top = (tmp_path / "gen" / f"{fc.FftCorr.cpp_kernel_name}.cpp").read_text()
    names = set(re.findall(r"(ssr_fft_L1024_16_2_18_2(?:_inv)?(?:_c\d)?_block)\(", top))
    assert names == {"ssr_fft_L1024_16_2_18_2_block", "ssr_fft_L1024_16_2_18_2_c1_block",
                     "ssr_fft_L1024_16_2_18_2_inv_block"}
    for ch, d in fc.DEPTH.items():
        assert f"#pragma HLS STREAM variable={ch} depth={d}" in top
    assert top.count("hls_thread_local hls::task") == 3


@pytest.fixture(scope="module")
def dag():
    return build_dag(work_dir=WORK)


@pytest.mark.xsi
@pytest.mark.parametrize("prefix", list(SCENARIOS), ids=[k for k in SCENARIOS.values()])
def test_rtl_recordings_match_pysim(dag, prefix):
    """THE gate: the correlator at RTL on each scenario, every recording equal to pysim's, word for word
    and TLAST for TLAST -- the error scenarios included, so a stage that hangs after an error fails."""
    work = system_run(dag, HERE, f"{prefix}{TOP}", through=f"{prefix}compare")
    assert recorded_names(work) == ["m_out", "m_status"]
    assert compared_clean(work)


def _cycles(work: Path, port: str) -> np.ndarray:
    return np.fromfile(work / "traces" / port / "cycles.bin", dtype="<u8").astype(np.int64)


#: The cycle each scenario's last status leaves the correlator at RTL (Vitis 2025.1, xczu48dr, 250 MHz),
#: its FFTs' commutators buffered (``SsrFft.commutator``, plans/ssr_fft_gap_throughput.md Stage 3).  With
#: delay lines they were 4615 / 5639 / 3079 / 2317 (examples/fft_corr/delay.json): the buffered FFT's fixed
#: latency is longer, so a lone command answers later; commands streamed back to back answer sooner.
LAST_STATUS = {"test": 4313, "long": 6019, "early": 3273, "bad_n": 2759, "stream": 4601}
#: ``stream``: a status every L/R + 8 cycles at RTL (Vitis 2025.1): a frame time plus the command's gap.
#: With delay lines each gap cost the FFTs a frame (delay.json).
STREAM_INTERVAL = fc.L // 4 + 8


@pytest.mark.xsi
@pytest.mark.parametrize("prefix", list(SCENARIOS), ids=[k for k in SCENARIOS.values()])
def test_rtl_timing_is_exact(dag, prefix):
    """The correlator's timing, pinned: a status per answered command, and the cycle the last leaves.
    Within a command the frames stream back to back: a command's data burst is one word a cycle, and
    commands follow each other one frame time apart (the header's cycle on the input is a gap the FFTs
    turn into a frame, ``SsrFft``'s gap rule)."""
    kind = SCENARIOS[prefix]
    work = system_run(dag, HERE, f"{prefix}{TOP}", through=f"{prefix}compare")
    st = _cycles(work, "m_status")
    assert len(st) == COUNTS[kind][1]
    assert int(st[-1]) == LAST_STATUS[kind], (kind, int(st[-1]))
    out = _cycles(work, "m_out")
    gaps = np.nonzero(np.diff(out) > 1)[0]
    # a gap only before a command's header and after it (the header waits for the frame-0 tag; the data
    # for the chain): every data burst itself is one word a cycle
    starts = {0} | {int(g) + 1 for g in gaps}
    bursts = np.split(out, sorted(starts - {0}))
    for b in bursts:
        if len(b) > 1:
            assert np.all(np.diff(b) == 1)


#: How far pysim's last status may be from the RTL's (:data:`LAST_STATUS`), a fraction of the RTL's cycle
#: (``plans/ssr_fft_platform_ledger.md`` Stages 1 and 1b).  Measured with every part calibrated alone: the
#: three stages' timed phases fitted each in its own harness at RTL (``fc.CALIB``), the FFTs' task latencies
#: looked up on the platform (``SsrFft.platform_dir``, Stage 2) -- nothing read off the correlator.  Every
#: status -2 (``bad_n``'s last -4, ``long``'s -6 / -5; at most -0.14%; Vitis HLS / xsim 2025.1).  With
#: constants read off the correlator's own traces (Stage 1) it was exact but for ``long`` -3; with the
#: analytic FFT latencies, -6 (-15 on ``long``); with store-and-forward stages, +36% to +161%.
PYSIM_TOL = 0.01


@pytest.mark.parametrize("kind", list(COUNTS))
def test_pysim_timing_is_within_tolerance_of_the_rtl(kind):
    """The composition gate: the correlator in pysim -- three library FFTs and three example stages, each
    timed -- puts every scenario's last status within :data:`PYSIM_TOL` of the cycle the RTL pins, in either
    direction, and streams one-pair commands at the RTL's interval exactly.  No vendor tools: the RTL
    cycles are the XSI gate's.  pysim's cycle is a burst's last beat (delivered at ``td``: beats to
    ``td - 1``)."""
    sysm = harness(fc.FftCorr, workload=kind)
    sysm.run()
    per = sysm.dut().clk.period
    eps = sysm.stand_ins["m_status"].stream_ep
    got = round(eps.last_stamp.delivered / per) - 1
    rtl = LAST_STATUS[kind]
    assert abs(got - rtl) <= PYSIM_TOL * rtl, (kind, got, rtl, f"{(got - rtl) / rtl:+.2%}")


def test_pysim_streams_commands_at_the_rtl_interval():
    """``stream``: one-pair commands back to back, a status every :data:`STREAM_INTERVAL` cycles in pysim
    as at RTL -- the stages' cycles at each command boundary (their timed phases' ``after`` leads) included."""
    from examples.fft_corr.fidelity import pysim_run

    st = [last for _, last, _ in pysim_run("stream")["m_status"]]
    assert len(st) == COUNTS["stream"][1]
    assert np.diff(st).tolist() == [STREAM_INTERVAL] * (len(st) - 1)


@pytest.mark.xsi
def test_rtl_streamed_commands_keep_the_frame_rate(dag):
    """One-pair commands back to back: the FFTs take each command's header gap as a gap, not as a lost
    frame, so a status leaves every ``STREAM_INTERVAL`` cycles."""
    work = system_run(dag, HERE, f"stream_{TOP}", through="stream_compare")
    st = _cycles(work, "m_status")
    assert len(st) == COUNTS["stream"][1]
    assert np.diff(st).tolist() == [STREAM_INTERVAL] * (len(st) - 1)


@pytest.mark.parametrize("cls", [fc.CorrRx, fc.ConjMult, fc.CorrTx])
def test_each_stage_is_timed_by_its_own_calibration(cls):
    """Every stage's timed phases come from a record in ``fc.CALIB``, fitted alone in its own harness at
    RTL (``fft_corr_build --through <stage>_calib_phases``) and filed under its identity -- found from the
    stage as it sits in the correlator, not from a seed."""
    from waveflow.calib.phases import stored_phases
    from waveflow.calib.record_store import ModuleStore

    corr = fc.FftCorr(name="fft_corr", sim=Simulation())
    stage = next(c for c in corr.sub_comps.values() if isinstance(c, cls))
    rec = stored_phases(ModuleStore(fc.CALIB), stage)
    assert rec is not None, f"{cls.__name__}: no calibration record in {fc.CALIB}"
    assert "vitis" in rec.provenance.tool
    for name, phase in stage.timing_phases.items():
        for span, params in rec.payload["phases"][name].items():
            assert phase.predict()[span] == pytest.approx(params["intercept"]), (name, span)


def test_a_second_build_in_one_process_finds_pysim_fresh(tmp_path):
    """A DAG's pysim step, asked twice in one process about one system object (two ``-m xsi`` gates of one
    scenario), is fresh the second time (``plans/ssr_fft_platform_ledger.md`` Stage 10).  The run moves the
    identities the stages' calibration records are found by (their counters), so a records digest taken
    after it named other records, the step looked stale, and it ran the used object again: ``wait_any:
    another reader is already waiting``, or the timed phases' ``begin_read while transfer 5 is still being
    read``.  The digest a system ran with is now pinned to it; a change after that is refused by name."""
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.freshness import _records_digest
    from waveflow.build.system_dag import PysimStep, ScenarioStep

    sysm = harness(fc.FftCorr, workload="test")

    def build():
        dag = BuildDag()
        dag.add(ScenarioStep(sysm=sysm, work=Path("work")))
        dag.add(PysimStep(sysm=sysm, work=Path("work")))
        res = dag.run(BuildConfig(root_dir=tmp_path))
        return {k: (("fresh" if r.skipped else "ran") if r.success else r.message) for k, r in res.items()}

    assert build() == {"scenario": "ran", "pysim": "ran"}
    assert build() == {"scenario": "fresh", "pysim": "fresh"}
    sysm._wf_records_digest = "the records changed since"          # as a calibration in this process would
    assert "already run in this process" in build()["pysim"]
    assert _records_digest(sysm) == "the records changed since"
