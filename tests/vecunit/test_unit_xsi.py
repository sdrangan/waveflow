"""The vector unit at RTL (Stage 5 of ``plans/vecunit_new.md``): each unit in its own harness through
the system flow -- codegen, the csynth'd top, XSI -- and every output burst and status equal to pysim's,
which equals the interpreter's: the generic unit on random jobs over every instruction form, the CG
unit (four solves) and the matched-filter unit (four frames, long vectors).  The 128-bit builds (Stage
9a) were gated until 2026-12-20; they are recorded in each example's ``measured.json`` and re-measured by
hand (AGENTS.md, Tests).  Each unit builds in its own root, so each test runs on a worker of its own in a
parallel run (``tests/conftest.py::XDIST_PER_TEST``).

The gates grade RTL they did not produce (``synth="check"``): each unit's top is built once into its
root under ``tests/vecunit/_xsi_work/`` by ``python -m tests.vecunit.xsi_units`` (run by
``python -m waveflow.scripts.xsi_prereqs``), and a gate whose top is missing or stale skips, naming that
command."""

from __future__ import annotations

import pytest

from tests.vecunit import xsi_units as X
from waveflow.toolchain import toolchain


def _run(name: str):
    if not toolchain.find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim)")
    bad = X.run(name, "compare", synth="check")
    if any("does not run csynth" in m for m in bad.values()):
        pytest.skip(f"XSI gate prerequisite missing: the {name} unit's csynth -- build it with "
                    f"python -m tests.vecunit.xsi_units {name}")
    assert not bad, bad


@pytest.mark.xsi
def test_xsi_generic_unit():
    _run("generic")


@pytest.mark.xsi
def test_xsi_cg_unit():
    _run("cg")


@pytest.mark.xsi
def test_xsi_matched_filter_unit():
    _run("mf")


@pytest.mark.xsi
def test_xsi_toy_unit():
    """The toy kernels (``examples/vecunit``), the scalar extensions and the result shift among them
    (``plans/vecunit_future.md`` F2, F4): a build with ``rs_max`` 15."""
    _run("toy")


@pytest.mark.xsi
def test_xsi_toy_unit_fused_dependent_passes():
    """F7 at RTL: ``poly``'s two dependent passes fused into one run at ``VL`` 64 (``fuse_raw_vl``
    64), bit-exact; and the build's fused loop is shallower than 64, which is what makes it safe."""
    from waveflow.vecunit import report

    _run("toy_fused64")
    _ii, depth = report.loop_schedule(X.root("toy_fused64"))["run"]
    assert depth < 64, f"the fused loop is {depth} deep: fuse_raw_vl 64 would not be safe"
