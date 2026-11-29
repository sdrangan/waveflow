"""dut_build.py -- the whole DUT through the system flow (``plans/aoa_devices_rtl.md``, Part E).

One root, ``rtl512/`` (the one-bank design's): ``codegen`` runs every device's generation into it --
the controller's (``ctl_build``), the vector unit's (``check_build``), the front end's
(``capture_build``), in that order so each message is generated for the widest set of widths any device
needs -- then the systolic stand-in's: its body (``src/aoa_search_standin_task.h``) and the scenarios'
tables (``include/aoa_search_table.h``, the golden's search of every block) and each scenario's top.
Then, per scenario, the system steps of :func:`~examples.aoa_detect.dut_system.dut_system`: csynth of
every top, the Verilog system top with AMD's crossbar, the scenario, pysim, xsim 2025.1 and ``compare``.

    python -m examples.aoa_detect.dut_build --scenario scripted

The gate is ``tests/examples/test_aoa_dut_xsi.py``.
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


def root() -> Path:
    return HERE / "rtl512"


def top(scenario: str) -> str:
    return f"aoa_dut_{scenario}"


def standin_top_spec(table: str):
    from examples.aoa_detect.search_standin import standin_device
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.simulation.simulation import Simulation

    cls = standin_device(table)
    dev = cls(name=cls.cpp_kernel_name, sim=Simulation())
    return composite_top_spec(dev, width=dev.layout.bank_bits)


def generate(out: Path | None = None, scenarios=None) -> Path:
    from examples.aoa_detect import capture_build, check_build, ctl_build
    from examples.aoa_detect.dut_system import SCENARIOS, scenario
    from examples.aoa_detect.search_standin import table_header, table_of
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, KindField, ReadStatusField, SlotHeader
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.hw.dataschema import DataList, DataSchemaStep

    out = Path(out or root())
    ctl_build.generate(out)
    check_build.generate(1, out)
    capture_build.generate(1, [(1, True, 16)], out)
    # the stand-in's messages at the bus width too (its header read is a bus word)
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    for cls in (KindField, ReadStatusField, ArrivalJob, ArrivalResult, SlotHeader):
        dag.add(DataSchemaStep(cls, word_bw_supported=[128, 512], include_dir=INCLUDE_DIR,
                               framed=issubclass(cls, DataList)))
    res = dag.run(BuildConfig(root_dir=out, params={}), force=True)
    bad = [k for k, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"aoa dut generate: {bad}")
    src, dst = HERE / SRC_DIR / BODY, out / SRC_DIR / BODY
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        shutil.copyfile(src, dst)
    names = list(scenarios or SCENARIOS)
    tables = {scenario(n).table: table_of(scenario(n).blocks) for n in SCENARIOS}
    files = {out / INCLUDE_DIR / TABLE: table_header(tables)}
    for n in names:
        spec = standin_top_spec(scenario(n).table)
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

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        out = generate(Path(config.root_dir))
        return {"include": out / INCLUDE_DIR, "gen": out / GEN_DIR, "src": out / SRC_DIR}


def build_dag(scenarios=None, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and each scenario's system steps, prefixed by its top: ``(dag, {scenario: prefix})``."""
    from examples.aoa_detect.dut_system import SCENARIOS, dut_system
    from waveflow.build.system_dag import add_system_steps

    dag = BuildDag()
    dag.add(DutCodegenStep(name="codegen"))
    prefixes = {}
    for n in scenarios or SCENARIOS:
        t = top(n)
        add_system_steps(dag, dut_system(n), work_dir=work_dir, top=t, prefix=f"{t}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR))
        prefixes[n] = f"{t}_"
    return dag, prefixes


def work_of(scenario: str, work_dir=WORK_DIR) -> Path:
    t = top(scenario)
    return root() / work_dir / f"{t}_{t}"


def main(argv=None) -> None:     # pragma: no cover - driven by the gate and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", default="scripted")
    ap.add_argument("--through", default="compare")
    a = ap.parse_args(argv)
    dag, prefixes = build_dag([a.scenario])
    p = prefixes[a.scenario]
    res = dag.run(BuildConfig(root_dir=root(), params={}), through=f"{p}{a.through}")
    bad = {k: r.message[-2000:] for k, r in res.items() if not r.success}
    if bad:
        raise SystemExit(f"{p}: {bad}")
    print(f"{p}{a.through} ok: {work_of(a.scenario)}")


if __name__ == "__main__":     # pragma: no cover
    main()
