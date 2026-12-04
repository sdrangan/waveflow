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


# -- the array's words: one width limit, the lanes through the generated array utils ---------------------
def test_the_wide_words_width_limit_is_set_once_first_in_the_top():
    """``wf_apint.h`` (ap_int's limit, 4,096 bits) is the generated top's first include at ``Pmax`` 1 -- the
    engine's and a unit's that holds one -- and a ``Pmax`` > 1 top has no prelude (renders as before)."""
    from waveflow.build.composite_gen import composite_top_spec, render_top

    from examples.aoa_detect.search_unit import search_device, unit_top
    from waveflow.simulation.simulation import Simulation

    for mod in (EH.engine(**R4), search_device(8, 16)(name=unit_top(8, 16), sim=Simulation())):
        spec = composite_top_spec(mod, width=int(getattr(mod, "word_bits", 512)))
        incs = [ln for ln in render_top(spec).splitlines() if ln.startswith("#include")]
        assert spec.prelude_includes == ("wf_apint.h",) and incs[:2] == ['#include "wf_apint.h"',
                                                                          '#include "hls_task.h"']
    assert composite_top_spec(EH.engine(word_bits=128), width=128).prelude_includes == ()


def test_the_array_words_lanes_are_lane_types_of_the_traits():
    """At ``Pmax`` 1 the core traits name the words' lane types (``a_lanes`` R x ``a_t``, ``ba_lanes`` C x
    ``ba_t``, ``acc_lanes`` L x ``acc_t``, each at its word's width); at ``Pmax`` > 1 none, and the id as before
    the lanes existed."""
    from waveflow.linalg.formats import systolic_traits

    e = EH.engine(**EC.FED_POINTS["r16c16_512"])
    s = e.array_shape
    lanes = {n: (f.W, w) for n, f, w in e.core_traits.lanes}
    assert lanes == {"a_lanes": (s.AW, (s.XW,)), "ba_lanes": (s.BW, (s.BWD,)), "acc_lanes": (s.ACCW, (2 * s.ACCW * s.L,))}
    centre = EH.engine(word_bits=128)
    assert centre.core_traits.lanes == ()
    assert centre.core_traits.id == systolic_traits(centre.a, centre.b, centre.c, 8 * 4).id
    text = e.core_traits.render()
    assert all(f"struct {n} {{" in text for n in lanes) and "write_array_lane<WBW>" in text


def test_the_lane_utils_are_specialized_at_the_words_widths(tmp_path):
    """``LinalgStep`` generates each lane type's array utils at its word's width (beside any message width
    the element also has): the 16 x 16 fed engine's 384-bit X, 416-bit B and 1,088-bit group words."""
    from waveflow.build.build import BuildConfig

    EH.EngineCodegenStep(name="codegen", cfg=EC.FED_POINTS["r16c16_512"]).run(BuildConfig(root_dir=tmp_path, params={}))
    inc = tmp_path / "include"
    for hdr, width in (("complex__fixed12_4_array_utils.h", 384), ("complex__fixed13_5_array_utils.h", 416),
                       ("complex__fixed34_18_array_utils.h", 1088)):
        assert f"struct write_array_elem_impl<{width}>" in (inc / hdr).read_text(encoding="utf-8"), hdr
    assert (inc / "wf_apint.h").is_file()


def test_the_python_lanes_are_the_array_utils_and_round_trip_wide_sums():
    """``pack_groups`` / ``unpack_groups`` (``write_array`` / ``read_array``) round-trip 34-bit lanes -- a lane's
    two parts wider than a ``uint64`` -- and a group word's sums come back exact."""
    import numpy as np

    from waveflow.linalg.array_protocol import ArrayModel, group_sums
    from waveflow.linalg.lanes import pack_groups, unpack_groups

    rng = np.random.default_rng(3)
    re, im = (rng.integers(-(1 << 33), 1 << 33, (5, 16)) for _ in range(2))
    back = unpack_groups(pack_groups(re, im, 34), 34, 16)
    assert (back[0] == re).all() and (back[1] == im).all()
    s = EH.engine(**EC.FED_POINTS["r16c16_512"]).array_shape
    sums = rng.integers(-(1 << 33), 1 << 33, (2, s.R, s.C))
    words = ArrayModel(s).group_words(sums[0], sums[1])
    gr, gi = group_sums(s, words)
    assert (gr[0] == sums[0][0, :s.L]).all() and (gi[0] == sums[1][0, :s.L]).all()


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
    mods = {"r4c4": lambda: ES.engine_module("r4c4", "none"), "r16c16": lambda: ES.engine_module("r16c16", "none")}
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


def test_the_array_is_priced_per_element_as_implemented():
    """The array's model (``models/systolic_array``, fitted on the five implemented arrays, Vivado 2025.1): four
    DSPs an element exactly, and the record's predictions are the filed coefficients' (recomputed)."""
    from waveflow.linalg import cost

    _AR, rec = _res()
    impl = {n: p for n, p in rec["points"].items() if "impl" in p}
    assert set(impl) == {"r4c4", "r8c8", "r16c16", "unit_a8", "unit_a16"}
    for n, p in impl.items():
        sh = p["shape"]
        arr = type("A", (), {k: sh[k] for k in ("R", "C", "L", "AW", "BW", "ACCW")})()
        pred = cost.array_resource_model().predict(arr)
        assert pred == p["impl"]["array"]["predicted"], n
        assert pred["dsp"] == p["impl"]["array"]["dsp"] == 4 * sh["R"] * sh["C"], n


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
def test_the_width_header_refuses_to_come_late(tmp_path):
    """``wf_apint.h`` after a ``<ap_int.h>`` stops the compile (the limit is fixed by then); first, a
    1,088-bit word compiles -- with the Vitis 2025.1 headers, as C simulation compiles."""
    import shutil
    import subprocess

    from waveflow.linalg.build import body_path

    inc = toolchain.find_vitis_include_dir()
    cxx = shutil.which("g++")
    if inc is None or cxx is None:
        pytest.skip("the Vitis headers or g++ not found")
    shutil.copy(body_path("wf_apint.h"), tmp_path / "wf_apint.h")
    late = tmp_path / "late.cpp"
    late.write_text('#include <ap_int.h>\n#include "wf_apint.h"\nint main() { return 0; }\n', encoding="utf-8")
    first = tmp_path / "first.cpp"
    first.write_text('#include "wf_apint.h"\n#include <ap_int.h>\nint main() { ap_uint<1088> w = 1; return int(w[0]) - 1; }\n',
                     encoding="utf-8")
    flags = ["-std=c++14", "-fsyntax-only", f"-I{tmp_path}", f"-I{inc}"]
    bad = subprocess.run([cxx, *flags, str(late)], capture_output=True, text=True)
    assert bad.returncode != 0 and "must come before the first" in bad.stderr
    good = subprocess.run([cxx, *flags, str(first)], capture_output=True, text=True)
    assert good.returncode == 0, good.stderr[-2000:]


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
