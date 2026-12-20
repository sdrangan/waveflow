"""Build what the ``-m xsi`` gates read: every example's csynth RTL, and the codegen and results it needs.

The XSI gates never synthesize (they run with ``synth="check"``: a gate never grades RTL it did not
produce), so a fresh checkout skips or fails most of them until each example has been built through
csynth. This runs those builds, in one command, before ``pytest -m xsi``::

    python -m waveflow.scripts.xsi_prereqs              # build everything (hours: one csynth a top)
    python -m waveflow.scripts.xsi_prereqs --dry-run    # print the builds only
    python -m waveflow.scripts.xsi_prereqs --only rf_shot chest_kr

Three kinds of build, in this order:

* **codegen first** (:data:`BEFORE`): Python-only generators whose output a DAG below reads but does
  not make (``state_toy``'s ``include/`` and ``.tcl``, the interleaver's standalone tops);
* **every build DAG**: each ``*_build.py`` under ``examples/``, ``tests/gates/`` and ``studies/`` that
  calls ``run_dag_cli`` is asked for its steps (``--list-steps``) and run ``--through`` each step whose
  name contains ``csynth`` (``csynth``, ``csynth_abs``, ``<prefix>csynth``). In a folder, the plain
  builds run before the ``*_system_build.py`` ones: a system build consumes the codegen (``include/``,
  ``gen/``) the plain build produces;
* **the rest** (:data:`AFTER`): what the gates read that is not a csynth of a ``*_build.py`` -- a DAG
  under another name, a step that is not a csynth (a pysim result, extracted bursts), a ``.tcl`` with
  no DAG, a build script of its own (``vitis_fft``, the vector unit's gate units).

A csynth that is already fresh is skipped by its own DAG (and a ``.tcl`` top here by its stamp), so a
rerun is cheap. A failed build is reported and the rest carry on; the exit code is 1 if any failed.

Needs Vitis HLS 2025.1 on PATH (``waveflow.toolchain``). When a gate skips naming a build this does
not run, add the build here: this list is what "every prerequisite" means.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: Where the build scripts live, relative to the repository root.
SEARCH = ("examples", "tests/gates", "studies")
PY = sys.executable


@dataclass(frozen=True)
class Build:
    """One build: a command run from the repository root, or a function run in this process."""

    label: str
    argv: tuple[str, ...] = ()
    fn: Callable[[], None] | None = None

    def run(self) -> bool:
        if self.fn is not None:
            try:
                self.fn()
            except Exception as exc:                     # noqa: BLE001 -- report and carry on
                print(f"       {exc}", flush=True)
                return False
            return True
        return subprocess.run(list(self.argv), cwd=ROOT, check=False).returncode == 0


def _module(mod: str, *args: str) -> tuple[str, ...]:
    return (PY, "-m", mod, *args)


def csynth_tcl(folder: str, top: str) -> Callable[[], None]:
    """csynth *top* from ``<folder>/<top>.tcl`` (a top with no DAG) unless its stamp says the RTL on
    disk was built from the sources on disk; stamp it after."""
    def run() -> None:
        from waveflow.build.rtl_digest import write_stamp
        from waveflow.build.system_dag import rtl_problem
        from waveflow.toolchain.toolchain import run_vitis_hls

        root = (ROOT / folder).resolve()
        if rtl_problem(root, top) is None:
            print(f"       {top}: fresh", flush=True)
            return
        r = run_vitis_hls(root / f"{top}.tcl", work_dir=root)
        out = (r.stdout or "") + (r.stderr or "")
        if "WAVEFLOW_CSYNTH_OK" not in out:
            raise RuntimeError(f"csynth of {top} failed:\n{out[-4000:]}")
        write_stamp(root, top)
    return run


#: Python-only codegen a DAG below reads but does not make.
BEFORE: tuple[Build, ...] = (
    Build("examples/state_toy codegen", _module("examples.state_toy.state_toy")),
    Build("examples/interleaver codegen", _module("examples.interleaver.mem_stream_gen")),
)

#: What the gates read that the csynth steps of the ``*_build.py`` DAGs do not make.
AFTER: tuple[Build, ...] = (
    # The pysim rung the absolute-index gates read beside the RTL.
    Build("examples/rf_shot_tx pysim", _module("examples.rf_shot_tx.rf_shot_tx_build", "--through", "pysim")),
    Build("examples/rf_shot_rx pysim", _module("examples.rf_shot_rx.rf_shot_rx_build", "--through", "pysim")),
    # The two-channel tile: its DAG is rf_loopback_xsi, not a *_build.py.
    Build("examples/rf_loopback 2ch", _module("examples.rf_loopback.rf_loopback_xsi", "--through", "csynth_2ch")),
    # The bursts the timing gates read off the traced RTL run.
    Build("examples/mem_copy extract_bursts", _module("examples.mem_copy.mem_copy_build", "--through", "extract_bursts")),
    # Standalone tops synthesized from a .tcl, with no DAG.
    Build("examples/interleaver mem_r_stream.tcl", fn=csynth_tcl("examples/interleaver", "mem_r_stream")),
    Build("examples/interleaver mem_w_stream.tcl", fn=csynth_tcl("examples/interleaver", "mem_w_stream")),
    # Build scripts of their own.
    Build("examples/vitis_fft", _module("examples.vitis_fft.vitis_fft_build")),
    Build("tests/vecunit xsi_units", _module("tests.vecunit.xsi_units")),
    Build("tests/examples systolic_xsi", _module("tests.examples.systolic_xsi")),
)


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
    return [PY, "-m", mod]


def csynth_steps(script: Path) -> list[str]:
    """The script's steps whose name contains ``csynth``, in its own order."""
    r = subprocess.run(_module_cmd(script) + ["--list-steps"], cwd=ROOT,
                       capture_output=True, text=True, timeout=600, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"--list-steps failed:\n{(r.stdout + r.stderr)[-2000:]}")
    return [s.strip() for s in r.stdout.splitlines() if "csynth" in s.strip()]


def dag_builds(scripts: list[Path], failed: list[str]) -> list[Build]:
    """A build per csynth step of each script; a script whose steps cannot be listed is a failure."""
    out: list[Build] = []
    for script in scripts:
        rel = script.relative_to(ROOT)
        try:
            steps = csynth_steps(script)
        except Exception as exc:                         # noqa: BLE001 -- report and carry on
            print(f"[fail] {rel}: {exc}", flush=True)
            failed.append(str(rel))
            continue
        out += [Build(f"{rel} --through {s}", tuple(_module_cmd(script) + ["--through", s]))
                for s in steps]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the builds, run nothing")
    ap.add_argument("--only", nargs="+", metavar="TEXT",
                    help="only builds whose label (a path, then what it builds) contains one of these")
    args = ap.parse_args(argv)

    def keep(label: str) -> bool:
        return not args.only or any(t in label for t in args.only)

    failed: list[str] = []
    scripts = [s for s in build_scripts() if keep(str(s.relative_to(ROOT)))]
    builds = ([b for b in BEFORE if keep(b.label)] + dag_builds(scripts, failed)
              + [b for b in AFTER if keep(b.label)])
    for b in builds:
        print(f"[run ] {b.label}", flush=True)
        if args.dry_run:
            continue
        t0 = time.perf_counter()
        ok = b.run()
        dt = time.perf_counter() - t0
        print(f"[{' ok ' if ok else 'fail'}] {b.label} ({dt:.0f} s)", flush=True)
        if not ok:
            failed.append(b.label)
    if failed:
        print(f"\n{len(failed)} failed:\n  " + "\n  ".join(failed))
        return 1
    print("\nall built")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
