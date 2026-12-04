"""tools.py -- install the processor model's ground-truth tools, gem5 and McPAT, at their pinned versions.

The calibration of :mod:`waveflow.cpu` measures kernels on **gem5** (cycles) and prices their activity
with **McPAT** (energy, area).  Neither is shipped with Waveflow: gem5 is a multi-gigabyte build of a
third-party simulator, made inside gem5's own dependency image, and McPAT a native build with its
compiler flags overridden.  What Waveflow ships is the recipe, pinned to the versions the shipped
platform ``a53_hpi_1200mhz_gem5v25_1_vitis2025_1`` was calibrated with, and the place to put them:

    waveflow tools status                 # where each tool is looked for, and whether it is usable
    waveflow tools install gem5 mcpat     # clone, check the pinned commit, build in Docker
    waveflow tools install gem5 --dry-run # print the commands only

Where the tools live (the first that is set):

* ``WAVEFLOW_GEM5_ROOT`` / ``WAVEFLOW_MCPAT_ROOT``: one tool's folder;
* ``WAVEFLOW_TOOLS_ROOT``: a folder holding ``gem5/`` and ``mcpat/``;
* ``~/.local/share/waveflow/tools`` (``$XDG_DATA_HOME/waveflow/tools`` when that is set).

The recipe is the one the platform was built with (``plans/cpu_model.md``, step 2, 2026-10-08): gem5
``v25.1.0.1`` at ``c8222cc6``, ``build/ARM/gem5.opt`` with scons in
``ghcr.io/gem5/ubuntu-24.04_all-dependencies:v25-1``, and ``util/m5``'s ``libm5.a`` cross-built for
arm64 with the aarch64 gcc a Vitis install bundles; McPAT at ``74d4759f`` built in the same image with
``make CXX=g++ CC=gcc`` (overriding ``mcpat.mk``'s ``-m32``; no source change).  An install writes
``WAVEFLOW_BUILD.json`` beside each tool -- the commit, the image and its digest, the cross compiler,
the commands and their times -- because a measured number belongs to its tools.

An existing build is used where it is: move or copy the tool's folder to the default (the runner
mounts gem5 at ``/gem5`` whatever its host path), or point the variable at it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: gem5: the tag and the commit it must resolve to (the shipped corpus's ``gem5_commit``).
GEM5_URL = "https://github.com/gem5/gem5"
GEM5_TAG = "v25.1.0.1"
GEM5_COMMIT = "c8222cc67a399bfc01e8658dd14b30d5bfd634f9"
#: The image gem5 is built and run in.
GEM5_IMAGE = "ghcr.io/gem5/ubuntu-24.04_all-dependencies:v25-1"
#: McPAT: HP's repository at the commit the platform's energy and area were computed with.
MCPAT_URL = "https://github.com/HewlettPackard/mcpat"
MCPAT_COMMIT = "74d4759f3ba2dff8f5a69e07a68efdb46b42fb8c"

TOOLS = ("gem5", "mcpat")
BUILD_RECORD = "WAVEFLOW_BUILD.json"


def tools_root() -> Path:
    """The folder holding ``gem5/`` and ``mcpat/`` unless a tool's own variable says otherwise."""
    env = os.environ.get("WAVEFLOW_TOOLS_ROOT")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "waveflow" / "tools"


def default_gem5_root() -> Path:
    env = os.environ.get("WAVEFLOW_GEM5_ROOT")
    return Path(env).expanduser() if env else tools_root() / "gem5"


def default_mcpat_root() -> Path:
    env = os.environ.get("WAVEFLOW_MCPAT_ROOT")
    return Path(env).expanduser() if env else tools_root() / "mcpat"


def tool_root(tool: str) -> Path:
    if tool == "gem5":
        return default_gem5_root()
    if tool == "mcpat":
        return default_mcpat_root()
    raise ValueError(f"unknown tool {tool!r}; one of {TOOLS}")


def missing_hint(tool: str, path: Path, var: str) -> str:
    """The message a runner gives when its tool is not there."""
    return (f"no {tool} build at {path} -- run `waveflow tools install {tool}`, "
            f"or set {var} to an existing build")


# ----------------------------------------------------------------------------------------------------
# The cross compiler libm5 is built with, and how it is seen inside the image
# ----------------------------------------------------------------------------------------------------

_SYSTEM_DIRS = {Path("/"), Path("/usr"), Path("/usr/local"), Path("/opt"), Path("/bin")}


