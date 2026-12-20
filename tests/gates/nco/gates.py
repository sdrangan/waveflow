"""The NCO blocks' RTL gates: which configurations are built and run (``plans/nco_cordic.md``, Stage 6a).

Five configurations reach every body and every option once: each kernel (``SinCos``, the mixer, the
source), each implementation (CORDIC, table), each mixer datapath, and S = 1 and 4.  Each builds in a
folder of its own under this one (the configuration header's name is the class's, so two
configurations cannot share an ``include/``), by its own ``<name>_build.py`` -- which
``python -m waveflow.scripts.xsi_prereqs`` finds and runs through ``csynth``.  The gates
(``tests/dsp/nco/test_xsi.py``) then run the system flow with ``synth="check"``.
"""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

#: ``{gate name: (block kind, block keywords)}`` -- the kinds and keywords of
#: :func:`waveflow.dsp.nco.rtl.make`.
GATES: dict[str, tuple[str, dict]] = {
    "sincos_cordic_s1": ("sincos", {"s": 1, "impl": "cordic"}),
    "sincos_lut_s4": ("sincos", {"s": 4, "impl": "lut"}),
    "mix_cordic_s1": ("nco", {"s": 1, "impl": "cordic", "datapath": "cordic"}),
    "mix_multiply_lut_s4": ("nco", {"s": 4, "impl": "lut", "datapath": "multiply"}),
    "src_cordic_s4": ("nco_src", {"s": 4, "impl": "cordic"}),
}


def root_of(name: str) -> Path:
    """The gate's build folder: its codegen, its csynth project."""
    return HERE / name


def dag_of(name: str, work_dir):
    """The gate's DAG (codegen, then the harness's system steps) and the top's name."""
    from waveflow.dsp.nco.rtl import build_dag

    kind, kw = GATES[name]
    return build_dag(work_dir, kind, **kw)


def cli(name: str) -> None:
    """The build scripts' command line: ``--through csynth`` builds what the gate reads."""
    from waveflow.build.cli import run_dag_cli

    root = root_of(name)
    root.mkdir(parents=True, exist_ok=True)
    run_dag_cli(lambda a: dag_of(name, root / "xw")[0],
                description=f"Build the NCO gate {name}: codegen -> csynth (-> the system flow).",
                default_through="csynth", root_dir=root,
                extra_args=[(("--synth",), {"choices": ("build", "check"), "default": "build",
                             "help": "build: csynth a stale top; check: fail on one instead"})],
                params_from_args=lambda a: {"synth": a.synth})
