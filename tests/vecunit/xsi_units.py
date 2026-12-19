"""The vector units the XSI gates run (``tests/vecunit/test_unit_xsi.py``), each in its own build root.

A gate grades RTL it did not produce: it runs the system flow with ``synth="check"``, so a stale or
missing csynth top is refused, not built.  This module builds the tops, once, into persistent roots under
``tests/vecunit/_xsi_work/<name>/`` (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns); a csynth whose sources are
unchanged stays fresh, so a rerun builds nothing::

    python -m tests.vecunit.xsi_units                 # every unit through csynth
    python -m tests.vecunit.xsi_units cg mf_128       # some of them

``python -m waveflow.scripts.xsi_prereqs`` runs it with the other prerequisites.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "_xsi_work"


def _generic():
    """Fusion off (``max_run = max_srun = 1``): with fused runs this configuration's format mix drives csynth
    past 12 GB (Stage 6 record, open); CG and the matched filter run fused."""
    from tests.vecunit.test_unit import rtl_config
    from waveflow.simulation.simulation import Simulation
    from waveflow.vecunit.unit import VecUnit

    return VecUnit(name="vecunit", sim=Simulation(), cfg=dataclasses.replace(rtl_config(), max_run=1, max_srun=1))


def _cg(word_bits=None):
    from examples.vecunit_cg.cg_unit import CgVecUnit
    from waveflow.simulation.simulation import Simulation

    kw = {} if word_bits is None else {"word_bits": word_bits}
    return CgVecUnit(name="vecunit", sim=Simulation(), **kw)


def _mf(word_bits=None):
    from examples.vecunit_mf.mf_unit import MfVecUnit
    from waveflow.simulation.simulation import Simulation

    kw = {} if word_bits is None else {"word_bits": word_bits}
    return MfVecUnit(name="vecunit", sim=Simulation(), **kw)


def _toy(**kw):
    from examples.vecunit.harness import unit

    return unit(**kw)


#: Each gate's unit: ``name -> (a fresh unit, its workload)``.
UNITS = {
    "generic": (_generic, "test"),
    "cg": (_cg, "test"),
    "mf": (_mf, "test"),
    "cg_128": (lambda: _cg(128), "test"),
    "mf_128": (lambda: _mf(128), "test"),
    "toy": (_toy, "test"),
    "toy_fused64": (lambda: _toy(VLMAX=64, fuse_raw_vl=64), "poly_64"),
}

#: The system run's length, every unit.
N_CYCLES = 400_000


def root(name: str) -> Path:
    return WORK / name


def dag(name: str):
    from waveflow.vecunit.build import build_dag

    make, workload = UNITS[name]
    return build_dag(make(), workload=workload, n_cycles=N_CYCLES)


def run(name: str, through: str, synth: str) -> dict:
    """The unit's DAG through *through*; the failed steps' messages (empty when it ran)."""
    from waveflow.vecunit.build import build_config

    cfg = build_config(root(name))
    cfg.params["synth"] = synth
    res = dag(name).run(cfg, through=through)
    return {k: r.message[-3000:] for k, r in res.items() if not r.success}


def csynth_step(name: str) -> str:
    return next(s for s in dag(name).step_names() if s.startswith("csynth"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("names", nargs="*", metavar="NAME", help=f"units to build (default: all): {', '.join(UNITS)}")
    a = ap.parse_args(argv)
    unknown = [n for n in a.names if n not in UNITS]
    if unknown:
        ap.error(f"unknown units {unknown}; known: {list(UNITS)}")
    failed = []
    for name in a.names or list(UNITS):
        bad = run(name, csynth_step(name), synth="build")
        print(f"[{'fail' if bad else ' ok '}] {name}" + (f": {bad}" if bad else ""), flush=True)
        if bad:
            failed.append(name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
