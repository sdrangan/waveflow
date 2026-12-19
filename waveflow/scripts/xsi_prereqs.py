"""Build what the ``-m xsi`` gates read: every example's csynth RTL, and the codegen it needs.

The XSI gates never synthesize (they run with ``synth="check"``: a gate never grades RTL it did not
produce), so a fresh checkout skips or fails most of them until each example has been built through
csynth. This runs those builds, in one command, before ``pytest -m xsi``::

    python -m waveflow.scripts.xsi_prereqs              # build everything (hours: one csynth a top)
    python -m waveflow.scripts.xsi_prereqs --dry-run    # print the commands only
    python -m waveflow.scripts.xsi_prereqs --only rf_shot chest_kr

It finds every build script (``*_build.py``) under ``examples/``, ``tests/gates/`` and ``studies/``,
asks each for its steps (``--list-steps``) and runs it ``--through`` each step whose name ends in
``csynth`` (``csynth``, ``csynth_abs``, ``<prefix>csynth``). In a folder, the plain builds run before
the ``*_system_build.py`` ones: a system build consumes the codegen (``include/``, ``gen/``) the plain
build produces. A csynth that is already fresh is skipped by its own DAG, so a rerun is cheap. A failed
build is reported and the rest carry on; the exit code is 1 if any failed.

Needs Vitis HLS 2025.1 on PATH (``waveflow.toolchain``). Running ``pytest -m vitis`` first also builds
some of these, but not all: nothing else builds the rest.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: Where the build scripts live, relative to the repository root.
SEARCH = ("examples", "tests/gates", "studies")


def build_scripts(root: Path = ROOT) -> list[Path]:
    """Every ``*_build.py`` that drives a DAG (calls ``run_dag_cli``), plain builds before system
    builds within a folder, folders in name order."""
    found: list[Path] = []
    for top in SEARCH:
        base = root / top
        if not base.is_dir():
            continue
        for p in base.rglob("*_build.py"):
            if "__pycache__" in p.parts or "archive" in p.parts:
                continue
            if "run_dag_cli" in p.read_text(encoding="utf-8", errors="ignore"):
                found.append(p)
    return sorted(found, key=lambda p: (str(p.parent), p.name.endswith("_system_build.py"), p.name))


def _module_cmd(script: Path) -> list[str]:
    """``python -m <dotted path>`` from the repository root: the scripts import each other as
    packages (``tests.gates...``, ``examples...``)."""
    mod = ".".join(script.relative_to(ROOT).with_suffix("").parts)
    return [sys.executable, "-m", mod]


def csynth_steps(script: Path) -> list[str]:
    """The script's steps whose name ends in ``csynth``, in its own order."""
    r = subprocess.run(_module_cmd(script) + ["--list-steps"], cwd=ROOT,
                       capture_output=True, text=True, timeout=600, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"--list-steps failed:\n{(r.stdout + r.stderr)[-2000:]}")
    return [s.strip() for s in r.stdout.splitlines() if s.strip().endswith("csynth")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    ap.add_argument("--only", nargs="+", metavar="TEXT",
                    help="only scripts whose path contains one of these")
    args = ap.parse_args(argv)

    scripts = build_scripts()
    if args.only:
        scripts = [s for s in scripts if any(t in str(s.relative_to(ROOT)) for t in args.only)]
    failed: list[str] = []
    for script in scripts:
        rel = script.relative_to(ROOT)
        try:
            steps = csynth_steps(script)
        except Exception as exc:                         # noqa: BLE001 -- report and carry on
            print(f"[fail] {rel}: {exc}", flush=True)
            failed.append(str(rel))
            continue
        for step in steps:
            cmd = _module_cmd(script) + ["--through", step]
            print(f"[run ] {rel} --through {step}", flush=True)
            if args.dry_run:
                continue
            t0 = time.perf_counter()
            r = subprocess.run(cmd, cwd=ROOT, check=False)
            dt = time.perf_counter() - t0
            if r.returncode != 0:
                print(f"[fail] {rel} --through {step} ({dt:.0f} s)", flush=True)
                failed.append(f"{rel} --through {step}")
            else:
                print(f"[ ok ] {rel} --through {step} ({dt:.0f} s)", flush=True)
    if failed:
        print(f"\n{len(failed)} failed:\n  " + "\n  ".join(failed))
        return 1
    print("\nall built")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
