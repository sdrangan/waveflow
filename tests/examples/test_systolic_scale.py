"""The systolic engine's scaling options (``waveflow.linalg.systolic_engine.CORE_OPTIONS``;
``plans/aoa_devices_rtl.md``, "the engine's timing against the array's size"): ``no_store``,
``systolic_drain``, ``free_run``, each off by default.

* fast: an engine without options is the engine as it was (its core's template arguments, its module
  identity, its steps); an option is a bit of the core's ``OPT``, moves the core's identity and nothing
  else's, and is refused where it cannot apply; pysim is exact with every option set (tasks and flat);
  the systolic unit takes them;
* ``-m vitis``: each option, and all three, bit-exact under C simulation against the model;
* ``-m xsi``: every option at RTL, bit-exact through ``compare``.
"""
from __future__ import annotations

import pytest

from examples.systolic import engine_csim as EC
from examples.systolic import engine_harness as EH
from waveflow.linalg.systolic_engine import (
    CORE_OPTIONS,
    SystolicEngine,
    with_core_options,
)
from waveflow.simulation.simulation import Simulation
from waveflow.toolchain import toolchain

ALL = ("free_run", "no_store", "systolic_drain")
AB = dict(a=EH.reg(12, 4), b=EH.reg(12, 4))


def _eng(cfg, *opts):
    return EH.engine(**cfg, cls=with_core_options(SystolicEngine, *opts))


@pytest.mark.parametrize("cfg", [dict(word_bits=128), EC.FED_POINTS["r8c8_256"], EC.FED_POINTS["r16c16_512"]])
def test_without_options_the_core_is_as_it_was(cfg):
    """No option: the same class, eleven template arguments (no ``GID``, no ``OPT``), no options on the
    core instance (so its module identity is unchanged), and today's run-out."""
    assert with_core_options(SystolicEngine) is SystolicEngine
    e = EH.engine(**cfg)
    assert type(e) is SystolicEngine and e.core_options == () and "core_options" not in vars(e.core)
    assert len(e.core.kernel_task().template_args) == 11
    L, R, C = int(e.L), int(e.R), int(e.C)
    assert e.core.steps(int(e.Mmax), 4, int(e.Nmax), True, True) - e.core.steps(int(e.Mmax), 4, int(e.Nmax)) \
        == L + R * C // L


def test_an_option_is_a_bit_of_opt_and_names_gid_too():
    e = _eng(EC.FED_POINTS["r8c8_256"], "systolic_drain")
    targs = e.core.kernel_task().template_args
    assert len(targs) == 13 and targs[-2:] == (0, CORE_OPTIONS["systolic_drain"])
    e = _eng(EC.FED_POINTS["r8c8_256"], *ALL)
    assert e.core.kernel_task().template_args[-1] == 7 and e.core.core_option_bits == 7
    assert type(e).__name__ == "SystolicEngineFreeRunNoStoreSystolicDrain"


def test_with_c_gram_the_options_follow_its_gid():
    from examples.aoa_detect.golden import AoaGolden
    from examples.aoa_detect.search_unit import ENGINES, formats, unit_engine

    g = AoaGolden()
    f = formats(g)
    cls = unit_engine(g)
    plain = cls(name="e", sim=Simulation(), a=f["a"], b=f["b"], c=f["c"], **ENGINES[8])
    opt = with_core_options(cls, "no_store")(name="e", sim=Simulation(), a=f["a"], b=f["b"], c=f["c"], **ENGINES[8])
    gid = plain.core.kernel_task().template_args[-1]
    assert len(plain.core.kernel_task().template_args) == 12
    assert opt.core.kernel_task().template_args[-2:] == (gid, 1)


def test_one_class_per_option_set_and_the_refusals():
    assert with_core_options(SystolicEngine, "no_store", "free_run") is with_core_options(
        SystolicEngine, "free_run", "no_store", "free_run")
    with pytest.raises(ValueError, match="unknown core options"):
        with_core_options(SystolicEngine, "fast")
    with pytest.raises(ValueError, match="no_store needs Pmax = 1"):
        _eng(dict(word_bits=128), "no_store")            # the centre has Pmax 4: panels to keep


