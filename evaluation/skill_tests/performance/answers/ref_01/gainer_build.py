"""gainer_build.py -- the gain block's build DAG: each stage calibrated alone, then the composite checked.

    python gainer_build.py --through recip_calib_phases    # Recip's timing, fitted alone in its harness
    python gainer_build.py --through apply_calib_phases    # Apply's timing, fitted alone in its harness
    python gainer_build.py --through compare               # the whole block at RTL, against pysim

Each stage's calibration is its harness on ``workload("calib")``, traced at RTL; the fit is filed under the
stage's identity in ``calib/`` (``ModuleStore``), and a repeat finds the record and runs nothing.  The
composite is never calibrated: its pysim runs after both calibrations and loads their records, and its RTL
is the check (``test_gainer.py``).

Needs the HLS bodies (``src/recip_task.h``, ``src/apply_task.h``, a colleague's branch) and their tops'
code generation, added as ``codegen`` the way ``examples/stream_kernel/stream_kernel_build.py`` does;
without them the DAG is built but csynth has nothing to compile.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gainer as gn  # noqa: E402
from waveflow.build.build import BuildDag  # noqa: E402
from waveflow.build.phase_calib import add_calib_steps  # noqa: E402
from waveflow.build.system_dag import add_system_steps  # noqa: E402
from waveflow.calib.record_store import ModuleStore  # noqa: E402
from waveflow.hw.harness import harness  # noqa: E402

HERE = Path(__file__).resolve().parent
WORK_DIR = "xsi_work"
TOP = "gainer_top"
#: Each stage's own top: the harness of the stage alone.
STAGES = {"recip": (gn.Recip, "gain_recip_top"), "apply": (gn.Apply, "gain_apply_top")}


def build_dag(work_dir=WORK_DIR) -> BuildDag:
    dag = BuildDag()
    add_system_steps(dag, harness(gn.Gainer, workload="test"), work_dir=work_dir, top=TOP)
    calibs = []
    for stage, (cls, top) in STAGES.items():
        add_system_steps(dag, harness(cls, workload="test"), work_dir=work_dir, top=top, prefix=f"{stage}_")
        calibs.append(add_calib_steps(dag, harness(cls), work_dir=work_dir, top=top,
                                      prefix=f"{stage}_calib_", store=ModuleStore(gn.CALIB)))
    # The composite's pysim after the calibrations, so it loads the records they just filed.
    dag.require("pysim", [c.a("phase_calib") for c in calibs])
    return dag


if __name__ == "__main__":
    from waveflow.build.cli import run_dag_cli

    run_dag_cli(lambda a: build_dag(), description=__doc__.splitlines()[0], default_through="compare",
                root_dir=HERE)
