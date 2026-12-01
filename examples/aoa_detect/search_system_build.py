"""search_system_build.py -- the systolic unit's device in its systems, through the system flow
(``plans/aoa_devices_rtl.md``, Part D, *Then the unit itself*).

One build root (``search_build.ROOT``, ``rtl_srch/``), shared with the sequencer's csim and the device's
csynth: ``codegen`` (:func:`examples.aoa_detect.search_build.generate`) and, for each scenario of
:data:`RUNS`, the system steps of :func:`~examples.aoa_detect.search_system.search_system` prefixed by its
top -- csynth (the device's top and the writer's), the Verilog top with AMD's crossbar and the ring's
window memory, the scenario, pysim, xsim 2025.1 and ``compare``.

    python -m examples.aoa_detect.search_system_build --scenario late
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from examples.aoa_detect import search_build as sb
from examples.aoa_detect.search_system import search_system
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR

WORK_DIR = "xsi_work"
SRC_DIR = "src"
#: The gates' systems: the 20 blocks' jobs (three fills), the saturating blocks and the late one.
RUNS = ("late", "values0", "values1", "values2", "edges")


#: At C = 12, each bank shape's and side's systems.
RUNS_C12 = ("late12", "values12")
#: The buffer pool's unit (``check_system.POOL_SCENARIOS``, R = ``POOL_R``).
RUNS_POOL_C12 = ("alone12p", "values12p")


def top(scenario: str, A: int = 16, opts=(), n_banks: int = 1, C: int = 8) -> str:
    from examples.aoa_detect.search_system import _opt_suffix

    head = "srch1b" if int(C) == 8 else f"srch_c{int(C)}_{int(n_banks)}b"
    base = head + ("" if A == 16 else f"_a{A}") + _opt_suffix(opts)
    return f"{base}_{scenario}"


@dataclass(kw_only=True)
class SearchCodegenStep(BuildStep):
    """``codegen``: the headers, the body, the tables, the device's top under one root.  Never fresh."""

    description = "Generate the headers, the body, the steering tables and the device's top."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR),
                                "src": Path(SRC_DIR)}
    A: int = 16
    opts: tuple = ()
    n_banks: int = 1
    C: int = 8
    R: int = 8
    store: str = "ring"

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = sb.generate(Path(config.root_dir), R=self.R, A=self.A, opts=tuple(self.opts), n_banks=self.n_banks,
                           C=self.C, store=self.store)
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def build_dag(runs=RUNS, work_dir=WORK_DIR, A: int = 16, opts=(), n_banks: int = 1, C: int = 8
              ) -> tuple[BuildDag, dict]:
    """``codegen`` and the system steps of each scenario of *runs*, each prefixed by its top:
    ``(dag, {scenario: prefix})``.  Run it with ``root_dir=search_build.ROOT`` (or a root of one's own)."""
    from waveflow.build.system_dag import add_system_steps

    from examples.aoa_detect.check_system import POOL_R, POOL_SCENARIOS

    pool = {sc in POOL_SCENARIOS for sc in runs}
    if len(pool) > 1:
        raise ValueError("a DAG builds the ring's unit or the pool's, not both: pass their runs apart")
    pool = pool == {True}
    dag = BuildDag()
    dag.add(SearchCodegenStep(name="codegen", A=int(A), opts=tuple(sorted(set(opts))), n_banks=int(n_banks),
                              C=int(C), **({"R": POOL_R, "store": "pool"} if pool else {})))
    prefixes = {}
    for scenario in runs:
        t = top(scenario, A, opts, n_banks, C)
        add_system_steps(dag, search_system(scenario, A=A, opts=opts, n_banks=n_banks, C=C), work_dir=work_dir,
                         top=t, prefix=f"{t}_", sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[scenario] = f"{t}_"
    return dag, prefixes


def work_of(scenario: str, root: Path | None = None, work_dir=WORK_DIR, A: int = 16, opts=(), n_banks: int = 1,
            C: int = 8) -> Path:
    t = top(scenario, A, opts, n_banks, C)
    return Path(root or (sb.ROOT if int(C) == 8 else sb.root_of(A, n_banks, C))) / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", nargs="*", default=["late"])
    ap.add_argument("--through", default="compare")
    ap.add_argument("--root")
    ap.add_argument("--A", type=int, default=16, choices=(16, 8))
    ap.add_argument("--opts", default="", help="the engine's scaling options, comma-separated")
    ap.add_argument("--C", type=int, choices=(8, 12), default=8)
    ap.add_argument("--banks", type=int, choices=(1, 2, 4), default=1)
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else (sb.ROOT if a.C == 8 else sb.root_of(a.A, a.banks, a.C))
    opts = tuple(o for o in a.opts.split(",") if o)
    dag, prefixes = build_dag(a.scenario, A=a.A, opts=opts, n_banks=a.banks, C=a.C)
    for sc in a.scenario:
        p = prefixes[sc]
        res = dag.run(BuildConfig(root_dir=root, params={}), through=f"{p}{a.through}")
        bad = {k: r.message[-3000:] for k, r in res.items() if not r.success}
        if bad:
            raise SystemExit(f"{p}: {bad}")
        print(f"{p}{a.through} ok: {work_of(sc, root, A=a.A, opts=opts, n_banks=a.banks, C=a.C)}", flush=True)


if __name__ == "__main__":     # pragma: no cover
    main()
