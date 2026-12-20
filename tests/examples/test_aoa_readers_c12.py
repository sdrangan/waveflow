"""The ring's readers at C = 12, and the 256-bit window (``plans/aoa_site_c12_rtl.md``, Part C).

* **The check unit** (``units.check_device(n_banks, C=12)``) and **the search unit** (``search_unit.
  search_device(8, A, (), n_banks, 12)``, v4's ``fed``: the engine's RTL array, ``plans/systolic_core_v2.md``)
  read a channel's block of the ring
  in 2 banks of 512 bits or 4 of 256 (``RingLayout(C=12, wpc=2)``: channel ``j`` in bank ``j % n_banks``),
  the search sequencer's block re-worded to its engine's word either way (joined at 4 x 256 on 16 x 16).
  ``late12`` (as C = 8's ``late``: a job alone, a slot overwritten during its read) and ``values12`` (every
  channel of two slots) on blocks of ``dse.oracle``'s gated site: every result the golden's, at RTL equal to
  pysim (``compare``), each job's cycles against pysim's model (xsim 2025.1).
* **The 256-bit window**: its record in the platform (``full_rate_memory_mod`` at 256 bits: the 512-bit fit,
  the turnaround, routed resources), ``ring.RECORDED_BITS``, and two readers on one window over the crossbar
  against pysim (the contention fixture at 256 bits).
"""
from __future__ import annotations

import json

import numpy as np
import pytest

C = 12


# -- fast ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("nb", [2, 4])
def test_the_check_device_at_twelve_channels(nb):
    from examples.aoa_detect.ring import RingLayout
    from examples.aoa_detect.units import check_device, check_top_spec
    from waveflow.simulation.simulation import Simulation

    cls = check_device(nb, C=C)
    assert cls.cpp_kernel_name == f"aoa_check_c12_{nb}b"
    assert cls(name="c", sim=Simulation()).layout == RingLayout(C=C, n_banks=nb, R=8, wpc=2)
    assert check_top_spec(nb, C=C).top_name == f"aoa_check_c12_{nb}b"
    assert check_device(1).cpp_kernel_name == "aoa_check_1b"          # C = 8's unchanged


@pytest.mark.parametrize("nb, A", [(2, 16), (2, 8), (4, 8), (4, 16)])
def test_the_search_device_at_twelve_channels(nb, A):
    from examples.aoa_detect.search_unit import search_device, unit_top
    from waveflow.simulation.simulation import Simulation

    dev = search_device(8, A, (), nb, C)(name="s", sim=Simulation())
    assert dev.cpp_kernel_name == unit_top(8, A, (), nb, C) == \
        f"aoa_srch_c12_{nb}b" + ("" if A == 16 else "_a8")
    assert dev.eng.array_kind == "rtl"
    kt = dev.seq.kernel_task()
    assert kt.task_fn == "aoa_search_seq_nb_task"
    assert kt.template_args[3:6] == (C, nb, dev.layout.bank_bits)
    assert search_device(8, 16, ()).cpp_kernel_name == "aoa_srch"                       # C = 8's
    assert search_device(8, 16, ())(name="o", sim=Simulation()).seq.kernel_task().task_fn == "aoa_search_seq_task"


def test_the_256_bit_window_is_recorded():
    """The platform's record of the full-rate window memory at 256 bits: the 512-bit fit (2 + 0 n a read
    beyond the bus's cycle a word, 1 + 0 n a write, serialized), the turnaround, routed resources."""
    from examples.aoa_detect.ring import RECORDED_BITS
    from waveflow.calib.mem_timing import load_mem_timing
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.hw.mm_bram import window_memory

    assert 256 in RECORDED_BITS
    plat = packaged_platforms_dir() / "xczu48dr_250mhz_vitis2025_1"
    (t256, turn256) = load_mem_timing(plat, window_memory("mm_bram_port_pipe", 256))
    (t512, _turn) = load_mem_timing(plat, window_memory("mm_bram_port_pipe", 512))
    for k in ("read", "write"):
        assert abs(t256[k]["init"] - t512[k]["init"]) < 1e-9 and abs(t256[k]["per_word"]) < 1e-9, k
    assert t256["serialize"] and turn256["read"]["cycles"] == 1.0


