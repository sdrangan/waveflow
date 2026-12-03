"""The systolic unit on SystolicEngine (``examples/aoa_detect/search_unit.py``; ``plans/aoa_devices_rtl.md``,
Part D, *Then the unit itself*): one engine for the Gram matrix and the scan, ``GRAM`` rounding to its own
register (``SystolicEngine.c_gram``) and ``C`` in 32-bit lanes, a sequencer, the reader.

* fast: the formats from the golden's shifts; the engine option leaves every other engine as it was and
  is exact in pysim (tasks and flat) on the ``fed`` workload; the device in pysim gives every result of
  every scenario as ``AoaGolden.search`` does;
* ``-m vitis``: the sequencer's body under C simulation against the golden and the model (Part B's 20
  blocks x 8 channels, LATE, saturating blocks), and the unit's engine's bodies (``engine_csim``);
* ``-m xsi``: the device at RTL (xsim 2025.1) on every scenario: ``compare`` clean, every result the
  golden's, each job's cycles against pysim's.

Each at both of the array's sides: 16 x 16 (512-bit words, the ring's) and 8 x 8 (``A = 8``: 256-bit
words, the ring's re-worded by the sequencer).
"""
from __future__ import annotations

import warnings

import pytest

from examples.aoa_detect import search_unit as SU
from examples.aoa_detect.golden import AoaGolden
from waveflow.toolchain import toolchain


def test_the_formats_round_where_the_golden_does():
    g = AoaGolden()
    f = SU.formats(g)
    assert f["a"] == f["b"]                                    # GRAM reads its one operand as both
    lsb = lambda fmt: fmt.int_bits - fmt.W                     # noqa: E731 -- log2 of the LSB
    assert lsb(f["c_gram"]) == g.q_shift == 8                  # Q, in stored units of the block
    assert lsb(f["c"]) == g.w_shift == 11                      # W, in stored units of Q and U
    assert f["c"].W == f["c_gram"].W == g.cfg.w_bits == 24
    from waveflow.simulation.simulation import Simulation

    eng = SU.unit_engine(g)(name="e", sim=Simulation(), a=f["a"], b=f["b"], c=f["c"], **SU.ENGINE)
    assert eng.c_lane_bits == 32 and eng.core.gram_traits is not None


def test_the_option_leaves_other_engines_as_they_were():
    """An engine that names no ``c_gram``: no GRAM traits, the core's template arguments today's, ``C``
    in its operands' lanes."""
    from examples.systolic import engine_harness as EH

    e = EH.engine(word_bits=128)
    assert e.c_gram is None and e.core.gram_traits is None
    assert e.c_lane_bits == 16 and len(e.core.kernel_task().template_args) == 11


@pytest.mark.parametrize("A", [16, 8])
@pytest.mark.parametrize("pysim", ["tasks", "flat"])
def test_the_unit_engine_is_exact_in_pysim(pysim, A):
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness
    from waveflow.simulation.simulation import Simulation

    g = AoaGolden()
    f = SU.formats(g)
    mod = SU.unit_engine(g)(name="systolic_engine", sim=Simulation(), a=f["a"], b=f["b"], c=f["c"],
                            pysim=pysim, **SU.ENGINES[A])
    s = harness(mod, workload="fed", n_cycles={16: 400_000, 8: 1_500_000}[A])
    root = Path(tempfile.mkdtemp())
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    assert not golden_mismatches(root / "traces", s.golden_outputs())


@pytest.mark.parametrize("A", [16, 8])
@pytest.mark.parametrize("scenario", ["late", "values0", "values1", "values2", "edges"])
def test_the_device_in_pysim_answers_as_the_golden(scenario, A):
    from examples.aoa_detect.search_system import pysim_job_cycles, search_system

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = search_system(scenario, A=A)
    s.run()                                   # its check: every result, counted first, the golden's
    assert len(pysim_job_cycles(s)) == len(s.sc.jobs)
    assert s.device.seq.ew == {16: 512, 8: 256}[A]


def test_the_sequencer_rewords_the_block_for_the_8x8_engine():
    """At 8 x 8 a ring word of 16 samples becomes two engine words of 8, in order; at 16 x 16 the words
    are forwarded as they are."""
    import numpy as np

    from examples.aoa_detect.ring import CInt16
    from examples.aoa_detect.search_unit import search_device
    from waveflow.hw.arrayutils import read_array
    from waveflow.simulation.simulation import Simulation

    for A in (16, 8):
        dev = search_device(8, A)(name="srch", sim=Simulation())
        seq, lay = dev.seq, dev.seq.layout
        rng = np.random.default_rng(1)
        re = rng.integers(-2**15, 2**15, (lay.B, lay.n_rx))
        im = rng.integers(-2**15, 2**15, (lay.B, lay.n_rx))
        ring = np.asarray(lay.block_words(re, im), np.uint64)
        words = np.asarray(seq.block_words(ring), np.uint64)
        n = lay.B * lay.n_rx
        assert words.size == ring.size and words.size * 64 // seq.ew == n * 32 // seq.ew
        got = read_array(words, CInt16, seq.ew, n).val.reshape(lay.B, lay.n_rx)
        assert (got["re"] == re).all() and (got["im"] == im).all()
        if A == 16:
            assert (words == ring).all()


