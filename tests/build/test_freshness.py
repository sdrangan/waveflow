"""``waveflow/build/freshness.py`` -- a system's steps are fresh only while nothing their run reads has
changed (``plans/unit_harness.md`` Stage 6).

The case these pin (the lab's, on ``examples/aoa_detect/capture_system.py``): a system built by a
module of its own -- the scenario, the testbench's settings and the pysim check in functions, a helper
it imports, a data file it loads.  Only the classes of the system's elements were hashed, and the
scenario's bytes; a change to the builder's Python that did not move those bytes (a testbench
setting, the check) left scenario and pysim fresh, and the stale verdict was reused.  Each test
builds the system in a throw-away package, runs ``scenario`` and ``pysim`` through the DAG, changes
one thing and runs again, importing afresh as a new process would.
"""
from __future__ import annotations

import importlib
import json
import sys
import textwrap
from pathlib import Path

import pytest

from waveflow.build.build import BuildConfig, BuildDag
from waveflow.build.system_dag import PysimStep, ScenarioStep

HELPER = '''
import json
from pathlib import Path

import numpy as np

from examples.stream_kernel.stream_kernel import A, Cmd

#: The first command's length (in the scenario's bytes).
N = {n}


def cmds():
    """The scenario: two commands, the second's length from the data file."""
    rng = np.random.default_rng(1)
    k = json.loads((Path(__file__).parent / "scen.json").read_text())["n"]
    return [Cmd(11, rng.uniform(-2, 2, N).astype(np.float32), A),
            Cmd(12, rng.uniform(-2, 2, k).astype(np.float32), A)]


def expected_status_bursts():
    """What the check expects: in no byte of the scenario."""
    return {expect}
'''

BUILD = '''
import json
from pathlib import Path

from examples.stream_kernel.stream_kernel import PolyKernel, stimulus
from waveflow.hw.harness import harness
from waveflow.hw.hw_system import HwSystem


def system():
    from .helper import cmds               # a relative, function-local import: still followed

    h = harness(PolyKernel, workload={{"s_in": stimulus(cmds())}})
    # A testbench setting the builder makes, not a DynParam: in no byte of the scenario either.
    h.stand_ins["m_out"].queue_size = {depth}

    def check(sysm):
        from {pkg}.helper import expected_status_bursts

        got = len(h.stand_ins["m_status"].words)
        limit = json.loads((Path(__file__).parent / "limits.json").read_text())["max"]
        assert got <= limit and expected_status_bursts() >= 0, (got, limit)
        return sysm

    return HwSystem(h.sim, h.dut(), n_cycles=h.n_cycles, inputs=h._inputs, check=check,
                    fresh=system, sources=({sources}))
'''


class Pkg:
    """A builder package in *root*: ``build.py`` (the system), ``helper.py`` (the scenario and an
    expectation), ``scen.json`` (read into the scenario) and ``limits.json`` (read by the check)."""

    def __init__(self, root: Path, name: str):
        self.root, self.name = root, name
        self.dir = root / name
        self.dir.mkdir(parents=True)
        (self.dir / "__init__.py").write_text("")
        self.write()

    def write(self, *, n=7, expect=2, depth=4, scen_n=5, limit=100, declare=True):
        (self.dir / "helper.py").write_text(textwrap.dedent(HELPER.format(n=n, expect=expect)))
        (self.dir / "build.py").write_text(textwrap.dedent(BUILD.format(
            depth=depth, pkg=self.name, sources='"limits.json",' if declare else "")))
        (self.dir / "scen.json").write_text(json.dumps({"n": scen_n}))
        (self.dir / "limits.json").write_text(json.dumps({"max": limit}))

    def system(self):
        """Built as a new process would: every module of the package imported afresh."""
        for m in [m for m in sys.modules if m == self.name or m.startswith(self.name + ".")]:
            del sys.modules[m]
        importlib.invalidate_caches()
        return importlib.import_module(f"{self.name}.build").system()

    def run(self) -> dict[str, str]:
        sysm = self.system()
        dag = BuildDag()
        dag.add(ScenarioStep(sysm=sysm, work=Path("work")))
        dag.add(PysimStep(sysm=sysm, work=Path("work")))
        res = dag.run(BuildConfig(root_dir=self.root / "build"))
        assert all(r.success for r in res.values()), {k: r.message for k, r in res.items()}
        return {k: "fresh" if r.skipped else "ran" for k, r in res.items()}


