"""ctl_system_build.py -- the controller's device in its system, through the system flow
(``plans/aoa_devices_rtl.md``, Part C).

The root is ``ctl_build.root()`` (``rtl512/``, the one-bank design's): ``codegen``
(:func:`examples.aoa_detect.ctl_build.generate`) and the system steps of
:func:`~examples.aoa_detect.ctl_system.ctl_system` -- csynth of the device's top, its Verilog system top,
the scenario, pysim, xsim 2025.1 and ``compare``.

    python -m examples.aoa_detect.ctl_system_build

The gate is ``archive/tests/examples/test_aoa_controller_xsi.py``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from examples.aoa_detect import ctl_build as cb
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR

WORK_DIR = "xsi_work"
SRC_DIR = "src"
TOP = "ctl_2s2c_script"


@dataclass(kw_only=True)
class CtlCodegenStep(BuildStep):
    """``codegen``: the headers, the body, the tables, the device's top.  Never fresh."""

    description = "Generate the headers, the pool blocks' bodies, the body, the tables and the top."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR), "src": Path(SRC_DIR)}
    C: int = 8

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = cb.generate(Path(config.root_dir), C=self.C)
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def top_of(C: int = 8) -> str:
    """The scripted system's top: ``ctl_2s2c_script``, or ``ctl_c12_2s2c_script`` at C = 12."""
    return TOP if int(C) == 8 else f"ctl_c{int(C)}_2s2c_script"


def build_dag(work_dir=WORK_DIR, C: int = 8) -> tuple[BuildDag, str]:
    """``codegen`` and the scripted system's steps, prefixed by its top: ``(dag, prefix)``."""
    from examples.aoa_detect.ctl_system import ctl_system
    from waveflow.build.system_dag import add_system_steps

    t = top_of(C)
    dag = BuildDag()
    dag.add(CtlCodegenStep(name="codegen", C=int(C)))
    add_system_steps(dag, ctl_system(C=C), work_dir=work_dir, top=t, prefix=f"{t}_",
                     sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
    return dag, f"{t}_"


def work_of(work_dir=WORK_DIR, C: int = 8) -> Path:
    t = top_of(C)
    return cb.root(C) / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--through", default="compare")
    ap.add_argument("--C", type=int, choices=(8, 12), default=8)
    a = ap.parse_args(argv)
    dag, p = build_dag(C=a.C)
    res = dag.run(BuildConfig(root_dir=cb.root(a.C), params={}), through=f"{p}{a.through}")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {work_of(C=a.C)}")


if __name__ == "__main__":     # pragma: no cover
    main()
