"""The fed systolic engine (``plans/systolic_engine_fed.md``): wide input words (256 and 512 bits), the
Gram matrix's block read once (``MatmulOp.GRAM``) and long panels (``Kmax`` 256) -- each an option that
leaves today's engine unchanged (its generated tops byte-identical: ``tests/build/test_system_top_unchanged.py``;
its own gates in ``tests/examples/test_systolic.py``).

* fast: the command rules (``GRAM`` needs ``a == b``, ``n = m`` and no ``keep_a``); the operand order (one
  burst a panel); the A loader's word rate; pysim -- the tasks and the flat model -- bit-exact on the
  ``fed`` workload at both gate points and at the centre with ``a == b``, the flat model within 3 % of
  the tasks; the fed search in pysim;
* ``-m vitis``: the bodies under C simulation (``engine_csim``, Vitis HLS 2025.1) against the model --
  today's engine on its ``test`` workload, the fed engine on ``fed`` at both points;
* ``-m xsi``: the harness through ``compare`` (RTL against pysim, word for word) at both points, and the
  emitter search on the fed engine at RTL (xsim 2025.1): its cycles exactly, pysim within 3 %.
"""
from __future__ import annotations

import json

import pytest

from examples.systolic import aoa_points as AP
from examples.systolic import engine_csim as EC
from examples.systolic import engine_harness as EH
from waveflow.linalg.matmul import MatmulOp, stored_shape
from waveflow.linalg.message import Status
from waveflow.linalg.systolic_engine import command, command_status, operand_order
from waveflow.toolchain import toolchain

AB = dict(a=EH.reg(12, 4), b=EH.reg(12, 4))


def test_gram_command_rules():
    lim = dict(Mmax=16, Kmax=256, Nmax=256, Pmax=1, R=16, C=16)
    gram = command(1, MatmulOp.GRAM, 16, 256, 16)
    assert command_status(gram, **lim, same_ab=True) == Status.OK
    assert command_status(gram, **lim) == Status.BAD_OP              # A and B in two formats
    assert command_status(command(1, MatmulOp.GRAM, 16, 256, 32), **lim, same_ab=True) == Status.BAD_DIMS
    assert command_status(command(1, MatmulOp.GRAM, 16, 8, 16, keep_a=True), **lim,
                          same_ab=True) == Status.BAD_DIMS
    assert command_status(command(1, MatmulOp.MUL_AH, 16, 257, 16), **lim) == Status.BAD_DIMS
    assert stored_shape(MatmulOp.GRAM, 16, 256) == (256, 16)          # stored as A^H's A: k x m


def test_gram_is_one_burst_a_panel():
    c = command(1, MatmulOp.GRAM, 16, 8, 16, npanels=3, nb=2)
    assert operand_order(c) == [("A", ob, p) for ob in range(2) for p in range(3)]


def test_the_a_loader_takes_a_word_a_cycle_only_when_wide_and_transposed():
    """At 512 bits (16 values a word) a transposed block of m = 16 lands a word a cycle: 256 x 16 in
    256 cycles; MUL keeps a value a cycle (a word's values share a row of X), and so does 128 bits."""
    wide = EH.engine(**EC.FED_POINTS["r16c16_512"]).load_a
    assert wide.a_load_cycles(MatmulOp.GRAM, 16, 256) == 256
    assert wide.a_load_cycles(MatmulOp.MUL_AH, 16, 256) == 256
    assert wide.a_load_cycles(MatmulOp.MUL, 16, 16) == 256
    today = EH.engine(word_bits=128).load_a
    assert today.a_load_cycles(MatmulOp.MUL_AH, 8, 8) == 64


def _pysim(cfg, kind, pysim="tasks"):
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness

    root = Path(tempfile.mkdtemp())
    s = harness(EH.engine(**cfg, pysim=pysim), workload=kind, n_cycles=400_000)
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    return s.sim.env.now / s.clock().period, golden_mismatches(root / "traces", s.golden_outputs())


@pytest.mark.parametrize("point", ["centre_ab", *EC.FED_POINTS])
def test_fed_pysim_is_exact_and_flat_times_like_the_tasks(point):
    cfg = dict(word_bits=128, **AB) if point == "centre_ab" else EC.FED_POINTS[point]
    t_tasks, bad = _pysim(cfg, "fed")
    t_flat, bad_flat = _pysim(cfg, "fed", "flat")
    assert not bad and not bad_flat, (bad, bad_flat)
    assert abs(t_flat - t_tasks) <= 0.03 * t_tasks, (t_flat, t_tasks)


