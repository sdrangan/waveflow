"""The systolic engine's array as RTL (``plans/systolic_core_v2.md``): at ``Pmax`` 1 the processing elements
are hand-written Verilog beside the HLS (``waveflow/build/rtl/systolic_array.v``), fed by ``EngineFeed`` and
collected by ``EngineCollectAcc``; at ``Pmax`` > 1 the HLS core as it was.  The option ``hls_array`` puts the
RTL's C++ model in its place (what C simulation runs).  The scaling options of ``plans/aoa_devices_rtl.md``
(``no_store``, ``systolic_drain``, ``free_run``) and the probe ``hls_rows`` are retired.

* fast: which array an engine gets and its structure (the wrapper joins the array's two streams inside, so
  the engine's pins are unchanged); the model option and the refusals; pysim through the tasks bit-exact
  at the array's sizes; the Phase 1 record (``examples/systolic/core_v2.json``) -- every build exact at RTL,
  the targets met in every placement, the timing flat from 4 x 4 to 32 x 32;
* ``-m vitis``: the C++ model (``hls_array``) under C simulation against the model, at 4 x 4 and 16 x 16;
* ``-m xsi``: the RTL array at 4 x 4 and the C++ model synthesized at 8 x 8, through ``compare``.
"""
from __future__ import annotations

import json

import pytest

from examples.systolic import engine_csim as EC
from examples.systolic import engine_harness as EH
from examples.systolic import engine_scale as ES
from waveflow.linalg.systolic_engine import (
    CORE_OPTIONS,
    EngineArrayHls,
    EngineCollectAcc,
    EngineCore,
    EngineFeed,
    SystolicArray,
    SystolicEngine,
    with_core_options,
)
from waveflow.toolchain import toolchain

AB = dict(a=EH.reg(12, 4), b=EH.reg(12, 4))
R4 = dict(Mmax=16, Kmax=256, Nmax=256, Pmax=1, R=4, C=4, L=4, word_bits=128, **AB)


def _hls(cfg):
    return EH.engine(**cfg, cls=with_core_options(SystolicEngine, "hls_array"))


@pytest.mark.parametrize("cfg", [R4, EC.FED_POINTS["r8c8_256"], EC.FED_POINTS["r16c16_512"]])
def test_pmax_one_has_the_rtl_array(cfg):
    from waveflow.build.composite_gen import composite_top_spec

    e = EH.engine(**cfg)
    assert e.array_kind == "rtl" and type(e) is SystolicEngine
    assert type(e.core) is EngineFeed and type(e.collect) is EngineCollectAcc
    assert isinstance(e.array, SystolicArray) and list(e.rtl_mods.values()) == [e.array]
    spec = composite_top_spec(e, width=int(e.word_bits))
    assert spec.joined == ("feed", "sums") and spec.rtl_top == "systolic_engine_top"
    assert [p.name for p in spec.pin_ports] == ["s_in", "s_out", "m_status"]     # the engine's pins
    assert e.core.kernel_task().task_fn == "systolic_engine_array_feed_task"
    assert len(e.core.kernel_task().template_args) == 11


def test_pmax_above_one_keeps_the_hls_core():
    e = EH.engine(word_bits=128)                       # the centre: Pmax 4
    assert e.array_kind == "core" and type(e.core) is EngineCore and not getattr(e, "rtl_mods", None)
    assert e.core.kernel_task().task_fn == "systolic_engine_core_task"
    assert len(e.core.kernel_task().template_args) == 11  # no GID, no OPT: the core as it was


def test_the_model_option_and_the_refusals():
    e = _hls(R4)
    assert e.array_kind == "hls" and isinstance(e.array_t, EngineArrayHls) and not getattr(e, "rtl_mods", None)
    assert set(CORE_OPTIONS) == {"hls_array"}
    for retired in ("no_store", "systolic_drain", "free_run", "hls_rows", "rtl_array"):
        with pytest.raises(ValueError, match="unknown core options"):
            with_core_options(SystolicEngine, retired)
    with pytest.raises(ValueError, match="hls_array models the RTL array"):
        _hls(dict(word_bits=128))                      # Pmax 4
    with pytest.raises(ValueError, match="form 4"):
        EH.engine(**{**R4, "form": 3})


def _pysim(cfg, kind):
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness

    root = Path(tempfile.mkdtemp())
    s = harness(EH.engine(**cfg), workload=kind, n_cycles=400_000)
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    return golden_mismatches(root / "traces", s.golden_outputs())


@pytest.mark.parametrize("cfg", [R4, EC.FED_POINTS["r8c8_256"], EC.FED_POINTS["r16c16_512"]],
                         ids=["r4c4", "r8c8", "r16c16"])
def test_pysim_through_the_array_is_exact(cfg):
    """The feeder's edge words, the array's exact sums at its RTL schedule, the collector's rounding:
    every output the golden's on the ``fed`` workload (GRAM, MUL_AH at full Kmax, keep_a, kp = 1)."""
    assert _pysim(cfg, "fed") == []


# -- the Phase 1 record (examples/systolic/core_v2.json; Vitis HLS / Vivado / xsim 2025.1) ----------------
def _record():
    from examples.systolic import engine_scale as ES

    return json.loads(ES.V2_OUT.read_text(encoding="utf-8"))


def test_every_phase1_build_was_bit_exact_at_rtl():
    rec = _record()
    for kind in ("engine", "unit"):
        for k, r in rec[kind].items():
            assert r["compare_ok"] is True, k


def _wns(rec, name):
    return {r: v["wns_ns"] for r, v in rec[name]["impl"]["runs"].items()}


