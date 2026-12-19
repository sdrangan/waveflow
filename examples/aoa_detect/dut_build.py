"""dut_build.py -- the whole DUT through the system flow (``plans/aoa_devices_rtl.md``, Part E).

One root, ``rtl512/`` (the one-bank design's): ``codegen`` runs every device's generation into it --
the controller's (``ctl_build``), the vector unit's (``check_build``), the front end's
(``capture_build``), in that order so each message is generated for the widest set of widths any device
needs -- then the systolic stand-in's: its body (``src/aoa_search_standin_task.h``) and the scenarios'
tables (``include/aoa_search_table.h``, the golden's search of every block) and each scenario's top.
Then, per scenario, the system steps of :func:`~examples.aoa_detect.dut_system.dut_system`: csynth of
every top, the Verilog system top with AMD's crossbar, the scenario, pysim, xsim 2025.1 and ``compare``.

    python -m examples.aoa_detect.dut_build --scenario scripted

The gate is ``archive/tests/examples/test_aoa_dut_xsi.py``.
"""
from __future__ import annotations

import argparse
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR, render_tcl, render_top, tcl_path

HERE = Path(__file__).resolve().parent
PART = "xczu48dr-ffvg1517-2-e"
PERIOD_NS = 4.0
SRC_DIR = "src"
WORK_DIR = "xsi_work"
BODY = "aoa_search_standin_task.h"
TABLE = "aoa_search_table.h"


#: The gates' runs, ``(scenario, design)``: the recommended design on both scenarios, the others at the
#: block rate (``dut_system.DESIGNS``).
RUNS = (("scripted", 1), ("rate", 1), ("rate", 2), ("rate", 4), ("rate", 5), ("rate", 3))
#: The whole DUT with the real systolic unit on the fed engine (design 6: one 512-bit bank, two systolic
#: units, one vector unit, catch-up, R = 4, 16 credits) on the 200-block timing trace.
REAL_RUNS = (("rate", 6),)


def banks(design: int) -> int:
    from examples.aoa_detect.dut_system import DESIGNS

    return DESIGNS[design][0]


def root(n_banks: int = 1) -> Path:
    """The build root of a bank count: one a bus width (``rtl512/``, ``rtl128/``)."""
    return HERE / f"rtl{512 // int(n_banks)}"


def top(scenario: str, design: int = 1) -> str:
    from examples.aoa_detect.dut_system import top as _top

    return _top(scenario, design)


def standin_top_spec(table: str, n_banks: int = 1):
    from examples.aoa_detect.search_standin import standin_device
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.simulation.simulation import Simulation

    cls = standin_device(table, n_banks)
    dev = cls(name=cls.cpp_kernel_name, sim=Simulation())
    return composite_top_spec(dev, width=dev.layout.bank_bits)


def generate(out: Path | None = None, runs=None) -> Path:
    """Everything before csynth under *out* for *runs* (one bank count): every device's headers,
    bodies and tops, the stand-ins' tables."""
    from examples.aoa_detect import capture_build, check_build, ctl_build
    from examples.aoa_detect.dut_system import SCENARIOS, scenario
    from examples.aoa_detect.search_standin import table_header, table_of
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, KindField, ReadStatusField, SlotHeader
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.hw.dataschema import DataList, DataSchemaStep

    from examples.aoa_detect.dut_system import DESIGNS, real_unit, slots

    runs = list(runs or [r for r in RUNS if banks(r[1]) == 1])
    nb = banks(runs[0][1])
    if any(banks(d) != nb for _n, d in runs):
        raise ValueError(f"one root a bank count: {runs}")
    out = Path(out or root(nb))
    for pools in dict.fromkeys((DESIGNS[d][1], DESIGNS[d][2]) for _n, d in runs):
        ctl_build.generate(out, pools)
    for R in dict.fromkeys(slots(d) for _n, d in runs):
        check_build.generate(nb, out, R)
    capture_build.generate(nb, list(dict.fromkeys((nb, DESIGNS[d][3], 16, slots(d)) for _n, d in runs)), out)
    for R in dict.fromkeys(slots(d) for _n, d in runs if real_unit(d)):
        from examples.aoa_detect import search_build

        search_build.generate(out, R)
    # the stand-in's messages at the bus width too (its header read is a bus word)
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    for cls in (KindField, ReadStatusField, ArrivalJob, ArrivalResult, SlotHeader):
        dag.add(DataSchemaStep(cls, word_bw_supported=sorted({128, 512 // nb, 512}), include_dir=INCLUDE_DIR,
                               framed=issubclass(cls, DataList)))
    res = dag.run(BuildConfig(root_dir=out, params={}), force=True)
    bad = [k for k, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"aoa dut generate: {bad}")
    src, dst = HERE / SRC_DIR / BODY, out / SRC_DIR / BODY
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        shutil.copyfile(src, dst)
    tables = {scenario(n).table: table_of(scenario(n).blocks) for n in SCENARIOS}
    files = {out / INCLUDE_DIR / TABLE: table_header(tables)}
    for n in dict.fromkeys(n for n, d in runs if not real_unit(d)):
        spec = standin_top_spec(scenario(n).table, nb)
        files[out / GEN_DIR / f"{spec.top_name}.cpp"] = render_top(spec)
        files[tcl_path(out, spec.top_name)] = render_tcl(spec.top_name, part=PART, period_ns=PERIOD_NS)
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    return out


@dataclass(kw_only=True)
class DutCodegenStep(BuildStep):
    """``codegen``: every device's headers, bodies and tops, and the stand-ins' tables.  Never fresh."""

    description = "Generate every device's headers, bodies and tops, and the stand-ins' tables."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR), "src": Path(SRC_DIR)}

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    runs: tuple = ()

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        out = generate(Path(config.root_dir), list(self.runs))
        return {"include": out / INCLUDE_DIR, "gen": out / GEN_DIR, "src": out / SRC_DIR}


def build_dag(runs=None, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and each run's system steps (*runs*: ``(scenario, design)``, one bank count; default
    :data:`RUNS` at one bank), prefixed by its top: ``(dag, {run: prefix})``.  Run it with
    ``root_dir=root(banks)``."""
    from examples.aoa_detect.dut_system import dut_system
    from waveflow.build.system_dag import add_system_steps

    runs = list(runs or [r for r in RUNS if banks(r[1]) == 1])
    dag = BuildDag()
    dag.add(DutCodegenStep(name="codegen", runs=tuple(runs)))
    prefixes = {}
    for n, d in runs:
        t = top(n, d)
        add_system_steps(dag, dut_system(n, design=d), work_dir=work_dir, top=t, prefix=f"{t}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[(n, d)] = f"{t}_"
    return dag, prefixes


def work_of(scenario: str, design: int = 1, work_dir=WORK_DIR) -> Path:
    t = top(scenario, design)
    return root(banks(design)) / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", default="scripted")
    ap.add_argument("--design", type=int, default=1)
    ap.add_argument("--through", default="compare")
    a = ap.parse_args(argv)
    run = (a.scenario, a.design)
    dag, prefixes = build_dag([run])
    p = prefixes[run]
    res = dag.run(BuildConfig(root_dir=root(banks(a.design)), params={}), through=f"{p}{a.through}")
    bad = {k: r.message[-2000:] for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {work_of(*run)}")


if __name__ == "__main__":     # pragma: no cover
    main()