def test_the_systolic_drain_runs_out_r_steps_longer():
    base, sd = EH.engine(**EC.FED_POINTS["r16c16_512"]), _eng(EC.FED_POINTS["r16c16_512"], "systolic_drain")
    for last, run_out in ((True, True), (True, False)):
        d = sd.core.steps(16, 256, 16, last, run_out) - base.core.steps(16, 256, 16, last, run_out)
        assert d == (16 if run_out else 0)


def test_an_option_moves_the_core_identity_and_not_the_others():
    from waveflow.calib.phases import module_identity

    base, opt = EH.engine(**EC.FED_POINTS["r8c8_256"]), _eng(EC.FED_POINTS["r8c8_256"], "free_run")
    assert module_identity(base.core).key != module_identity(opt.core).key
    for part in ("rx", "load_a", "load_b", "collect", "store"):
        assert module_identity(getattr(base, part)).key == module_identity(getattr(opt, part)).key, part


def test_no_store_drops_the_partial_sums_from_the_cost_model():
    from waveflow.linalg.cost import engine_core_structure

    def partials(e):
        b = engine_core_structure(e.core).lut_ff_basis
        return dict(zip(b.names, b.bases))["partials"]

    cfg = dict(EC.FED_POINTS["r16c16_512"])
    assert partials(EH.engine(**cfg)) > 0 and partials(_eng(cfg, "no_store")) == 0


def _pysim(e, kind):
    import tempfile
    from pathlib import Path

    from waveflow.build.system_dag import gather_recordings, golden_mismatches
    from waveflow.hw.harness import harness

    root = Path(tempfile.mkdtemp())
    s = harness(e, workload=kind, n_cycles=600_000)
    s.write_scenario(root)
    s.run()
    gather_recordings(s, root, root / "traces")
    return golden_mismatches(root / "traces", s.golden_outputs())


@pytest.mark.parametrize("pysim", ["tasks", "flat"])
@pytest.mark.parametrize("case", ["r8c8_256:" + ",".join(ALL), "r8c8_256:systolic_drain",
                                  "centre:systolic_drain,free_run"])
def test_pysim_is_exact_with_the_options(case, pysim):
    point, opts = case.split(":")
    cfg, kind = (dict(word_bits=128), "test") if point == "centre" else (EC.FED_POINTS[point], "fed")
    e = with_core_options(SystolicEngine, *opts.split(","))(name=EH.KERNEL, sim=Simulation(), pysim=pysim,
                                                             **{**EH.CENTRE, **cfg})
    assert not _pysim(e, kind)


def test_the_unit_takes_the_options():
    from examples.aoa_detect.search_unit import search_device, unit_top

    assert search_device(8, 16, ()) is search_device(8, 16)
    assert unit_top(8, 16, ALL) == "aoa_srch_o7" and unit_top(8, 8, ("systolic_drain",)) == "aoa_srch_a8_o2"
    dev = search_device(8, 8, ALL)(name="srch", sim=Simulation())
    assert dev.eng.core.core_options == ALL and dev.eng.core.kernel_task().template_args[-1] == 7


# -- the toolchain gates ------------------------------------------------------------------------------
def _tool(tmp_path_factory, name, need_vivado=True):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if need_vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the XSI gate needs it")
    return tmp_path_factory.mktemp(name)


#: (point, options, workload): each option alone and all three at the fed 8 x 8 point; the drain and the
#: free run on the centre (Pmax 4: tiles through the store, its writes from the rows); all three at 16 x 16.
CSIM_CASES = [("r8c8_256", (o,), "fed") for o in ALL] + [
    ("r8c8_256", ALL, "fed"), ("centre", ("systolic_drain",), "test"), ("centre_ab", ("systolic_drain",), "fed"),
    ("centre", ("free_run",), "test"), ("centre", ("free_run", "systolic_drain"), "test"),
    ("r16c16_512", ALL, "fed")]


def _cfg(point):
    return {"centre": dict(word_bits=128), "centre_ab": dict(word_bits=128, **AB)}.get(point) or EC.FED_POINTS[point]