def test_the_rtl_array_met_the_targets_in_every_placement():
    """Out of context at 4 ns (Vivado 2025.1): Default >= +0.15 ns and every placement >= +0.10 ns, the
    engine and the unit at 8 x 8 and 16 x 16 -- where the HLS core with its store compiled out failed."""
    rec = _record()
    for kind, names in (("engine", ("r8c8_rtl", "r16c16_rtl")), ("unit", ("unit_a8_rtl", "unit_a16_rtl"))):
        for name in names:
            w = _wns(rec[kind], name)
            assert set(w) == {"default", "alt", "net", "explore"}, name
            assert w["default"] >= 0.15 and min(w.values()) >= 0.10, (name, w)
    assert min(_wns(rec["engine"], "r16c16_ns").values()) < 0          # the baseline did not
    assert min(_wns(rec["unit"], "unit_a16_ns").values()) < 0


def test_the_timing_is_flat_from_4x4_to_32x32():
    eng = _record()["engine"]
    default = [eng[f"r{n}c{n}_rtl"]["impl"]["runs"]["default"]["wns_ns"] for n in (4, 8, 16, 32)]
    assert default == [0.363, 0.408, 0.364, 0.307]
    assert eng["r32c32_rtl"]["impl"]["runs"]["default"]["dsp"] == 4114     # 32 x 32 fits the part


# -- the cost model (examples/systolic/array_resources.json; csynth / Vivado 2025.1) ----------------------
def _res():
    from examples.systolic import array_resources as AR

    return AR, json.loads(AR.RECORD.read_text(encoding="utf-8"))


def test_the_array_tasks_models_price_what_the_record_holds():
    """The feeder and the collector, each point's csynth against the filed models (recomputed): DSPs exact
    everywhere, LUT and FF within the engine's 10 % on the mean, the fed points held out."""
    import statistics

    from waveflow.calib.module_key import walk_modules
    from waveflow.linalg import cost

    AR, rec = _res()
    roles = {n: p["role"] for n, p in rec["points"].items()}
    assert {n for n, r in roles.items() if r == "held"} == set(AR.FED_POINTS)
    mods = {"r4c4": lambda: ES.engine_module("r4c4", "none"), "r16c16": lambda: ES.engine_module("r16c16", "none"),
            "r32c32": lambda: ES.engine_module("r32c32", "none")}
    for n, make in mods.items():
        comps = {type(c).__name__: c for _p, c, _i in walk_modules(make())}
        for task, cls in (("systolic_engine_array_feed_task", "EngineFeed"),
                          ("systolic_engine_collect_acc_task", "EngineCollectAcc")):
            pred = type(comps[cls]).get_rm(cost.platform()).predict(comps[cls])
            want = rec["points"][n]["tasks"][task]["predicted"]
            assert {c: int(pred.get(c, 0)) for c in want} == want, (n, task)
    for task in cost.ARRAY_TASKS:
        errs = rec["errors"][task]
        assert all(e["dsp"] == 0 for e in errs.values()), task
        for c in ("lut", "ff"):
            assert statistics.mean(abs(e[c]) for e in errs.values()) <= 0.10, (task, c)


def test_a_composed_estimate_of_an_rtl_engine_is_its_kernel_price():
    """``add_rm`` then ``compose`` counts the RTL array once, in the engine's own share (``compose`` walks
    ``sub_comps``, which the array is not), as the kernel's class model does."""
    from waveflow.calib.resource_model import compose
    from waveflow.hw.hw_module import HwModule
    from waveflow.linalg import cost

    e = EH.engine(**EC.FED_POINTS["r16c16_512"])
    kernel = dict(type(e).get_rm(cost.platform()).predict(e))
    HwModule._RM_CACHE.clear()
    e.add_rm(cost.platform())
    est = compose(e)
    assert {c: est.total[c] for c in ("lut", "ff", "dsp", "bram")} == {c: kernel[c] for c in ("lut", "ff", "dsp", "bram")}
    assert kernel["dsp"] == 20 + 4 * 16 * 16                     # the HLS part's 20 and four an element


# -- the toolchain gates ------------------------------------------------------------------------------
def _tool(tmp_path_factory, name, need_vivado=True):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if need_vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the XSI gate needs it")
    return tmp_path_factory.mktemp(name)


@pytest.mark.vitis
@pytest.mark.parametrize("point", ["r4c4", "r16c16_512"])
def test_csim_the_array_model_matches_the_model(tmp_path_factory, point):
    root = _tool(tmp_path_factory, f"csim_{point}", need_vivado=False)
    cfg = R4 if point == "r4c4" else EC.FED_POINTS[point]
    r = EC.run(cfg, "fed", root)                 # every word against the model's, counts first
    assert r["m_status"] == len(EH.engine(**cfg).golden("fed")["m_status"])


@pytest.mark.xsi
@pytest.mark.parametrize("point, model", [("r4c4", False), ("r8c8_256", True)], ids=["rtl_r4c4", "hls_r8c8"])
def test_xsi_the_array_is_exact(tmp_path_factory, point, model):
    root = _tool(tmp_path_factory, f"array_{point}")
    cfg = R4 if point == "r4c4" else EC.FED_POINTS[point]
    if model:
        cfg = dict(cfg, cls=with_core_options(SystolicEngine, "hls_array"))
    res = EH.build_dag(cfg, workload="fed", n_cycles=600_000).run(EH.build_config(root), through="compare")
    bad = {k: r.message[-2000:] for k, r in res.items() if not r.success}
    assert not bad, bad
