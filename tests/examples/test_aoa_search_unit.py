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


@pytest.mark.parametrize("pysim", ["tasks", "flat"])
def test_the_unit_engine_is_exact_in_pysim(pysim):
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness
    from waveflow.simulation.simulation import Simulation

    g = AoaGolden()
    f = SU.formats(g)
    mod = SU.unit_engine(g)(name="systolic_engine", sim=Simulation(), a=f["a"], b=f["b"], c=f["c"],
                            pysim=pysim, **SU.ENGINE)
    s = harness(mod, workload="fed", n_cycles=400_000)
    root = Path(tempfile.mkdtemp())
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    assert not golden_mismatches(root / "traces", s.golden_outputs())


@pytest.mark.parametrize("scenario", ["late", "values0", "values1", "values2", "edges"])
def test_the_device_in_pysim_answers_as_the_golden(scenario):
    from examples.aoa_detect.search_system import pysim_job_cycles, search_system

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = search_system(scenario)
    s.run()                                   # its check: every result, counted first, the golden's
    assert len(pysim_job_cycles(s)) == len(s.sc.jobs)


# -- the toolchain gates ------------------------------------------------------------------------------
def _tool(tmp_path_factory, name, need_vivado=False):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if need_vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the XSI gate needs it")
    return tmp_path_factory.mktemp(name)


@pytest.mark.vitis
def test_csim_the_sequencer_answers_as_the_golden(tmp_path_factory):
    from examples.aoa_detect import search_csim

    r = search_csim.run(_tool(tmp_path_factory, "srch_csim"))
    assert r["jobs"] == 165 and r["late"] == 3


@pytest.mark.vitis
def test_csim_the_unit_engine_matches_the_model(tmp_path_factory):
    from examples.systolic import engine_csim as EC

    g = AoaGolden()
    f = SU.formats(g)
    cfg = dict(SU.ENGINE, a=f["a"], b=f["b"], c=f["c"], cls=SU.unit_engine(g))
    r = EC.run(cfg, "fed", _tool(tmp_path_factory, "unit_engine_csim"))
    assert r["m_status"] == 7


# -- the device at RTL ----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def device_runs(tmp_path_factory):
    from examples.aoa_detect import search_system_build as SB
    from waveflow.build.build import BuildConfig

    root = _tool(tmp_path_factory, "srch_rtl", need_vivado=True)
    dag, prefixes = SB.build_dag(SB.RUNS)
    for sc, p in prefixes.items():
        res = dag.run(BuildConfig(root_dir=root, params={}), through=f"{p}compare")
        bad = {k: r.message[-1500:] for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{p}compare: {bad}")
    return {sc: SB.work_of(sc, root) for sc in SB.RUNS}


#: A search alone, from its job's acceptance to its result (xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at
#: 4 ns), recorded 2026-11-29.  Exact: a cycle that moves is a behaviour change.
WANT_ALONE = 2033


@pytest.mark.xsi
@pytest.mark.parametrize("scenario", ["late", "values0", "values1", "values2", "edges"])
def test_xsi_the_device_answers_as_the_golden_in_pysims_time(device_runs, scenario):
    """``compare`` clean; every result the golden's; a job alone exact, and each result's cycle pysim's
    (back to back: exactly; ``late``, with a second writer on the bus: within 4)."""
    import json

    import numpy as np

    from examples.aoa_detect.search_system import check, pysim_job_cycles, rtl_job_cycles, search_system
    from waveflow.utils.burst_io import read_burst_bundle

    work = device_runs[scenario]
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = search_system(scenario)
    res = np.concatenate([np.asarray(b, np.uint64).reshape(-1, 2)
                          for b in read_burst_bundle(work / "xsi_run" / "vectors" / "res")])
    check(res, s.sc, where="XSI: ")
    rtl = rtl_job_cycles(work, s)
    s.run()
    pys = pysim_job_cycles(s)
    d = [r[1] - p[1] for r, p in zip(rtl, pys)]
    print(f"{scenario}: RTL - pysim in [{min(d)}, {max(d)}] cycles (xsim 2025.1)")
    assert rtl[0][1] - rtl[0][0] == WANT_ALONE
    assert max(abs(x) for x in d) <= (4 if scenario == "late" else 0), d
