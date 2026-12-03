"""search_impl.py -- the systolic unit implemented: Vivado out of context at 4 ns, against csynth's estimates
(the design-space study's request of 2026-11-29).

    python -m examples.aoa_detect.search_impl run    [--units 16 8] [--root DIR]   # Vivado on each unit's project
    python -m examples.aoa_detect.search_impl report [--units 16 8] [--root DIR] [--suffix S]
                                                     # -> examples/aoa_detect/search_impl.json, key a<A><S>

Each unit is the device of ``search_unit.py`` (the sequencer, its ``SystolicEngine``, its ``MemRStream``) as
``search_build`` csynth's it: ``aoa_srch`` (16 x 16, 512-bit words) under ``rtl_srch/`` and ``aoa_srch_a8``
(8 x 8, 256-bit words) under ``rtl_srch8/``.  ``export_design -flow impl`` in that project (Vivado 2025.1),
then the implemented utilization and the routed timing (``examples/systolic/fed_impl.py``'s reader).

The record (``search_impl.json``) is the HLS core's.  Since ``plans/systolic_core_v2.md`` the unit's engine has its
array as RTL beside the top, which ``export_design`` would leave out, so ``run`` refuses it: the unit is
implemented with its array by ``examples/systolic/engine_scale.py impl3 --sides 16 8`` (``core_impl.py``).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "search_impl.json"
#: The unit's array side -> (its build root under this directory, its top).
UNITS = {16: ("rtl_srch", "aoa_srch"), 8: ("rtl_srch8", "aoa_srch_a8")}


def _params(A: int) -> dict:
    from examples.aoa_detect.search_unit import ENGINES

    return {"A": A, **ENGINES[A], "ring": "one 512-bit bank, R = 8"}


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    from concurrent.futures import ThreadPoolExecutor

    from examples.systolic import fed_impl as FI

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--units", nargs="*", type=int, default=list(UNITS))
    ap.add_argument("--root", help="the directory holding the units' build roots (default: this one)")
    ap.add_argument("--suffix", default="", help="appended to each unit's key in the record")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else HERE
    if a.what == "run":
        with ThreadPoolExecutor(max_workers=len(a.units)) as ex:
            for r in ex.map(lambda A: FI.run(UNITS[A][0], root, UNITS[A][1]), a.units):
                print(r, flush=True)
        return
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    for A in a.units:
        name, top = UNITS[A]
        key = f"a{A}{a.suffix}"
        data[key] = {"top": top, **FI.report(name, root, top, _params(A))}
        print(key, json.dumps(data[key]["impl"]), flush=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
