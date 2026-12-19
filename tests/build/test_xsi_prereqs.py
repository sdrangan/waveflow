"""``python -m waveflow.scripts.xsi_prereqs``: it finds the build scripts the XSI gates depend on, and
runs a folder's plain builds before its system builds (a system build consumes their codegen)."""
from waveflow.scripts.xsi_prereqs import ROOT, build_scripts


def test_finds_the_example_builds():
    rel = [str(p.relative_to(ROOT)) for p in build_scripts()]
    assert "examples/chest_kr/chest_build.py" in rel
    assert any(r.startswith("tests/gates/") for r in rel)


def test_plain_builds_come_before_system_builds_in_a_folder():
    scripts = build_scripts()
    for i, p in enumerate(scripts):
        if p.name.endswith("_system_build.py"):
            later = scripts[i + 1:]
            assert not any(q.parent == p.parent and not q.name.endswith("_system_build.py")
                           for q in later), p


def test_a_missing_build_is_a_prerequisite_and_a_real_failure_is_not():
    from tests.examples._system_run import _is_prerequisite

    assert _is_prerequisite("chest: no csynth RTL for chest at x (synth='check' does not run csynth: "
                            "build the example, e.g. its *_build script --through csynth)")
    assert _is_prerequisite("Source file not found: examples/rf_shot_tx/include")
    assert not _is_prerequisite("2 trace mismatches")
    assert not _is_prerequisite(None)


def test_every_extra_build_names_a_module_and_a_tcl_that_exist():
    """The hand-listed builds (codegen first, the rest after the DAGs) name real modules: a renamed
    example must not leave the list running nothing."""
    import importlib.util

    from waveflow.scripts.xsi_prereqs import AFTER, BEFORE

    for b in BEFORE + AFTER:
        if b.argv:
            assert b.argv[1] == "-m" and importlib.util.find_spec(b.argv[2]), b.label
        else:
            folder, tcl = b.label.split()
            assert (ROOT / folder).is_dir() and tcl.endswith(".tcl"), b.label


def test_a_csynth_step_under_another_name_is_found():
    """``csynth_abs`` and ``inc_csynth`` are csynth steps too: the absolute-index builds were missed
    when only names ending in ``csynth`` counted."""
    from waveflow.scripts import xsi_prereqs as X

    script = ROOT / "examples/rf_shot_rx/rf_shot_rx_build.py"
    assert "csynth_abs" in X.csynth_steps(script)
