"""chest_build.py -- the channel estimator's build DAG (step C6, ``plans/chest_kr_rtl.md``).

    python -m examples.chest_kr.chest_build --through pysim              # pysim only
    python -m examples.chest_kr.chest_build --through codegen            # + headers and the tops
    python -m examples.chest_kr.chest_build                              # the estimator through compare
    python -m examples.chest_kr.chest_build --through bad_table_compare  # the wrong user's table
    python -m examples.chest_kr.chest_build --through trace_activity     # ``test`` traced: pysim beside RTL
    python -m examples.chest_kr.chest_build --through rx_calib_phases    # rx's timed phases, alone at RTL
    python -m examples.chest_kr.chest_build --through fir_calib_phases   # fir's

The two stage bodies are hand-written (``src/``); everything else is generated: the schemas' C++, the lane
routines of every sample format the bodies touch, a configuration header of the example's constants (from
the Python that defines them, :func:`render_config`), and the free-running tops -- the estimator's, and one
per stage for its calibration.  Built for the xczu48dr at 250 MHz (the brief's part and clock).

Each stage is also calibrated alone (``<stage>_calib_phases``): in its calibration shell
(``waveflow.hw.shell``: the stage behind internal FIFOs, its ports as they are inside the estimator) on its
``calib`` workload, traced at RTL, its timed phases fitted and filed in ``calib/`` under its identity --
what the estimator's pysim loads.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

import examples.chest_kr.chest as ch
from examples.chest_kr import golden as g
from examples.chest_kr import workload as wl
from waveflow.build.activity_steps import add_activity_step
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import (
    GEN_DIR,
    INCLUDE_DIR,
    RFSOC4X2_PART,
    RFSOC4X2_PERIOD_NS,
    composite_top_spec,
    render_tcl,
    render_top,
    tcl_path,
)
from waveflow.build.phase_calib import add_calib_steps
from waveflow.build.streamutils import ArithUtilsStep, MemMgrStep, StreamUtilsStep
from waveflow.build.system_dag import add_system_steps
from waveflow.calib.record_store import ModuleStore
from waveflow.hw.arrayutils import (
    _array_utils_filename,
    _array_utils_namespace,
    gen_array_utils,
)
from waveflow.hw.dataschema import DataSchemaStep
from waveflow.hw.harness import harness
from waveflow.hw.hw_module import kernel_name
from waveflow.hw.shell import shell_of
from waveflow.simulation.simulation import Simulation
from waveflow.streams import StreamPassStep
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp

HERE = Path(__file__).resolve().parent
WORK_DIR = "xsi_work"
#: The system top; it wraps the csynth'd kernel of the module's own name, so it is not called the same.
TOP = "chest_est_top"
#: The scenarios run at RTL, each its own harness (``prefix`` in the DAG).
SCENARIOS = {"": "test", "bad_table_": "bad_table", "stream_": "stream"}
#: The traced run of ``test`` (``trace_compare``): what the pysim / RTL timeline is drawn from.
TRACE_PREFIX = "trace_"
#: Each scenario's bound in cycles: its slots, a slot apart, then the last slot's estimate (under a slot
#: after the slot's start at P = 8), with room.
N_CYCLES = {"test": 3 * ch.SLOT_CYCLES, "bad_table": 4 * ch.SLOT_CYCLES, "stream": 5 * ch.SLOT_CYCLES}
CONFIG_H = "chest_config.h"
#: The stages calibrated alone (``<prefix>calib_phases``), each in its calibration shell, its own top: the
#: shell's kernel is ``<stage kernel>_shell``.
STAGES = {"rx": (ch.DmrsLs, "dmrs_ls_shell_top"), "fir": (ch.WienerFir, "wiener_fir_shell_top")}
#: The calibration runs' bound: rx's three slots take about 143,000 cycles, fir's about 234,000.
STAGE_N_CYCLES = 3 * ch.SLOT_CYCLES
#: The package's complex toolkit (conj, cmult_sign, cmult3, cx_requantize), which both stages compute with.
COMPLEX_HEADERS = ("complex_utils", "wf_cint")
#: The sample formats the bodies touch, each at the word width it travels at.
EDGES = (ch.E_RE, ch.E_HP, ch.E_SIGN, ch.E_TAP, ch.E_H)


def check_layout() -> None:
    """What the bodies assume of the layout, checked against the Python that defines it: the pilots on
    every other subcarrier from 0, and a subcarrier's window and table row in closed form -- its first
    pilot ``clip(k / 2 - T / 2, 0, N_P - T)``, its row ``k - 2 x first`` (``golden.window``,
    ``golden.row_of``)."""
    k = np.arange(wl.N_SC)
    assert wl.PILOT_STEP == 2 and np.array_equal(wl.PILOTS, np.arange(0, wl.N_SC, wl.PILOT_STEP))
    first = np.clip(k // 2 - g.T_WIENER // 2, 0, ch.N_P - g.T_WIENER)
    assert np.array_equal(g.window()[:, 0], first)
    rows, inverse = g.row_of()
    assert np.array_equal(rows, np.arange(ch.N_ROWS)) and np.array_equal(inverse, k - 2 * first)


def fir_formats() -> tuple[fp.Format, fp.Format]:
    """The FIR's two exact formats, as the golden computes them (``golden.fir_fixed``): a tap's product
    ``cmult3(w, Hp)`` (``cmult``'s format) and the sum over the ``T`` taps (``fixed_sum``'s growth).  The
    body asserts that its C++ ``cmult3`` widens to the first, and accumulates in the second."""
    prod = cx.cmult_format(g.W_FMT, g.HP_FMT)
    _, acc = fp.fixed_sum(np.zeros((1, ch.T), dtype=np.int64), prod, axis=-1)
    return prod, acc


def render_config() -> str:
    """The example's constants for the bodies, from the Python that defines them (one source)."""
    check_layout()
    prod, acc = fir_formats()
    consts = {
        "CHEST_N_SC": ch.N_SC, "CHEST_N_P": ch.N_P, "CHEST_T": ch.T, "CHEST_N_RX": ch.N_RX,
        "CHEST_N_SYM": wl.N_SYM, "CHEST_DMRS_SYM": wl.DMRS_SYM,
        "CHEST_N_SIGN_W": ch.N_SIGN_W, "CHEST_N_ROWS": ch.N_ROWS, "CHEST_N_TAB_W": ch.N_TAB_W,
        "CHEST_W_RE": ch.E_RE.bitwidth, "CHEST_W_HP": ch.E_HP.bitwidth, "CHEST_W_SIGN": ch.E_SIGN.bitwidth,
        "CHEST_W_TAP": ch.E_TAP.bitwidth, "CHEST_W_H": ch.E_H.bitwidth,
        "CHEST_W_TAG": ch.W_TAG, "CHEST_W_ST": ch.W_ST,
        "CHEST_PROD_W": prod.W, "CHEST_PROD_I": prod.int_bits, "CHEST_ACC_W": acc.W, "CHEST_ACC_I": acc.int_bits,
    }
    lines = ["#ifndef EXAMPLES_CHEST_KR_CONFIG_H", "#define EXAMPLES_CHEST_KR_CONFIG_H",
             "// Generated by examples/chest_kr/chest_build.py -- do not edit."]
    lines += sorted({f'#include "{_array_utils_filename(e.elem)}"' for e in EDGES})
    lines += [f"#define {k} {v}" for k, v in consts.items()]
    lines += [
        "// The generated lane routines of the sample formats the bodies touch: the FFTs' output and the",
        "// estimate (complex ap_fixed<16,3>, 4 antennas a 128-bit word), LS on a pilot (<18,5>, 4 a",
        "// 144-bit word), the pilot signs (<2,2>, 14 a 56-bit word), the table's taps (<18,1>, 5 a 180-bit",
        "// word).",
        f"namespace chest_cx_re = {_array_utils_namespace(ch.E_RE.elem)};",
        f"namespace chest_cx_hp = {_array_utils_namespace(ch.E_HP.elem)};",
        f"namespace chest_cx_sign = {_array_utils_namespace(ch.E_SIGN.elem)};",
        f"namespace chest_cx_tap = {_array_utils_namespace(ch.E_TAP.elem)};",
        f"namespace chest_cx_h = {_array_utils_namespace(ch.E_H.elem)};",
        "#endif", ""]
    return "\n".join(lines)


