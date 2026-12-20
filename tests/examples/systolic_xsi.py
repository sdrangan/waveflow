"""The systolic engine's XSI gates (``test_systolic.py``, ``test_systolic_fed.py``, ``test_systolic_scale.py``),
each in its own build root.

A gate grades RTL it did not produce: it runs its harness with ``synth="check"``, so a stale or missing
csynth top is refused, not built.  This module builds the tops, once, into persistent roots under
``tests/examples/_xsi_work/systolic/<name>/`` (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns); a csynth whose
sources are unchanged stays fresh, so a rerun builds nothing::

    python -m tests.examples.systolic_xsi                  # every gate's top through csynth
    python -m tests.examples.systolic_xsi eng64 fed_search # some of them

``python -m waveflow.scripts.xsi_prereqs`` runs it with the other prerequisites.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "_xsi_work" / "systolic"


def _r4():
    from examples.systolic import engine_harness as EH

    return {"Mmax": 16, "Kmax": 256, "Nmax": 256, "Pmax": 1, "R": 4, "C": 4, "L": 4, "word_bits": 128,
            "a": EH.reg(12, 4), "b": EH.reg(12, 4)}


def _engine(word_bits):
    from examples.systolic import engine_harness as EH

    cfg = {"word_bits": word_bits}
    return [(EH.build_dag(cfg), "compare"), (EH.build_dag(cfg, workload="steady"), "compare")]


def _wrapper(word_bits):
    from examples.systolic import engine_mem_harness as EMH

    return [(EMH.build_dag({"word_bits": word_bits}, workload="big"), "compare")]


def _fed(point):
    from examples.systolic import engine_csim as EC
    from examples.systolic import engine_harness as EH

    return [(EH.build_dag(EC.FED_POINTS[point], workload="fed"), "compare")]


def _fed_search():
    from examples.systolic import aoa_points as AP

    dag, _mod = AP.build_dag({**AP.SEARCH, **AP.FED}, ("aoa_pair",))
    return [(dag, "aoa_pair_compare")]


def _array(model):
    from examples.systolic import engine_csim as EC
    from examples.systolic import engine_harness as EH
    from waveflow.linalg.systolic_engine import SystolicEngine, with_core_options

    cfg = {**EC.FED_POINTS["r8c8_256"], "cls": with_core_options(SystolicEngine, "hls_array")} if model else _r4()
    return [(EH.build_dag(cfg, workload="fed", n_cycles=600_000), "compare")]


#: Each gate's runs: ``name -> () -> [(dag, through), ...]``, every run in the gate's one root (the runs
#: of a gate share its csynth top, built from the first).
GATES = {
    "eng64": lambda: _engine(64),
    "eng128": lambda: _engine(128),
    "engmem64": lambda: _wrapper(64),
    "engmem128": lambda: _wrapper(128),
    "fed_r8c8_256": lambda: _fed("r8c8_256"),
    "fed_r16c16_512": lambda: _fed("r16c16_512"),
    "fed_search": _fed_search,
    "array_r4c4": lambda: _array(False),
    "array_hls_r8c8": lambda: _array(True),
}


def root(name: str) -> Path:
    return WORK / name


def _config(name: str, synth: str):
    from examples.systolic import engine_harness as EH

    cfg = EH.build_config(root(name))
    cfg.params["synth"] = synth
    return cfg


def _failed(res) -> dict:
    return {k: r.message[-3000:] for k, r in res.items() if not r.success}


def run(name: str) -> dict:
    """The gate's runs on the built top (``synth="check"``); the failed steps' messages (empty when every
    run passed)."""
    for dag, through in GATES[name]():
        bad = _failed(dag.run(_config(name, "check"), through=through))
        if bad:
            return bad
    return {}


def missing_build(bad: dict) -> bool:
    """Whether *bad* (from :func:`run`) is a csynth top not built, not a failure of the RTL."""
    return any("does not run csynth" in m for m in bad.values())


def gate(name: str) -> Path:
    """Run gate *name* in a test: skip, naming the build command, when Vivado or its csynth top is
    missing (the session gate fails a run that skips); fail on any other error.  Its root, for the test
    to read the run's outputs."""
    import pytest

    from waveflow.toolchain import toolchain

    if not toolchain.find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim)")
    bad = run(name)
    if missing_build(bad):
        pytest.skip(f"XSI gate prerequisite missing: the {name} csynth -- build it with "
                    f"python -m tests.examples.systolic_xsi {name}")
    assert not bad, bad
    return root(name)


def build(name: str) -> dict:
    """The gate's csynth top, from its first run's DAG (fresh when its sources are unchanged)."""
    dag, _through = GATES[name]()[0]
    step = next(s for s in dag.step_names() if "csynth" in s)
    return _failed(dag.run(_config(name, "build"), through=step))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("names", nargs="*", metavar="NAME", help=f"gates to build (default: all): {', '.join(GATES)}")
    a = ap.parse_args(argv)
    unknown = [n for n in a.names if n not in GATES]
    if unknown:
        ap.error(f"unknown gates {unknown}; known: {list(GATES)}")
    failed = []
    for name in a.names or list(GATES):
        bad = build(name)
        print(f"[{'fail' if bad else ' ok '}] {name}" + (f": {bad}" if bad else ""), flush=True)
        if bad:
            failed.append(name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