RAN = {"scenario": "ran", "pysim": "ran"}
FRESH = {"scenario": "fresh", "pysim": "fresh"}


@pytest.fixture
def pkg(tmp_path, monkeypatch, request):
    # A same-size edit inside one second would otherwise be run from the stale .pyc.
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(tmp_path))
    name = "wf_fresh_" + request.node.name.replace("[", "_").replace("]", "").replace("-", "_")
    p = Pkg(tmp_path, name)
    assert p.run() == RAN
    yield p
    for m in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        del sys.modules[m]


def test_an_unchanged_system_does_no_work(pkg):
    assert pkg.run() == FRESH
    assert pkg.run() == FRESH


def test_a_testbench_setting_in_the_builder_goes_stale(pkg):
    """The reproduction: the sink's queue is set in the builder, not in a class, not in a byte of the
    scenario -- the system was reported fresh."""
    pkg.write(depth=2)
    assert pkg.run() == RAN
    assert pkg.run() == FRESH


def test_a_helper_only_the_check_reads_goes_stale(pkg):
    """The lab's case: the expectation the pysim check holds the run to changed in a helper module
    the builder imports -- pysim's stale verdict was reused."""
    pkg.write(expect=3)
    assert pkg.run() == RAN


def test_a_helper_that_changes_the_scenario_goes_stale(pkg):
    """Caught before too, by the scenario's bytes: kept so it stays caught."""
    pkg.write(n=9)
    assert pkg.run() == RAN


def test_a_data_file_the_scenario_reads_goes_stale(pkg):
    """Not declared: the scenario's bytes follow it."""
    pkg.write(scen_n=6)
    assert pkg.run() == RAN
    assert pkg.run() == FRESH


def test_a_declared_data_file_the_check_reads_goes_stale(pkg):
    """In no byte of the scenario and not Python: seen because the system declares it
    (``HwSystem(sources=...)``)."""
    pkg.write(limit=99)
    assert pkg.run() == RAN
    assert pkg.run() == FRESH


def test_an_undeclared_data_file_the_check_reads_is_not_seen(pkg):
    """The limit of the rule, pinned so it is not mistaken for coverage: data that only the check
    reads, undeclared, is invisible -- declare it."""
    pkg.write(declare=False)
    assert pkg.run() == RAN                     # the builder changed (sources=() now)
    pkg.write(declare=False, limit=99)
    assert pkg.run() == FRESH


def test_design_sources_are_the_builder_and_its_imports_only(pkg):
    from waveflow.build.freshness import declared_sources, design_sources

    sysm = pkg.system()
    files = design_sources(sysm, sysm.elements())
    names = {(p.parent.name, p.name) for p in files}
    assert {(pkg.name, "build.py"), (pkg.name, "helper.py"), (pkg.name, "__init__.py"),
            ("stream_kernel", "stream_kernel.py")} <= names
    import waveflow

    fw = Path(waveflow.__file__).resolve().parent
    assert not any(fw in p.parents for p in files)                   # the framework's digest has it
    assert not any("site-packages" in p.parts for p in files)        # numpy is not walked
    assert not any(p.name == "json" or p.parent.name == "json" for p in files)
    assert declared_sources(sysm) == [(pkg.dir / "limits.json").resolve()]
    # The same set whatever a process imported first: read from the files, not from sys.modules.
    assert design_sources(pkg.system(), pkg.system().elements()) == files


def test_a_twin_header_beside_a_participant_is_in_the_digest():
    """A testbench participant's example-local C++ twin (``BfmModel.header``) is what the RTL run
    builds; a change to it is a change to the run."""
    from waveflow.build.freshness import _twin_headers

    class Twin:
        def bfm_model(self):
            from waveflow.build.composite_gen import BfmModel

            return BfmModel("T", ports=(), header="twin.h")

    got = _twin_headers(None, [Twin()])
    assert got == [(Path(__file__).resolve().parent / "twin.h")]