def est(p: int = 8, name: str = "chest_est") -> ch.ChestEst:
    """The estimator with *p* complex MACs a cycle."""
    return ch.ChestEst(name=name, sim=Simulation(), macs_per_cycle=p)


def gen_headers(root: Path = HERE) -> None:
    root = Path(root)
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    dag.add(MemMgrStep(output_dir=INCLUDE_DIR))
    dag.add(ArithUtilsStep(output_dir=INCLUDE_DIR, headers=COMPLEX_HEADERS))
    dag.add(StreamPassStep(output_dir=INCLUDE_DIR))          # the calibration shells' FIFO stages
    for cls, widths in ch.SCHEMAS:
        dag.add(DataSchemaStep(cls, word_bw_supported=widths, include_dir=INCLUDE_DIR, framed=True))
    res = dag.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = [k for k, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"header generation failed: {bad}")
    # The lane routines: one header an element format, with every width it travels at, into include/
    # (as ssr_fft.hls.write_builds writes the FFTs').
    per_elem: dict[str, tuple[type, set[int]]] = {}
    for e in EDGES:
        per_elem.setdefault(_array_utils_filename(e.elem), (e.elem, set()))[1].add(e.bitwidth)
    for elem, ws in per_elem.values():
        gen_array_utils(elem, sorted(ws), cfg=BuildConfig(root_dir=root / INCLUDE_DIR))
    (root / INCLUDE_DIR / CONFIG_H).write_text(render_config(), encoding="utf-8")


