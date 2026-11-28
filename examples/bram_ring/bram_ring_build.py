"""bram_ring_build.py -- the ring device through the system flow (``plans/bram_window_port_b.md``, Stage 3).

One build root a width -- ``w512/`` for one bank, ``w128/`` for four -- because the reader's top,
``mem_r_stream``, has one name at every width.  In each: the generated headers (the stream utilities,
the ring's schemas and ``MemRStream``'s at that width), the hand-written body (``src/bram_ring_task.h``,
copied), the tops and their ``.tcl`` (``xczu48dr`` at 4 ns), and one system a ``(leaf, scenario)``:
``mm_bram_port`` or ``mm_bram_port_pipe`` on the windows' port A, the ``blocks`` scenario (the gate:
every word read back equals what was written, pysim and RTL alike) or the deliberate ``collision``
(its hazard scan must find what the other's does not).  Every run is traced: the device's sub-top is
dumped and its hazard manifest written beside it (``<work>/hazards.json``).

    python -m examples.bram_ring.bram_ring_build --banks 4 --leaf mm_bram_port_pipe --scenario blocks

The gate is ``tests/examples/test_bram_ring_xsi.py``.
"""
from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from examples.bram_ring.bram_ring import (
    SCHEMA_CLASSES,
    WORD_BITS,
    kernel_top_spec,
    ring_system,
)
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import (
    GEN_DIR,
    INCLUDE_DIR,
    render_tcl,
    render_top,
    tcl_path,
)

HERE = Path(__file__).resolve().parent
PART = "xczu48dr-ffvg1517-2-e"
PERIOD_NS = 4.0
WORK_DIR = "xsi_work"
LEAVES = ("mm_bram_port", "mm_bram_port_pipe")
SCENARIOS = ("blocks", "collision")
#: A leaf's tag in a top's name: half rate (``mm_bram_port``) or the pipelined full-rate leaf.
LEAF_TAG = {"mm_bram_port": "h", "mm_bram_port_pipe": "p"}
SRC_DIR = "src"
BODIES = ("bram_ring_task.h",)


def width(n_banks: int) -> int:
    return WORD_BITS // int(n_banks)


def root_of(n_banks: int) -> Path:
    """The build root of a bank count: one a width."""
    return HERE / f"w{width(n_banks)}"


def top(n_banks: int, leaf: str, scenario: str) -> str:
    """The system top of one run."""
    return f"ring{int(n_banks)}{LEAF_TAG[leaf]}_{scenario}"


def generate(n_banks: int, root: Path | None = None) -> Path:
    """Everything before csynth under *root*: ``MemRStream``'s headers and top at the width
    (``bram_window_contention.generate_readers``), the ring's schemas, the body, the writer's top and
    every ``.tcl``."""
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.calib.fixtures.bram_window_contention import generate_readers
    from waveflow.hw.dataschema import DataSchemaStep

    root = Path(root or root_of(n_banks))
    w = width(n_banks)
    generate_readers(root, w)
    inner = BuildDag()
    inner.add(StreamUtilsStep(output_dir=INCLUDE_DIR))      # the schema steps' prerequisite
    for cls in SCHEMA_CLASSES:
        inner.add(DataSchemaStep(cls, word_bw_supported=[w], include_dir=INCLUDE_DIR))
    res = inner.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = [n for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"bram_ring generate: {bad}")
    (root / SRC_DIR).mkdir(exist_ok=True)
    for name in BODIES:
        src, dst = HERE / SRC_DIR / name, root / SRC_DIR / name
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)
    spec = kernel_top_spec(n_banks)
    for path, text in ((root / GEN_DIR / f"{spec.top_name}.cpp", render_top(spec)),
                       (tcl_path(root, spec.top_name),
                        render_tcl(spec.top_name, part=PART, period_ns=PERIOD_NS))):
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    return root


@dataclass(kw_only=True)
class RingCodegenStep(BuildStep):
    """``codegen``: :func:`generate` for one bank count.  Never fresh; csynth decides by content."""

    description = "Generate the headers, the body, the writer's and the reader's tops."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR),
                                "src": Path(SRC_DIR)}
    n_banks: int = 1

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = generate(self.n_banks, Path(config.root_dir))
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def build_dag(n_banks: int, runs=None, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and the system steps of each ``(leaf, scenario)`` in *runs* (default: all four) for
    *n_banks*, each prefixed by its top: ``(dag, {(leaf, scenario): prefix})``.  Run it with
    ``root_dir=root_of(n_banks)``; a run's work directory is ``<root>/<work_dir>/<prefix><top>``."""
    from waveflow.build.system_dag import add_system_steps

    dag = BuildDag()
    dag.add(RingCodegenStep(name="codegen", n_banks=int(n_banks)))
    prefixes = {}
    for leaf, scenario in (runs or [(lf, sc) for lf in LEAVES for sc in SCENARIOS]):
        t = top(n_banks, leaf, scenario)
        add_system_steps(dag, ring_system(n_banks, leaf, scenario), work_dir=work_dir, top=t,
                         prefix=f"{t}_", sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR), trace=True)
        prefixes[(leaf, scenario)] = f"{t}_"
    return dag, prefixes


def work_of(n_banks: int, leaf: str, scenario: str, work_dir=WORK_DIR) -> Path:
    t = top(n_banks, leaf, scenario)
    return root_of(n_banks) / work_dir / f"{t}_{t}"


def trace_of(n_banks: int, leaf: str, scenario: str, work_dir=WORK_DIR) -> tuple[Path, dict]:
    """A traced run's ``(VCD, the device's hazard manifest)``."""
    work = work_of(n_banks, leaf, scenario, work_dir)
    (manifest,) = json.loads((work / "hazards.json").read_text(encoding="utf-8"))
    return work / f"{top(n_banks, leaf, scenario)}_trace.vcd", manifest


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--banks", type=int, choices=(1, 4), default=4)
    ap.add_argument("--leaf", choices=LEAVES, default="mm_bram_port_pipe")
    ap.add_argument("--scenario", choices=SCENARIOS, default="blocks")
    ap.add_argument("--through", default=None, help="the step to stop at (default: compare, or "
                    "system_xsi for the collision)")
    a = ap.parse_args(argv)
    dag, prefixes = build_dag(a.banks, [(a.leaf, a.scenario)])
    p = prefixes[(a.leaf, a.scenario)]
    through = a.through or ("compare" if a.scenario == "blocks" else "system_xsi")
    res = dag.run(BuildConfig(root_dir=root_of(a.banks), params={}), through=f"{p}{through}")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{through} ok: {work_of(a.banks, a.leaf, a.scenario)}")


if __name__ == "__main__":     # pragma: no cover
    main()