@pytest.mark.parametrize("A", [16, 8])
def test_the_model_prices_the_fed_unit_by_its_side(A):
    """``SearchUnit(engine="fed")``: the measured compute after the block's last word in the engine (the array
    as RTL: 1,745 and 4,000; 1,715 and 3,980 on the HLS core), and at 8 x 8 that word 256 cycles after the
    reader's (256-bit engine words against the 512-bit bank)."""
    from examples.aoa_detect import units as U
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.system import AoaSystem

    s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=1, n_check=1, A=A, lanes=A, n_banks=1,
                  front="shared", engine="fed")
    u = s.units["search"][0]
    assert u.compute_cycles() == U.ENGINE_FED_CYCLES[A] == {16: 1745, 8: 4000}[A]
    assert u.intake_cycles() == {16: 0, 8: 256}[A]


# -- the toolchain gates ------------------------------------------------------------------------------
def _tool(tmp_path_factory, name, need_vivado=False):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if need_vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the XSI gate needs it")
    return tmp_path_factory.mktemp(name)


@pytest.mark.vitis
@pytest.mark.parametrize("A", [16, 8])
def test_csim_the_sequencer_answers_as_the_golden(tmp_path_factory, A):
    from examples.aoa_detect import search_csim

    r = search_csim.run(_tool(tmp_path_factory, f"srch_csim_a{A}"), A)
    assert r["jobs"] == 165 and r["late"] == 3


@pytest.mark.vitis
@pytest.mark.parametrize("A", [16, 8])
def test_csim_the_unit_engine_matches_the_model(tmp_path_factory, A):
    from examples.systolic import engine_csim as EC

    g = AoaGolden()
    f = SU.formats(g)
    cfg = dict(SU.ENGINES[A], a=f["a"], b=f["b"], c=f["c"], cls=SU.unit_engine(g))
    r = EC.run(cfg, "fed", _tool(tmp_path_factory, f"unit_engine_csim_a{A}"))
    assert r["m_status"] == 7


# -- the device at RTL ----------------------------------------------------------------------------------
@pytest.fixture(scope="module", params=[16, 8], ids=["a16", "a8"])
def device_runs(request, tmp_path_factory):
    from examples.aoa_detect import search_system_build as SB
    from waveflow.build.build import BuildConfig

    A = request.param
    root = _tool(tmp_path_factory, f"srch_rtl_a{A}", need_vivado=True)
    dag, prefixes = SB.build_dag(SB.RUNS, A=A)
    for sc, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=root, params={}), through=f"{p}compare")
        bad = {k: r.message[-1500:] for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
    return A, {sc: SB.work_of(sc, root, A=A) for sc in SB.RUNS}


#: A search alone, from its job's acceptance to its result (xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at
#: 4 ns), by the array's side; recorded 2026-12-03, the engine's array as RTL (``plans/systolic_core_v2.md``;
#: on the HLS core 2,033 and 4,554, 2026-11-29).  Exact: a cycle that moves is a behaviour change.
WANT_ALONE = {16: 2063, 8: 4574}
#: ``late``'s results against pysim's, by the side: a second writer on the bus (16 x 16: within 4); at
#: 8 x 8 pysim's two ``LATE`` jobs (the Gram matrix, no scan) also run 23 and 22 cycles long (19 and 18 on the
#: HLS core: 37), not traced (``search_unit.SEQ_FIXED_CYCLES``), carried by the job after them.
LATE_WITHIN = {16: 4, 8: 45}


@pytest.mark.xsi
@pytest.mark.parametrize("scenario", ["late", "values0", "values1", "values2", "edges"])
def test_xsi_the_device_answers_as_the_golden_in_pysims_time(device_runs, scenario):
    """``compare`` clean; every result the golden's; a job alone exact, and each result's cycle pysim's
    (back to back: exactly; ``late``: within :data:`LATE_WITHIN`)."""
    import json

    import numpy as np

    from examples.aoa_detect.search_system import check, pysim_job_cycles, rtl_job_cycles, search_system
    from waveflow.utils.burst_io import read_burst_bundle

    A, works = device_runs
    work = works[scenario]
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = search_system(scenario, A=A)
    res = np.concatenate([np.asarray(b, np.uint64).reshape(-1, 2)
                          for b in read_burst_bundle(work / "xsi_run" / "vectors" / "res")])
    check(res, s.sc, where="XSI: ")
    rtl = rtl_job_cycles(work, s)
    s.run()
    pys = pysim_job_cycles(s)
    d = [r[1] - p[1] for r, p in zip(rtl, pys)]
    print(f"A = {A}, {scenario}: RTL - pysim in [{min(d)}, {max(d)}] cycles (xsim 2025.1)")
    assert len(rtl) == len(pys) == len(s.sc.jobs)
    assert rtl[0][1] - rtl[0][0] == WANT_ALONE[A]
    assert max(abs(x) for x in d) <= (LATE_WITHIN[A] if scenario == "late" else 0), d