def test_pysim_builds_no_word_of_the_array(monkeypatch):
    """The engine's task-level pysim (the default at ``Pmax`` 1) runs the fed workload exactly with the lane
    packing and the edge words out of reach: bit-level words are for the vectors and the gates, not pysim."""
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness
    from waveflow.linalg import array_protocol as AP

    def refuse(*_a, **_k):
        raise AssertionError("pysim built an array word")

    from waveflow.linalg import systolic_engine as SE

    for name in ("pack_groups", "unpack_groups", "edge_words", "decode_edge", "feed_steps", "group_sums"):
        monkeypatch.setattr(AP, name, refuse)
    for name in ("pack_groups", "unpack_groups"):
        monkeypatch.setattr(SE, name, refuse)
    root = Path(tempfile.mkdtemp())
    s = harness(EH.engine(**EC.FED_POINTS["r8c8_256"]), workload="fed", n_cycles=400_000)
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    assert not golden_mismatches(root / "traces", s.golden_outputs())


def test_the_fed_workload_has_gram_only_with_one_format():
    ops = {int(j["op"]) for j in EH.engine(word_bits=128).jobs("fed")}
    assert MatmulOp.GRAM not in ops
    ops = {int(j["op"]) for j in EH.engine(word_bits=128, **AB).jobs("fed")}
    assert MatmulOp.GRAM in ops


# -- the RTL-measured search (examples/systolic/aoa_points.json) ----------------------------------------
def _fed_run():
    data = json.loads(AP.OUT.read_text(encoding="utf-8"))
    return data["r16c16l16_fed"]


def test_the_fed_search_was_measured_exact_and_in_the_target():
    """At RTL (xsim 2025.1) the fed engine's search -- the Gram matrix (GRAM, k = 256 in one panel) and
    the scan -- back to back within the plan's 1,200 cycles, against 5,160 as built: 566 with the array as
    RTL (``plans/systolic_core_v2.md``; 612 on the HLS core); pysim within 3 %."""
    fed = _fed_run()
    pair = fed["runs"]["aoa_pair"]
    assert pair["ok"]
    ends = pair["ends"]
    search = ends[3] - ends[1]
    assert search == 566 and search <= 1200, search
    assert abs(pair["pysim_cycles"] - ends[-1]) <= 0.03 * ends[-1], (pair["pysim_cycles"], ends)


# -- the toolchain gates ------------------------------------------------------------------------------
def _tool(tmp_path_factory, name, need_vivado=True):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if need_vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the XSI gate needs it")
    return tmp_path_factory.mktemp(name)


@pytest.mark.vitis
@pytest.mark.parametrize("point", ["today", *EC.FED_POINTS])
def test_csim_bodies_match_the_model(tmp_path_factory, point):
    root = _tool(tmp_path_factory, f"csim_{point}", need_vivado=False)
    cfg, kind = (dict(word_bits=128), "test") if point == "today" else (EC.FED_POINTS[point], "fed")
    r = EC.run(cfg, kind, root)
    want = EH.engine(**cfg).golden(kind)
    assert r["m_status"] == len(want["m_status"])


def _run(dag, root, through):
    res = dag.run(EH.build_config(root), through=through)
    bad = {k: r.message[-2000:] for k, r in res.items() if not r.success}
    assert not bad, bad


@pytest.mark.xsi
@pytest.mark.parametrize("point", list(EC.FED_POINTS))
def test_xsi_fed_engine_is_exact(tmp_path_factory, point):
    root = _tool(tmp_path_factory, f"fed_{point}")
    _run(EH.build_dag(EC.FED_POINTS[point], workload="fed"), root, "compare")


@pytest.mark.xsi
def test_xsi_fed_search_cycles(tmp_path_factory):
    """The search on the fed engine at RTL: bit-exact (``compare``), each command's end exactly as
    measured (:data:`FED_SEARCH_ENDS`, xsim 2025.1), pysim within 3 %."""
    root = _tool(tmp_path_factory, "fed_search")
    cfg = {**AP.SEARCH, **AP.FED}
    dag, mod = AP.build_dag(cfg, ("aoa_pair",))
    _run(dag, root, "aoa_pair_compare")
    from examples.systolic.systolic_measure import _cycles, _job_ends

    work = root / EH.WORK_DIR / f"aoa_pair_{AP.top('aoa_pair')}"
    ends = _job_ends(mod.golden("aoa_pair")["s_out"], _cycles(work / "xsi_run" / "vectors", "s_out"), 2)
    assert ends == FED_SEARCH_ENDS
    pysim = json.loads((work / "pysim.json").read_text(encoding="utf-8"))["cycles"]
    assert abs(pysim - ends[-1]) <= 0.03 * ends[-1], (pysim, ends)