def gen_top(mod, root: Path = HERE) -> str:
    """The free-running top of *mod* -- the estimator, or one stage alone (each port at its own width)."""
    widths = {n: int(ep.bitwidth) for n, ep in mod.boundary}
    spec = composite_top_spec(mod, width=ch.E_RE.bitwidth, port_widths=widths)
    gen = Path(root) / GEN_DIR
    gen.mkdir(parents=True, exist_ok=True)
    (gen / f"{spec.top_name}.cpp").write_text(render_top(spec), encoding="utf-8")
    tcl_path(root, spec.top_name).write_text(
        render_tcl(spec.top_name, part=RFSOC4X2_PART, period_ns=RFSOC4X2_PERIOD_NS,
                   solution_config=("config_rtl -reset state",)), encoding="utf-8")
    return spec.top_name


def stage(cls, p: int = 8, shell: bool = False):
    """A stage as the harness's fresh copy is -- alone, or in its calibration shell -- named for its kernel."""
    kw = {"macs_per_cycle": p} if cls is ch.WienerFir else {}
    mod_cls = shell_of(cls) if shell else cls
    return mod_cls(name=kernel_name(mod_cls, kw), sim=Simulation(), **kw)


def generate(root: Path = HERE, p: int = 8) -> list[str]:
    """Everything before csynth: the headers, and the tops with their ``.tcl`` -- the estimator's, each
    stage's alone, and each stage's calibration shell's."""
    gen_headers(root)
    mods = [est(p, ch.ChestEst.cpp_kernel_name)]
    mods += [stage(cls, p, shell) for cls, _top in STAGES.values() for shell in (False, True)]
    return [gen_top(m, root) for m in mods]


@dataclass(kw_only=True)
class ChestCodegenStep(BuildStep):
    """``codegen``: :func:`generate`.  Never fresh; csynth decides by content."""

    description = "Generate the headers, the lane routines and the tops."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR)}

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = Path(config.root_dir)
        generate(root)
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR}


def build_dag(work_dir=WORK_DIR) -> BuildDag:
    """``codegen``, then the estimator's harness on each scenario (``""``, ``bad_table_``, ``stream_``),
    ``test`` again traced (``trace_``), and each stage alone on its ``calib`` workload (``<stage>_calib_``)."""
    dag = BuildDag()
    dag.add(ChestCodegenStep(name="codegen"))
    for prefix, kind in SCENARIOS.items():
        add_system_steps(dag, harness(est(), workload=kind, n_cycles=N_CYCLES[kind]),
                         work_dir=work_dir, top=TOP, prefix=prefix)
    # ``test`` again, traced, and its activity -- pysim's lanes beside the RTL's (``trace_activity``):
    # what ``timeline.py`` draws.
    xsi = add_system_steps(dag, harness(est(), workload="test", n_cycles=N_CYCLES["test"]),
                           work_dir=work_dir, top=TOP, prefix=TRACE_PREFIX, trace=True)
    add_activity_step(dag, xsi)
    for name, (cls, top) in STAGES.items():
        add_calib_steps(dag, harness(stage(cls), workload="calib", n_cycles=STAGE_N_CYCLES, context="internal"),
                        work_dir=work_dir, top=top, prefix=f"{name}_calib_", store=ModuleStore(ch.CALIB))
    return dag


if __name__ == "__main__":
    from waveflow.build.cli import run_dag_cli

    run_dag_cli(lambda a: build_dag(), description=__doc__.splitlines()[0], default_through="compare",
                root_dir=HERE,
                extra_args=[(("--synth",), {"choices": ("build", "check"), "default": "build",
                             "help": "build: csynth a stale top; check: fail on one instead"})],
                params_from_args=lambda a: {"synth": a.synth})
