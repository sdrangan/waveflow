"""The search and check units on the buffer pool (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole DUT*):
each job's slot a buffer -- its block at ``(buffer / NB) * NW`` in its bank -- and no header read (a held buffer
is never overwritten, so a result is never LATE).  The bodies' ``POOL`` flag (``src/aoa_search_seq_task.h``,
``src/aoa_check_unit_task.h``); the ring's instantiations render as before.

* fast: the pool's tops and tasks;
* ``-m vitis``: csynth of each pool top (``xczu48dr``, 4 ns);
* ``-m xsi`` (xsim 2025.1): ``check_system`` / ``search_system``'s pool scenarios (``alone12p``: four jobs, each
  alone; ``values12p``: 24 back to back), both bank shapes and (the search unit) both sides, R = 2 -- every
  result the golden's, ``compare`` clean, and each job's time: without the header read a check takes 24 cycles
  less than the ring's job (Part C's 357 / 661 at 2 x 512 / 4 x 256), a search 1 less.  pysim charges the
  check unit's saving (``units.POOL_CHECK_SAVED_CYCLES``, from cache v7), so its every result is the RTL's;
  the search unit's model keeps the ring's tail, so back to back each result is a cycle a job more ahead of
  pysim (``POOL_SEARCH_SAVED_CYCLES`` is charged only by the study's analytic model, ``SearchUnit.done_at``).
"""
from __future__ import annotations

import json

import numpy as np
import pytest

C = 12
#: A job alone on the ring (Part C, ``late12``'s first job; xsim 2025.1): by unit, bank count (and side).
#: The search unit's since the engine's array is RTL (``plans/systolic_core_v2.md``, Phase 2a, 2026-12-03: 2,036,
#: 4,557, 2,340 and 4,646 before).
RING_ALONE = {("check", 2, None): 357, ("check", 4, None): 661, ("search", 2, 16): 2064, ("search", 2, 8): 4575,
              ("search", 4, 16): 2368, ("search", 4, 8): 4664}
#: What a job saves on the pool, measured (xsim 2025.1): the check unit's header read after its block (its tail
#: on the ring, ``units.CHECK_TAIL_CYCLES_C12``, includes it), and the search unit's (hidden behind the engine
#: but a cycle).  The units' constants, which the test holds to the measurement.
SAVING = {"check": 24, "search": 1}
#: What pysim already charges of it: the check unit's tail on the pool is the ring's less its saving
#: (``CheckUnit``, ``units.POOL_CHECK_SAVED_CYCLES``); the search unit's pysim keeps the ring's tail.
PYSIM_CHARGES = {"check": True, "search": False}
POINTS = [("check", nb, None) for nb in (2, 4)] + [("search", nb, A) for nb in (2, 4) for A in (16, 8)]


def _pid(p):
    unit, nb, A = p
    return f"{unit}_{nb}b" + ("" if A is None else f"_a{A}")


@pytest.mark.parametrize("nb", [2, 4])
def test_the_pools_unit_tops_and_tasks(nb):
    from examples.aoa_detect.search_unit import search_device
    from examples.aoa_detect.units import check_device
    from waveflow.simulation.simulation import Simulation

    k = check_device(nb, 2, C, "pool")(name="k", sim=Simulation())
    assert k.cpp_kernel_name == f"aoa_check_c12_{nb}b_r2_pool"
    t = k.unit.kernel_task()
    assert t.task_fn == "aoa_check_unit_pool_task" and len(t.template_args) == 11      # no header address
    s = search_device(2, 16, (), nb, C, "pool")(name="s", sim=Simulation())
    assert s.cpp_kernel_name == f"aoa_srch_c12_{nb}b_r2_pool"
    t = s.seq.kernel_task()
    assert t.task_fn == "aoa_search_seq_nb_pool_task" and len(t.template_args) == 13
    ring = check_device(nb, 8, C)(name="r", sim=Simulation())
    assert ring.unit.kernel_task().task_fn == "aoa_check_unit_task"                   # the ring's, as it was


@pytest.mark.vitis
@pytest.mark.parametrize("point", POINTS, ids=_pid)
def test_the_pools_unit_closes(point):
    """csynth of the pool's top under 4 ns (Vitis HLS 2025.1): 2.920 ns, as the ring's."""
    from examples.aoa_detect import check_build as kb
    from examples.aoa_detect import search_build as sb
    from examples.aoa_detect.search_unit import unit_top
    from waveflow.toolchain import toolchain
    from waveflow.utils.csynthparse import synth_target

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    unit, nb, A = point
    if unit == "check":
        rdir = kb.report_dir(nb, C, 2, "pool")
        if not (rdir / "csynth.xml").exists():
            kb.csynth(nb, C=C, R=2, store="pool")
    else:
        top = unit_top(2, A, (), nb, C, "pool")
        root = sb.root_of(A, nb, C)
        rdir = root / f"{top}_proj" / "solution1" / "syn" / "report"
        if not (rdir / "csynth.xml").exists():
            from waveflow.build.composite_gen import tcl_path

            sb.generate(root, 2, A, (), nb, C, "pool")
            toolchain.run_vitis_hls(tcl_path(root, top), work_dir=root, capture_output=True)
    t = synth_target(rdir)
    assert t["estimated_period_ns"] < 4.0, t