def cross_mount(cc: str) -> Path:
    """The host folder to mount (read-only, at the same path) so *cc* runs inside the image.

    A Vitis-bundled gcc (``.../Vitis/<ver>/gnu/aarch64/lin/aarch64-linux/bin/aarch64-linux-gnu-gcc``)
    finds its sysroot relative to itself, so the folder above ``gnu/`` is mounted.  Otherwise the
    compiler's install prefix (the parent of its ``bin/``); a system folder is refused, since mounting
    it over the image's own would break the image.
    """
    p = Path(cc).resolve()
    parts = p.parts
    if "gnu" in parts:
        i = len(parts) - 1 - parts[::-1].index("gnu")
        root = Path(*parts[:i])
    else:
        root = p.parent.parent
    if root in _SYSTEM_DIRS:
        raise RuntimeError(
            f"the aarch64 gcc {cc} lives under {root}, which cannot be mounted into the gem5 image; "
            "set WAVEFLOW_AARCH64_GCC to a self-contained toolchain (the one Vitis bundles: "
            "<Vitis>/gnu/aarch64/lin/aarch64-linux/bin/aarch64-linux-gnu-gcc)")
    return root


# ----------------------------------------------------------------------------------------------------
# Install
# ----------------------------------------------------------------------------------------------------

Runner = Callable[[list[str], Path | None], str]


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-30:]
        raise RuntimeError(f"failed ({proc.returncode}): {' '.join(cmd)}\n" + "\n".join(tail))
    return proc.stdout


@dataclass
class Install:
    """One tool's install: the commands in order, run or printed."""

    tool: str
    root: Path
    jobs: int = 8
    image: str = GEM5_IMAGE
    cc: str | None = None
    force: bool = False
    dry_run: bool = False
    run: Runner = _run
    steps: list[dict[str, Any]] = field(default_factory=list)

    # -- helpers ---------------------------------------------------------------------------------

    def _docker(self, workdir: str, *args: str, extra: tuple[str, ...] = ()) -> list[str]:
        uid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "0:0"
        return ["docker", "run", "--rm", "-u", uid, "-e", "HOME=/tmp",
                "-v", f"{self.root}:/work", *extra, "-w", workdir, self.image, *args]

    def _step(self, name: str, cmd: list[str], cwd: Path | None = None,
              done: Path | None = None) -> None:
        if done is not None and done.exists() and not self.force:
            self.steps.append({"step": name, "skipped": f"{done} exists"})
            return
        rec: dict[str, Any] = {"step": name, "cmd": " ".join(cmd)}
        if self.dry_run:
            rec["dry_run"] = True
            self.steps.append(rec)
            return
        t0 = time.time()
        self.run(cmd, cwd)
        rec["seconds"] = round(time.time() - t0, 1)
        self.steps.append(rec)

    def _clone(self, url: str, commit: str, tag: str | None) -> None:
        if (self.root / ".git").exists():
            self.steps.append({"step": "clone", "skipped": f"{self.root} is a checkout"})
        else:
            if not self.dry_run:
                self.root.parent.mkdir(parents=True, exist_ok=True)
            if tag:
                cmd = ["git", "clone", "--branch", tag, "--depth", "1", url, str(self.root)]
            else:
                cmd = ["git", "clone", url, str(self.root)]
            self._step("clone", cmd)
            if not tag:
                self._step("checkout", ["git", "-C", str(self.root), "checkout", commit])
        if self.dry_run:
            return
        head = self.run(["git", "-C", str(self.root), "rev-parse", "HEAD"], None).strip()
        if head != commit:
            raise RuntimeError(
                f"{self.tool} at {self.root} is at {head}, not the pinned {commit}: "
                "check it out (or install into an empty folder) before building")
        self.steps.append({"step": "check commit", "commit": head})

    # -- the two recipes -------------------------------------------------------------------------

    def gem5(self) -> None:
        self._clone(GEM5_URL, GEM5_COMMIT, GEM5_TAG)
        self._step("pull image", ["docker", "pull", self.image])
        self._step("gem5.opt", self._docker("/work", "scons", "build/ARM/gem5.opt", f"-j{self.jobs}"),
                   done=self.root / "build/ARM/gem5.opt")
        cc = self.cc or _default_cc()
        if not cc and self.dry_run:
            cc = "/tools/Xilinx/Vitis/2025.1/gnu/aarch64/lin/aarch64-linux/bin/aarch64-linux-gnu-gcc"
            self.steps.append({"step": "cross gcc", "skipped": f"none found; shown with {cc}"})
        if not cc:
            raise RuntimeError("no aarch64-linux-gnu-gcc for libm5.a (set WAVEFLOW_AARCH64_GCC, or "
                               "install Vitis 2025.1, which bundles one)")
        mount = cross_mount(cc)
        prefix = cc.removesuffix("gcc")
        self._step("libm5.a", self._docker(
            "/work/util/m5", "scons", f"arm64.CROSS_COMPILE={prefix}",
            "build/arm64/out/m5", "build/arm64/out/libm5.a",
            extra=("-v", f"{mount}:{mount}:ro")),
            done=self.root / "util/m5/build/arm64/out/libm5.a")
        self.cc = cc

    def mcpat(self) -> None:
        self._clone(MCPAT_URL, MCPAT_COMMIT, None)
        self._step("pull image", ["docker", "pull", self.image])
        # mcpat.mk sets CXX = g++ -m32 and CC = gcc -m32; the 64-bit build is the platform's
        self._step("mcpat", self._docker("/work", "make", "CXX=g++", "CC=gcc", f"-j{self.jobs}"),
                   done=self.root / "mcpat")

    # -- record ----------------------------------------------------------------------------------

    def record(self) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "tool": self.tool, "root": str(self.root), "image": self.image,
            "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "steps": self.steps,
        }
        if self.tool == "gem5":
            rec.update(url=GEM5_URL, tag=GEM5_TAG, commit=GEM5_COMMIT, cross_gcc=self.cc)
            if self.cc and not self.dry_run:
                rec["cross_gcc_version"] = self.run([self.cc, "--version"], None).splitlines()[0]
        else:
            rec.update(url=MCPAT_URL, commit=MCPAT_COMMIT, make="CXX=g++ CC=gcc (overrides -m32)")
        if not self.dry_run:
            try:
                rec["image_digest"] = self.run(
                    ["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", self.image],
                    None).strip()
            except RuntimeError:
                rec["image_digest"] = None
        return rec