# -- with the tools ----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def check_runs():
    from examples.aoa_detect import check_build as kb
    from examples.aoa_detect.check_system_build import build_dag, work_of
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for nb in GATE_BANKS:
        dag, prefixes = build_dag(nb, C=C)
        for run, p in prefixes.items():
            if run not in _check_runs():
                continue
            res = dag.run(BuildConfig(root_dir=kb.root_of(nb, C), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}compare: {bad}")
            out[run] = work_of(*run, C=C)
    return out


def _res(work) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    b = read_burst_bundle(work / "xsi_run" / "vectors" / "res")
    return np.concatenate([np.asarray(x, dtype=np.uint64).reshape(-1, 2) for x in b]) if b else np.zeros((0, 2))


#: The gate's point: the paper's two banks of 512 bits and the 16 x 16 array, each unit on both scenarios
#: (``late12``: a job overwritten while it runs; ``values12``: every channel's values).  A test checks that
#: nothing broke; four banks and 8 x 8 were measured and are recorded in :data:`CHECK_ALONE`,
#: :data:`SEARCH_ALONE` and :data:`SEARCH_LATE_WITHIN`, re-run by hand with
#: ``python -m examples.aoa_detect.check_system_build`` and ``search_system_build`` (AGENTS.md, Tests).
GATE_BANKS = (2,)
GATE_SEARCH = ((2, 16),)


def _check_runs():
    from examples.aoa_detect.check_system_build import RUNS_C12

    return [r for r in RUNS_C12 if r[0] in GATE_BANKS]


#: The check unit's job alone, from its word's acceptance to its result's (xsim 2025.1, Vitis HLS 2025.1,
#: ``xczu48dr`` at 4 ns), recorded 2026-11-30: 2 x 512 reads a channel's 256 words, 4 x 256 its 512.
CHECK_ALONE = {2: 357, 4: 661}


@pytest.mark.xsi
@pytest.mark.parametrize("run", _check_runs(), ids=lambda r: f"chk_c12_{r[0]}b_{r[1]}")
def test_the_check_unit_at_rtl(check_runs, run):
    """Every result the golden's (the overwritten slot's LATE), RTL equal to pysim (``compare``); the job
    alone exact and on pysim's model, every result within a cycle of pysim's."""
    from examples.aoa_detect.check_system import check, check_system, pysim_job_cycles, rtl_job_cycles

    nb, sc = run
    work = check_runs[run]
    sysm = check_system(sc, nb, C)
    check(_res(work), sysm.sc, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    assert len(sysm.sc.jobs) == {"late12": 4, "values12": 2 * C}[sc]
    rtl = rtl_job_cycles(work, sysm)
    sysm.run()
    pys = pysim_job_cycles(sysm)
    assert len(rtl) == len(pys) == len(sysm.sc.jobs)
    assert rtl[0][1] - rtl[0][0] == CHECK_ALONE[nb]
    assert abs((rtl[0][1] - rtl[0][0]) - (pys[0][1] - pys[0][0])) <= 1
    d = [r[1] - p[1] for r, p in zip(rtl, pys)]
    assert max(abs(x) for x in d) <= 1, d


@pytest.mark.xsi
def test_two_readers_on_a_256_bit_window_take_pysims_time(tmp_path):
    """The contention fixture at 256 bits (``bram_window_contention``): two readers of one window over the
    crossbar, each block's read time at RTL against pysim (the memory and the window alike) within 2 %;
    RTL as measured, the 128-bit cycles (xsim 2025.1)."""
    import waveflow.calib.fixtures.bram_window_contention as bc
    from waveflow.build.build import BuildConfig
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    plat = packaged_platforms_dir() / "xczu48dr_250mhz_vitis2025_1"
    runs = bc.build_dag(tmp_path, plat, [(2, "mm_bram_port_pipe", 256)])
    (dag, root, p, work), = runs.values()
    res = dag.run(BuildConfig(root_dir=root, params={}), through=f"{p}compare")
    assert all(r.success for r in res.values()), {k: r.message for k, r in res.items() if not r.success}
    rtl = bc.rtl_read_times(work, 2)
    assert rtl == [2430, 2449]
    for window in (False, True):
        pys = bc.pysim_read_times(bc.contention_system(2, "mm_bram_port_pipe", 256, store_dir=plat,
                                                       window=window, **bc.XBAR_SETTINGS))
        for r, q in zip(sorted(rtl), sorted(pys)):
            assert abs(q - r) <= 0.02 * r, (window, rtl, pys)


#: The search unit's job alone at C = 12 (v4's ``fed``, the RTL array), from its job's acceptance to its result
#: (xsim 2025.1, Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), recorded 2026-12-03 (``plans/systolic_core_v2.md``,
#: Phase 2a; on the ``no_store`` core 2,036, 4,557, 2,340, 4,646, 2026-11-30), by ``(n_banks, A)``.
SEARCH_ALONE = {(2, 16): 2064, (2, 8): 4575, (4, 16): 2368, (4, 8): 4664}
#: ``late12``'s results against the device's pysim: 8 x 8 on 2 x 512 (re-worded) keeps C = 8's over-count of
#: its ``LATE`` jobs (``search_unit.SEQ_FIXED_CYCLES``; C = 8's gate allows 45, 37 on the HLS core); elsewhere
#: within 2.
SEARCH_LATE_WITHIN = {(2, 16): 2, (2, 8): 43, (4, 16): 2, (4, 8): 2}


def test_the_studys_model_takes_the_units_time_alone():
    """``units.SearchUnit`` (``fed``) and ``units.CheckUnit`` at C = 12, a job alone on a ``UnitBench``:
    the RTL's cycles (``SEARCH_ALONE``, ``CHECK_ALONE``), within a cycle."""
    from examples.aoa_detect.dse.oracle import WORKLOADS
    from examples.aoa_detect.ring import RingLayout
    from examples.aoa_detect.schemas import ArrivalJob, DepartureJob
    from examples.aoa_detect.units import UnitBench
    from examples.aoa_detect.workload import Workload, timing_workload

    (n0, re0, im0), = list(Workload(timing_workload(seed=11, **WORKLOADS["siteg"])).blocks(1))
    for nb in (2, 4):
        lay = RingLayout(C=C, n_banks=nb, R=8, wpc=2)
        cases = [(("search", {"A": A, "engine": "fed"}), ArrivalJob(tx_id=1, channel=11, slot=0, block=n0),
                  SEARCH_ALONE[(nb, A)]) for A in (16, 8)]
        cases.append((("check", {}), DepartureJob(tx_id=1, channel=11, slot=0, block=n0, ell=7), CHECK_ALONE[nb]))
        for unit, job, want in cases:
            b = UnitBench(units=[unit], layout=lay)
            b.fill(n0, re0, im0)
            got = round(b.run([[(100, job)]])[0][0][1] - 100)
            assert abs(got - want) <= 1, (nb, unit, got, want)


@pytest.fixture(scope="module", params=GATE_SEARCH, ids=lambda p: f"{p[0]}b_a{p[1]}")
def search_runs(request):
    from examples.aoa_detect import search_build as sb
    from examples.aoa_detect.search_system_build import RUNS_C12, build_dag, work_of
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    nb, A = request.param
    opts = ()
    dag, prefixes = build_dag(RUNS_C12, A=A, opts=opts, n_banks=nb, C=C)
    rootdir = sb.root_of(A, nb, C)
    for sc in RUNS_C12:
        res = dag.run(BuildConfig(root_dir=rootdir, params={}), through=f"{prefixes[sc]}compare")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            pytest.fail(f"{prefixes[sc]}compare: {bad}")
    return nb, A, {sc: work_of(sc, rootdir, A=A, opts=opts, n_banks=nb, C=C) for sc in RUNS_C12}


@pytest.mark.xsi
@pytest.mark.parametrize("scenario", ["late12", "values12"])
def test_the_search_unit_at_rtl(search_runs, scenario):
    """Every result the golden's (the overwritten slot's LATE), RTL equal to pysim (``compare``); the job alone
    exact and on the device's pysim; back to back each result's cycle pysim's exactly (``late12``: within
    :data:`SEARCH_LATE_WITHIN`)."""
    import warnings

    from examples.aoa_detect.search_system import check, pysim_job_cycles, rtl_job_cycles, search_system
    from waveflow.utils.burst_io import read_burst_bundle

    nb, A, works = search_runs
    work = works[scenario]
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = search_system(scenario, A=A, opts=(), n_banks=nb, C=C)
    res = np.concatenate([np.asarray(b, np.uint64).reshape(-1, 2)
                          for b in read_burst_bundle(work / "xsi_run" / "vectors" / "res")])
    check(res, s.sc, where="XSI: ")
    assert len(s.sc.jobs) == {"late12": 4, "values12": 2 * C}[scenario]
    rtl = rtl_job_cycles(work, s)
    s.run()
    pys = pysim_job_cycles(s)
    d = [r[1] - p[1] for r, p in zip(rtl, pys)]
    assert len(rtl) == len(pys) == len(s.sc.jobs)
    assert rtl[0][1] - rtl[0][0] == SEARCH_ALONE[(nb, A)]
    assert max(abs(x) for x in d) <= (SEARCH_LATE_WITHIN[(nb, A)] if scenario == "late12" else 0), d