@pytest.mark.vitis
@pytest.mark.parametrize("point, opts, kind", CSIM_CASES, ids=lambda v: v if isinstance(v, str) else "+".join(v))
def test_csim_options_match_the_model(tmp_path_factory, point, opts, kind):
    root = _tool(tmp_path_factory, f"csim_{point}", need_vivado=False)
    cfg = dict(_cfg(point), cls=with_core_options(SystolicEngine, *opts))
    r = EC.run(cfg, kind, root)                  # every word against the model's, counts first
    assert r["m_status"] == len(EH.engine(**cfg).golden(kind)["m_status"])


#: (point, options, workload) at RTL: each option alone and all three at the fed 8 x 8 point, the drain and
#: the free run together on the centre.
XSI_CASES = [("r8c8_256", (o,), "fed") for o in ALL] + [
    ("r8c8_256", ALL, "fed"), ("centre", ("free_run", "systolic_drain"), "test")]


@pytest.mark.xsi
@pytest.mark.parametrize("point, opts, kind", XSI_CASES, ids=lambda v: v if isinstance(v, str) else "+".join(v))
def test_xsi_options_are_exact(tmp_path_factory, point, opts, kind):
    root = _tool(tmp_path_factory, f"scale_{point}")
    cfg = dict(_cfg(point), cls=with_core_options(SystolicEngine, *opts))
    res = EH.build_dag(cfg, workload=kind, n_cycles=600_000).run(EH.build_config(root), through="compare")
    bad = {k: r.message[-2000:] for k, r in res.items() if not r.success}
    assert not bad, bad


# -- the measurements (examples/systolic/engine_scale.json; Vitis HLS / Vivado / xsim 2025.1) ----------------
def _record():
    import json

    from examples.systolic import engine_scale as ES

    return json.loads(ES.OUT.read_text(encoding="utf-8"))


def test_every_measured_build_was_bit_exact_at_rtl():
    rec = _record()
    for k, r in rec["engine"].items():
        if "build" in r:
            assert all(run["ok"] for run in r["build"]["runs"].values()), k
    for k, r in rec["unit"].items():
        assert all(s["ok"] for s in r["build"]["scenarios"].values()), k


def test_the_options_cycles_a_search_as_measured():
    """The search back to back on the engine (``aoa_pair``'s second Gram's end to its last scan's): the
    default's 2,118 and 612, ``no_store`` +2, ``systolic_drain`` +14 at 8 x 8 and +32 at 16 x 16, ``free_run``
    -2, all three as the drain."""
    eng = _record()["engine"]
    want = {"r8c8": {"ns": 2120, "sd": 2132, "fr": 2116, "all": 2132},
            "r16c16": {"ns": 614, "sd": 644, "fr": 610, "all": 644}}
    for point, tags in want.items():
        for tag, cycles in tags.items():
            ends = eng[f"{point}_{tag}"]["build"]["runs"]["aoa_pair"]["ends"]
            assert ends[3] - ends[1] == cycles, (point, tag, ends)


@pytest.mark.parametrize("A", [16, 8])
def test_the_study_prices_an_optioned_unit_from_the_measurement(A):
    from examples.aoa_detect import units as U
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.system import AoaSystem

    rec = _record()["unit"]
    for tag, name in (("ns", "no_store"), ("sd", "systolic_drain"), ("fr", "free_run"), ("all", "all")):
        assert U.ENGINE_FED_OPT_CYCLES[name][A] == rec[f"unit_a{A}_{tag}"]["build"]["after_block"], (tag, A)
        s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=1, n_check=1, A=A, lanes=A, n_banks=1,
                      front="shared", engine=f"fed:{name}")
        assert s.units["search"][0].compute_cycles() == U.ENGINE_FED_OPT_CYCLES[name][A]


@pytest.mark.parametrize("point", ["r8c8", "r16c16"])
def test_the_all_three_core_phase_is_calibrated(point):
    """The core with all three options, its panel phase fitted at RTL at each search point and filed by its
    own identity (xsim 2025.1): ``6 + 1.00 · steps``, a 288-step panel 294 cycles."""
    from examples.systolic import engine_scale as ES

    e = EH.engine(**ES.POINTS[point], cls=with_core_options(SystolicEngine, *ALL))
    assert round(e.core.panel.predict(steps=288)["panel"]) == 294