@pytest.fixture(scope="module")
def runs():
    from examples.aoa_detect import check_build as kb
    from examples.aoa_detect import search_build as sb
    from examples.aoa_detect.check_system_build import RUNS_POOL_C12 as KRUNS
    from examples.aoa_detect.check_system_build import build_dag as kdag
    from examples.aoa_detect.check_system_build import work_of as kwork
    from examples.aoa_detect.search_system_build import RUNS_POOL_C12 as SRUNS
    from examples.aoa_detect.search_system_build import build_dag as sdag
    from examples.aoa_detect.search_system_build import work_of as swork
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    want = set(RUN_IDS)
    for nb in sorted({r[1] for r in RUN_IDS}):
        dag, prefixes = kdag(nb, [r for r in KRUNS if r[0] == nb], C=C)
        for (_nb, sc), p in prefixes.items():
            if ("check", nb, None, sc) not in want:
                continue
            res = dag.run(BuildConfig(root_dir=kb.root_of(nb, C), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}compare: {bad}")
            out[("check", nb, None, sc)] = kwork(nb, sc, C=C)
        for A in sorted({r[2] for r in RUN_IDS if r[0] == "search" and r[1] == nb}):
            root = sb.root_of(A, nb, C)
            dag, prefixes = sdag(SRUNS, A=A, opts=(), n_banks=nb, C=C)
            for sc, p in prefixes.items():
                if ("search", nb, A, sc) not in want:
                    continue
                res = dag.run(BuildConfig(root_dir=root, params={}), through=f"{p}compare")
                bad = {k: r.message for k, r in res.items() if not r.success}
                if bad:
                    pytest.fail(f"{p}compare: {bad}")
                out[("search", nb, A, sc)] = swork(sc, root, A=A, opts=(), n_banks=nb, C=C)
    return out


def _system(unit, nb, A, sc):
    if unit == "check":
        from examples.aoa_detect import check_system as m

        return m, m.check_system(sc, nb, C)
    from examples.aoa_detect import search_system as m

    return m, m.search_system(sc, A=A, opts=(), n_banks=nb, C=C)


#: The gate's runs: each pool unit at the paper's point (two banks, 16 x 16) on ``alone12p`` (each job alone:
#: the header read it saves, exactly).  A test checks that nothing broke; four banks, 8 x 8 and ``values12p``
#: were measured, re-run by hand with ``python -m examples.aoa_detect.check_system_build`` and
#: ``search_system_build`` (AGENTS.md, Tests); the values are gated on the ring's units at C = 12
#: (``test_aoa_readers_c12.py``).
RUN_IDS = [("check", 2, None, "alone12p"), ("search", 2, 16, "alone12p")]


def _rid(r):
    return _pid(r[:3]) + "-" + r[3]


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUN_IDS, ids=_rid)
def test_the_pools_unit_answers_as_the_golden(runs, run):
    """Every result the golden's (never LATE), ``compare`` clean."""
    from waveflow.utils.burst_io import read_burst_bundle

    work = runs[run]
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    m, s = _system(*run)
    res = np.concatenate([np.asarray(b, np.uint64).reshape(-1, 2)
                          for b in read_burst_bundle(work / "xsi_run" / "vectors" / "res")])
    m.check(res, s.sc, where="XSI: ")
    assert len(s.sc.jobs) == {"alone12p": 4, "values12p": 2 * C}[run[3]]


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUN_IDS, ids=_rid)
def test_each_pool_job_saves_its_header_read(runs, run):
    """Alone, each job takes the ring's time less :data:`SAVING`, exactly.  Against pysim, exactly: the check
    unit's every result where pysim puts it (pysim charges the saving); the search unit's i-th result
    ``SAVING`` cycles ahead alone, ``(i + 1) * SAVING`` back to back (pysim keeps the ring's tail)."""
    from examples.aoa_detect.units import POOL_CHECK_SAVED_CYCLES, POOL_SEARCH_SAVED_CYCLES

    assert SAVING == {"check": POOL_CHECK_SAVED_CYCLES, "search": POOL_SEARCH_SAVED_CYCLES}
    unit, nb, A, sc = run
    m, s = _system(*run)
    rtl = m.rtl_job_cycles(runs[run], s)
    s.run()
    pys = m.pysim_job_cycles(s)
    assert len(rtl) == len(pys) == len(s.sc.jobs)
    if sc == "alone12p":
        assert [b - a for a, b in rtl] == [RING_ALONE[(unit, nb, A)] - SAVING[unit]] * len(rtl)
    d = [r[1] - p[1] for r, p in zip(rtl, pys)]
    if PYSIM_CHARGES[unit]:
        want = [0] * len(d)
    elif sc == "alone12p":
        want = [-SAVING[unit]] * len(d)
    else:
        want = [-(i + 1) * SAVING[unit] for i in range(len(d))]
    assert d == want, d
