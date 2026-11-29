"""check_system_build.py -- the vector unit's device in its systems, through the system flow
(``plans/aoa_devices_rtl.md``, Part B).

One build root a bus width (``check_build.root_of``: ``rtl512/`` for one bank, ``rtl128/`` for four),
shared with the body's csim and csynth: ``codegen`` (:func:`examples.aoa_detect.check_build.generate`)
and, for each scenario of :data:`RUNS`, the system steps of
:func:`~examples.aoa_detect.check_system.check_system` prefixed by its top -- csynth (the device's top
and the writer's), the Verilog top with AMD's crossbar and the ring's window memory, the scenario,
pysim, xsim 2025.1 and ``compare``.

    python -m examples.aoa_detect.check_system_build --banks 1 --scenario late

The gate is ``tests/examples/test_aoa_check_xsi.py``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from examples.aoa_detect import check_build as kb
from examples.aoa_detect.check_system import check_system
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR

WORK_DIR = "xsi_work"
SRC_DIR = "src"
#: The gates' systems at the design's one bank: the 20 blocks' jobs (three fills) and the late one.
RUNS = ((1, "values0"), (1, "values1"), (1, "values2"), (1, "late"))


def top(n_banks: int, scenario: str) -> str:
    return f"chk{n_banks}b_{scenario}"


@dataclass(kw_only=True)
class CheckCodegenStep(BuildStep):
    """``codegen``: the headers, the body, the table, the device's top under one root.  Never fresh."""

    description = "Generate the headers, the body, the steering table and the device's top."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR),
                                "src": Path(SRC_DIR)}
    n_banks: int = 1

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = kb.generate(self.n_banks, Path(config.root_dir))
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def build_dag(n_banks: int, runs=None, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and the system steps of each scenario of *runs* (default: :data:`RUNS` at
    *n_banks*), each prefixed by its top: ``(dag, {(n_banks, scenario): prefix})``.  Run it with
    ``root_dir=check_build.root_of(n_banks)``."""
    from waveflow.build.system_dag import add_system_steps

    runs = [r for r in (RUNS if runs is None else runs) if r[0] == n_banks]
    dag = BuildDag()
    dag.add(CheckCodegenStep(name="codegen", n_banks=int(n_banks)))
    prefixes = {}
    for nb, scenario in runs:
        t = top(nb, scenario)
        add_system_steps(dag, check_system(scenario, nb), work_dir=work_dir, top=t, prefix=f"{t}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[(nb, scenario)] = f"{t}_"
    return dag, prefixes


def work_of(n_banks: int, scenario: str, work_dir=WORK_DIR) -> Path:
    t = top(n_banks, scenario)
    return kb.root_of(n_banks) / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--banks", type=int, choices=(1, 4), default=1)
    ap.add_argument("--scenario", default="late")
    ap.add_argument("--through", default="compare")
    a = ap.parse_args(argv)
    run = (a.banks, a.scenario)
    dag, prefixes = build_dag(a.banks, [run])
    p = prefixes[run]
    res = dag.run(BuildConfig(root_dir=kb.root_of(a.banks), params={}), through=f"{p}{a.through}")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {work_of(*run)}")


if __name__ == "__main__":     # pragma: no cover
    main()