#: The fed search's four command ends at RTL (aoa_pair: Gram, scan, Gram, scan; xsim 2025.1), with the array
#: as RTL (plans/systolic_core_v2.md, Phase 2a, 2026-12-03); the HLS core's were [590, 1136, 1202, 1748].
FED_SEARCH_ENDS = [604, 1127, 1170, 1693]


# -- the cost model and the timing records at the fed points (examples/systolic/fed_points.json) ------
def _fed_points():
    from examples.systolic import fed_measure as FM

    return FM, json.loads(FM.OUT.read_text(encoding="utf-8"))


def test_the_cost_model_counts_the_fed_points_exactly():
    """csynth 2025.1 at the five fed points: DSP and BRAM18 counted exactly by the engine's model
    (the binding's cheapest block shape, the ``A`` loader's copy), recomputed here, not read back."""
    FM, rec = _fed_points()
    assert rec["tool"] == "2025.1" and len(rec["points"]) == 5
    for name, p in rec["points"].items():
        pred = FM.predict(name)
        assert (pred["dsp"], pred["bram"]) == (p["csynth"]["dsp"], p["csynth"]["bram"]), name
        assert pred == p["model"], name
        assert p["csynth"]["est_clock_ns"] <= 4.0, name


def test_the_fitted_terms_at_the_fed_points_are_scored_once():
    """LUT and FF are fitted on the 23 calibration points (and the RTL array's two tasks on the engines of
    ``plans/systolic_core_v2.md``) and not refitted here: scored once at the fed points, each error recomputed.
    DSP and BRAM exact and FF within the engine's 10 % target (plans/calib_2025_1.md); LUT **misses**, 14.3 % on
    the mean, since the array left csynth at ``Pmax`` 1: the A loader at 256 and 512-bit words, fitted on the
    sweep's 64 and 128, is a third of csynth's there (as it was), hidden before by the HLS core's 150 k LUT."""
    FM, rec = _fed_points()
    for name, p in rec["points"].items():
        pred, meas = FM.predict(name), p["csynth"]
        for c in ("lut", "ff"):
            assert (pred[c] - meas[c]) / meas[c] == pytest.approx(p["model_error"][c], abs=1e-4), name
    s = rec["score"]
    assert s["met"] == {"dsp_bram": True, "lut_ff": False}
    assert s["ff"]["mean"] <= FM.MEAN_TARGET < s["lut"]["mean"] == pytest.approx(0.1426, abs=1e-4)
    for name in ("r8c8_256", "r16c16_512"):        # the miss is the A loader's at the wide words
        t = rec["points"][name]["tasks"]
        assert t["systolic_engine_load_a_task"]["model"]["lut"] < 0.35 * t["systolic_engine_load_a_task"]["csynth"]["lut"]
        for task in ("systolic_engine_array_feed_task", "systolic_engine_collect_acc_task"):
            m, c = t[task]["model"]["lut"], t[task]["csynth"]["lut"]
            assert abs(m - c) <= 0.10 * c, (name, task)


@pytest.mark.parametrize("point, panel", [("r8c8_256", 290), ("r16c16_512", 290)])
def test_the_feeders_phase_is_calibrated_at_the_fed_points(point, panel):
    """The panel phase of the RTL array's feeder (``EngineFeed``) fitted at RTL at each fed point
    (``fed_measure calibrate``, xsim 2025.1) and filed by identity: a 288-step panel (256 steps and the
    32-step run-out) is 2 + 1.00 steps at both, exact on all 18 panels (``plans/systolic_core_v2.md``,
    Phase 2a; the HLS core's was 6 and 5 + 1.00 steps)."""
    from waveflow.linalg.systolic_engine import EngineFeed

    feed = EH.engine(**EC.FED_POINTS[point]).core
    assert type(feed) is EngineFeed
    assert round(feed.panel.predict(steps=288)["panel"]) == panel
