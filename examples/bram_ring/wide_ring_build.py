"""wide_ring_build.py -- the wide ring through the system flow (``plans/stream_width_and_views.md``, Stage 3).

One build root, ``wide128/`` (a 128-bit bus; its own, so the 4-bank ring's ``w128/`` stays as it was
built): the generated headers (the stream utilities, the schemas, ``MemRStream``'s at 128 bits, the
lane routines of a 128-bit raw word at 512 -- what unpacks a sample word into its bank words), the
hand-written body (``src/wide_ring_task.h``, copied), the writer's top for each bank depth
(``wide_ring_<bank_words>``) and the reader's, their ``.tcl`` (``xczu48dr`` at 4 ns), and one system a
``(bank_words, leaf)``: the ``edges`` scenario -- every word read back equals what was written, pysim
and RTL alike, the last word of every bank, the register view's status and the hole's zeros among them.

    python -m examples.bram_ring.wide_ring_build --bank-words 16384 --leaf mm_bram_port_pipe

The gate is ``tests/examples/test_wide_ring_xsi.py``.
"""
from __future__ import annotations

import argparse
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from examples.bram_ring.bram_ring import SCHEMA_CLASSES as RING_SCHEMAS
from examples.bram_ring.bram_ring_build import LEAF_TAG, PART, PERIOD_NS
from examples.bram_ring.wide_ring import (
    BUS_BITS,
    SCHEMA_CLASSES,
    WORD_BITS,
    kernel_top_spec,
    wide_ring_system,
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
ROOT = HERE / "wide128"
WORK_DIR = "xsi_work"
SRC_DIR = "src"
BODIES = ("wide_ring_task.h",)
LEAVES = ("mm_bram_port", "mm_bram_port_pipe")
#: The runs of the gate: 4 KB banks (the wide input alone: every view 4 KB, the decoder as it always
#: was), 64 KB and 256 KB banks (the emitter's) beside the 4 KB register view; both leaves at 256 KB.
RUNS = ((256, "mm_bram_port_pipe"), (4096, "mm_bram_port_pipe"), (16384, "mm_bram_port"),
        (16384, "mm_bram_port_pipe"))


def top(bank_words: int, leaf: str) -> str:
    """The system top of one run."""
    return f"wring{int(bank_words)}{LEAF_TAG[leaf]}"


def generate(bank_words=tuple(sorted({b for b, _ in RUNS})), root: Path | None = None) -> Path:
    """Everything before csynth under *root*: ``MemRStream``'s headers and top at 128 bits
    (``bram_window_contention.generate_readers``), the schemas, the lane routines of a 128-bit word at
    128 and 512 bits, the body, the writer's top and ``.tcl`` for each of *bank_words*."""
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.calib.fixtures.bram_window_contention import generate_readers
    from waveflow.hw.arrayutils import ArrayUtilsStep
    from waveflow.hw.dataschema import DataSchemaStep, IntField

    root = Path(root or ROOT)
    root.mkdir(parents=True, exist_ok=True)
    generate_readers(root, BUS_BITS)
    inner = BuildDag()
    inner.add(StreamUtilsStep(output_dir=INCLUDE_DIR))      # the schema steps' prerequisite
    for cls in (*RING_SCHEMAS, *SCHEMA_CLASSES):
        inner.add(DataSchemaStep(cls, word_bw_supported=[BUS_BITS], include_dir=INCLUDE_DIR))
    # The bank word's lane routines (uint128_array_utils): the raw word the banks hold
    # (bram.word_element), here naming include/ so the header lands beside the others.
    bank_word = IntField.specialize(bitwidth=BUS_BITS, signed=False, include_dir=INCLUDE_DIR)
    inner.add(ArrayUtilsStep(bank_word, [BUS_BITS, WORD_BITS]))
    res = inner.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = [n for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"wide_ring generate: {bad}")
    (root / SRC_DIR).mkdir(exist_ok=True)
    for name in BODIES:
        src, dst = HERE / SRC_DIR / name, root / SRC_DIR / name
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)
    for bw in bank_words:
        spec = kernel_top_spec(int(bw))
        for path, text in ((root / GEN_DIR / f"{spec.top_name}.cpp", render_top(spec)),
                           (tcl_path(root, spec.top_name),
                            render_tcl(spec.top_name, part=PART, period_ns=PERIOD_NS))):
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                path.write_text(text, encoding="utf-8")
    return root


@dataclass(kw_only=True)
class WideCodegenStep(BuildStep):
    """``codegen``: :func:`generate` for the bank depths of the runs.  Never fresh; csynth decides by
    content."""

    description = "Generate the headers, the body, the writers' and the reader's tops."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR),
                                "src": Path(SRC_DIR)}
    bank_words: tuple = field(default_factory=tuple)

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = generate(self.bank_words, Path(config.root_dir))
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def build_dag(runs=RUNS, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and the system steps of each ``(bank_words, leaf)`` in *runs*, each prefixed by its
    top: ``(dag, {(bank_words, leaf): prefix})``.  Run it with ``root_dir=ROOT``; a run's work
    directory is ``<root>/<work_dir>/<prefix><top>``."""
    from waveflow.build.system_dag import add_system_steps

    runs = tuple((int(b), str(lf)) for b, lf in runs)
    dag = BuildDag()
    dag.add(WideCodegenStep(name="codegen", bank_words=tuple(sorted({b for b, _ in runs}))))
    prefixes = {}
    for bw, leaf in runs:
        t = top(bw, leaf)
        add_system_steps(dag, wide_ring_system(bw, leaf), work_dir=work_dir, top=t, prefix=f"{t}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[(bw, leaf)] = f"{t}_"
    return dag, prefixes


def work_of(bank_words: int, leaf: str, work_dir=WORK_DIR) -> Path:
    t = top(bank_words, leaf)
    return ROOT / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bank-words", type=int, default=16384)
    ap.add_argument("--leaf", choices=LEAVES, default="mm_bram_port_pipe")
    ap.add_argument("--through", default="compare")
    a = ap.parse_args(argv)
    dag, prefixes = build_dag([(a.bank_words, a.leaf)])
    p = prefixes[(a.bank_words, a.leaf)]
    res = dag.run(BuildConfig(root_dir=ROOT, params={}), through=f"{p}{a.through}")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {work_of(a.bank_words, a.leaf)}")


if __name__ == "__main__":     # pragma: no cover
    main()