def _default_cc() -> str | None:
    from waveflow.cpu.calib.gem5 import default_cross_gcc

    return default_cross_gcc()


def install(tools: list[str], *, root: Path | None = None, jobs: int = 8, force: bool = False,
            dry_run: bool = False, run: Runner = _run) -> dict[str, Any]:
    """Install each of *tools* (``gem5``, ``mcpat``) at its pinned version; *root* overrides
    :func:`tools_root` for both.  Resumable: a step whose output exists is skipped unless *force*."""
    if not dry_run and shutil.which("docker") is None and run is _run:
        return {"error": "docker is not on PATH: gem5 and McPAT are built in "
                         f"{GEM5_IMAGE}"}
    if not dry_run and shutil.which("git") is None and run is _run:
        return {"error": "git is not on PATH"}
    out: dict[str, Any] = {"tools": {}}
    for tool in tools:
        if tool not in TOOLS:
            return {"error": f"unknown tool {tool!r}; one of {', '.join(TOOLS)}"}
        where = (root / tool) if root is not None else tool_root(tool)
        inst = Install(tool, where.expanduser().resolve(), jobs=jobs, force=force,
                       dry_run=dry_run, run=run)
        try:
            getattr(inst, tool)()
        except RuntimeError as exc:
            out["tools"][tool] = {"root": str(inst.root), "steps": inst.steps}
            out["error"] = f"{tool}: {exc}"
            return out
        rec = inst.record()
        if not dry_run:
            (inst.root / BUILD_RECORD).write_text(json.dumps(rec, indent=2) + "\n")
        out["tools"][tool] = rec
    if not dry_run:
        out["status"] = status()
    return out


# ----------------------------------------------------------------------------------------------------
# Status
# ----------------------------------------------------------------------------------------------------


def status() -> dict[str, Any]:
    """Where each tool is looked for, whether the runner can use it, and what built it."""
    from waveflow.cpu.calib.gem5 import Gem5Runner
    from waveflow.cpu.calib.mcpat import Mcpat

    out: dict[str, Any] = {"tools_root": str(tools_root())}
    for tool, root, why in (("gem5", default_gem5_root(), Gem5Runner(gem5_root=default_gem5_root())
                             .unavailable()),
                            ("mcpat", default_mcpat_root(), Mcpat(default_mcpat_root()).unavailable())):
        ent: dict[str, Any] = {"root": str(root), "usable": why is None}
        if why:
            ent["why_not"] = why
        rec = root / BUILD_RECORD
        if rec.is_file():
            ent["build"] = {k: v for k, v in json.loads(rec.read_text()).items() if k != "steps"}
        if (root / ".git").exists():
            head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                                  capture_output=True, text=True, check=False).stdout.strip()
            pinned = GEM5_COMMIT if tool == "gem5" else MCPAT_COMMIT
            ent["commit"] = head
            ent["pinned"] = head == pinned
        out[tool] = ent
    return out


__all__ = ["GEM5_COMMIT", "GEM5_IMAGE", "GEM5_TAG", "GEM5_URL", "MCPAT_COMMIT", "MCPAT_URL", "TOOLS",
           "cross_mount", "default_gem5_root", "default_mcpat_root", "install", "missing_hint",
           "status", "tool_root", "tools_root"]
