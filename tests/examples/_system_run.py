"""The one way an example's RTL gate runs its design: through the **system** flow
(``plans/system_model.md`` S3f).  Not a test module -- the gates import it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from waveflow.build.build import BuildConfig
from waveflow.toolchain.toolchain import find_vivado_path

#: Where every system gate's run lives (gitignored).
WORK = Path(__file__).resolve().parents[2] / "tests" / "build" / "_xsi_work"


def system_run(dag, root: Path, top: str, through: str = "compare") -> Path:
    """Run an example's system DAG *dag* (built with ``work_dir=WORK``) through *through*; return the
    run's work directory, ``WORK/<top>``.

    ``synth="check"``: a gate never grades RTL it did not produce.  A missing **prerequisite** -- no
    Vivado, a csynth top missing or stale, a codegen directory the example's build never made --
    skips, loudly, naming it and the command that builds it (the session gate counts every skip, so
    the session still fails).  Any other failed step fails the test."""
    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim)")
    res = dag.run(BuildConfig(root_dir=root, params={"synth": "check"}), through=through)
    bad = {n: r.message for n, r in res.items() if not r.success}
    missing = {n: m for n, m in bad.items() if _is_prerequisite(m)}
    if bad and len(missing) == len(bad):
        pytest.skip(f"XSI gate prerequisite missing for {top}: {missing} -- build it with "
                    f"`{PREREQ_CMD}` (or the example's *_build script --through csynth)")
    if bad:
        pytest.fail(f"the {top} system run failed: {bad}")
    return WORK / top


#: The one command that builds every gate's prerequisites (``waveflow/scripts/xsi_prereqs.py``).
PREREQ_CMD = "python -m waveflow.scripts.xsi_prereqs"


def _is_prerequisite(message: str | None) -> bool:
    """A step that failed because something the gate does not build is absent or stale: the csynth
    check (``CsynthStep`` under ``synth="check"``) or a source directory never generated."""
    m = message or ""
    return "synth='check' does not run csynth" in m or "Source file not found" in m


def recorded_names(work: Path) -> list[str]:
    """The recordings a run gathered, sorted."""
    return sorted(p.name for p in (Path(work) / "traces").iterdir())


def compared_clean(work: Path) -> bool:
    """Every exactly-compared recording equal, RTL against pysim."""
    return json.loads((Path(work) / "compare.json").read_text(encoding="utf-8"))[
        "trace_mismatches"] == []


def trace_of(work: Path) -> tuple[Path, dict]:
    """A traced run's ``(VCD, its one wrapped kernel's hazard manifest)`` -- the manifest carrying
    the scope the wrapper's nets are under (``SystemTopSpec.hazard_manifests``)."""
    work = Path(work)
    (manifest,) = json.loads((work / "hazards.json").read_text(encoding="utf-8"))
    return work / f"{work.name}_trace.vcd", manifest
