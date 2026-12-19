"""capture_system_build.py -- the front-end device's systems through the system flow
(``plans/aoa_capture_rtl.md``, Stage 3).

One build root a bus width (``capture_build.root_of``: ``rtl512/`` for one bank, ``rtl128/`` for four),
shared with the body's csim and csynth: ``codegen`` (:func:`examples.aoa_detect.capture_build.generate`)
and, for each ``(variant, scenario)`` of :data:`RUNS`, the system steps of
:func:`~examples.aoa_detect.capture_system.capture_system` prefixed by its top -- csynth (the capture's
top, the reader's and the writer's), the Verilog top with AMD's crossbar, the scenario, pysim, xsim
2025.1 and ``compare``.

    python -m examples.aoa_detect.capture_system_build --banks 1 --scenario golden
    python -m examples.aoa_detect.capture_system_build --banks 2 --C 12 --scenario siteg

At ``C = 12`` (``plans/aoa_site_c12_rtl.md``) the runs are :data:`RUNS_C12`, under ``rtl512_c12/`` and
``rtl256_c12/``; their gate is ``tests/examples/test_aoa_capture_c12.py``.

The gate is ``archive/tests/examples/test_aoa_capture_xsi.py``.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from examples.aoa_detect import capture_build as cb
from examples.aoa_detect.capture_system import PAIRS, capture_system, readers_system
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR

WORK_DIR = "xsi_work"
SRC_DIR = "src"
#: The gates' systems: the design (one bank, catch-up) on every scenario, four banks on the golden
#: one, catch-up off on its own scenario, one credit on the drops'.
RUNS = (((1, True, 16), "golden"), ((4, True, 16), "golden"), ((1, True, 16), "catchup"),
        ((1, False, 16), "catchup"), ((1, True, 1), "nocredit"), ((1, True, 16), "endcost"))


#: At C = 12, two words a cycle (``plans/aoa_site_c12_rtl.md``, Part A): both bank counts on the gated site
#: (``siteg``: the decide stage's sector gate, ``capture_build.gating``), catch-up on and off, one credit
#: never answered, and the sector gate under catch-up (``gate12``, crafted blocks) with catch-up on and off.  A variant is ``(n_banks, catch_up, n_cred, R, C)``.
RUNS_C12 = tuple(((nb, cu, nc, 8, 12), sc) for nb in (2, 4)
                 for cu, nc, sc in ((True, 16, "siteg"), (False, 16, "siteg"), (True, 1, "siteg_nocredit"),
                                    (True, 16, "gate12"), (False, 16, "gate12")))


#: The buffer pool at C = 12 (``plans/aoa_buffer_pool.md``): a variant ``(n_banks, False, 16, R, 12, "pool")``, both
#: bank counts -- R = 4 on the gated site (answered as the golden decides), on ``churn12`` (every stream every
#: block, its free lists wrapping) and on ``tight12`` (the blocks back to back: the allocation's own time);
#: R = 1 on ``full12`` (the pool exhausted: the drops).  Each traced (``trace=True``): every bank write, so
#: every block's buffers -- each BufAlloc as the sample stage took it -- are read off the waveform.
RUNS_POOL_C12 = tuple(((nb, False, 16, R, 12, "pool"), sc) for nb in (2, 4)
                      for R, sc in ((4, "siteg"), (4, "churn12"), (4, "tight12"), (1, "full12")))
#: The pool with catch-up: R = 4 on the gated site (answered as the golden decides, at once: no channel is
#: pending at a block's end, so nothing is held -- the site as without catch-up) and on ``hold12`` (holds
#: made, then notified or freed); R = 1 on ``nohold12`` (holds refused for want of a buffer); R = 2 and 8 on
#: ``hold12`` (the end of block at the design space's other depths); R = 2 on ``pulse12`` (the catch-up fix: a
#: channel caught up and holding in the same block, both kinds).  Traced.
RUNS_POOL_CU_C12 = tuple(((nb, True, 16, R, 12, "pool"), sc) for nb in (2, 4)
                         for R, sc in ((4, "siteg"), (4, "hold12"), (1, "nohold12"), (2, "hold12"), (8, "hold12"),
                                       (2, "pulse12")))


#: The readers gate's systems (``capture_system.PAIRS``): two readers of two banks of four, of one
#: bank of four, and the same pair on one 512-bit bank.
READER_RUNS = ("diff4", "same4", "pair1")


def reader_top(pair: str) -> str:
    return f"rd_{pair}"


def top(variant, scenario: str) -> str:
    from examples.aoa_detect.capture_system import store_of, unpack

    nb, cu, nc, R, C = unpack(variant)
    if store_of(variant) == "pool":
        return f"cap_c{C}_{nb}b{'cu' if cu else ''}_pool_r{R}_{scenario}"
    return (("" if C == 8 else f"cap_c{C}_") + (f"cap{nb}b" if C == 8 else f"{nb}b") + ("cu" if cu else "")
            + ("" if nc == 16 else f"c{nc}") + ("" if R == 8 else f"r{R}") + f"_{scenario}")


@dataclass(kw_only=True)
class CaptureCodegenStep(BuildStep):
    """``codegen``: the headers, the body, every variant's top under one root.  Never fresh."""

    description = "Generate the headers, the body, the capture's, the reader's and the writer's tops."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR),
                                "src": Path(SRC_DIR)}
    n_banks: int = 1
    variants: tuple = field(default_factory=tuple)
    C: int = 8

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = cb.generate(self.n_banks, list(self.variants), Path(config.root_dir), C=self.C)
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR, "src": root / SRC_DIR}


def build_dag(n_banks: int, runs=None, work_dir=WORK_DIR, readers=None, C: int = 8) -> tuple[BuildDag, dict]:
    """``codegen`` and the system steps of each ``(variant, scenario)`` of *runs* (default: those of
    :data:`RUNS` at *n_banks*) and of each readers pair of *readers* (default: those of
    :data:`READER_RUNS` at *n_banks*), each prefixed by its top: ``(dag, {run or pair: prefix})``.
    Run it with ``root_dir=capture_build.root_of(n_banks)``."""
    from waveflow.build.system_dag import add_system_steps

    from examples.aoa_detect.capture_system import store_of, unpack

    every = RUNS if int(C) == 8 else RUNS_C12
    runs = [r for r in (every if runs is None else runs) if r[0][0] == n_banks and unpack(r[0])[4] == int(C)]
    pairs = [q for q in (READER_RUNS if readers is None else readers) if PAIRS[q][0] == n_banks] \
        if int(C) == 8 else []
    variants = [(unpack(v)[:4] + ((store_of(v),) if store_of(v) != "ring" else ())) if int(C) != 8 else v
                for v, _ in runs] + [(n_banks, True, 16)] * bool(pairs)
    dag = BuildDag()
    dag.add(CaptureCodegenStep(name="codegen", n_banks=int(n_banks),
                               variants=tuple(dict.fromkeys(variants)), C=int(C)))
    prefixes = {}
    for variant, scenario in runs:
        t = top(variant, scenario)
        add_system_steps(dag, capture_system(variant, scenario), work_dir=work_dir, top=t,
                         prefix=f"{t}_", sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR),
                         **({"trace": True} if store_of(variant) == "pool" else {}))
        prefixes[(variant, scenario)] = f"{t}_"
    for q in pairs:
        t = reader_top(q)
        add_system_steps(dag, readers_system(q), work_dir=work_dir, top=t, prefix=f"{t}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[q] = f"{t}_"
    return dag, prefixes


def reader_work_of(pair: str, work_dir=WORK_DIR) -> Path:
    t = reader_top(pair)
    return cb.root_of(PAIRS[pair][0]) / work_dir / f"{t}_{t}"


def work_of(variant, scenario: str, work_dir=WORK_DIR) -> Path:
    from examples.aoa_detect.capture_system import unpack

    t = top(variant, scenario)
    return cb.root_of(variant[0], unpack(variant)[4]) / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--banks", type=int, choices=(1, 2, 4), default=1)
    ap.add_argument("--no-catch-up", action="store_true")
    ap.add_argument("--cred", type=int, default=16)
    ap.add_argument("--C", type=int, choices=(8, 12), default=8)
    ap.add_argument("--scenario", default="golden")
    ap.add_argument("--pool", type=int, default=None, help="the buffer pool at this R (C = 12)")
    ap.add_argument("--through", default="compare")
    ap.add_argument("--readers", default=None, help="a readers pair instead (diff4, same4, pair1)")
    a = ap.parse_args(argv)
    if a.readers:
        run = a.readers
        dag, prefixes = build_dag(PAIRS[run][0], [], readers=[run])
        a.banks = PAIRS[run][0]
    else:
        variant = (a.banks, not a.no_catch_up, a.cred) + ((8, a.C) if a.C != 8 else ())
        if a.pool:
            variant = (a.banks, False, 16, a.pool, 12, "pool")
            a.C = 12
        run = (variant, a.scenario)
        dag, prefixes = build_dag(a.banks, [run], readers=[], C=a.C)
    p = prefixes[run]
    res = dag.run(BuildConfig(root_dir=cb.root_of(a.banks, a.C), params={}), through=f"{p}{a.through}")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {reader_work_of(run) if a.readers else work_of(*run)}")


if __name__ == "__main__":     # pragma: no cover
    main()
