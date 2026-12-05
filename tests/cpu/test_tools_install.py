"""``waveflow tools``: where gem5 and McPAT are looked for, and the pinned recipe that installs them.

No Docker here: the install's commands go to a recording runner, and the build itself is checked in the
lab (``-m gem5`` against a fresh install).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from waveflow.cli import main as cli_main
from waveflow.cpu.calib import tools
from waveflow.cpu.calib.gem5 import Gem5Runner
from waveflow.cpu.calib.mcpat import Mcpat

VITIS_GCC = "/tools/Xilinx/Vitis/2025.1/gnu/aarch64/lin/aarch64-linux/bin/aarch64-linux-gnu-gcc"


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for var in ("WAVEFLOW_TOOLS_ROOT", "WAVEFLOW_GEM5_ROOT", "WAVEFLOW_MCPAT_ROOT", "XDG_DATA_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path


def test_the_default_is_no_ones_home_folder(clean_env):
    home = clean_env / "home"
    assert tools.tools_root() == home / ".local/share/waveflow/tools"
    assert Gem5Runner().gem5_root == home / ".local/share/waveflow/tools/gem5"
    assert Mcpat().root == home / ".local/share/waveflow/tools/mcpat"
    for p in (Gem5Runner().gem5_root, Mcpat().root):
        assert "ali" not in p.parts


def test_the_variables_override_in_order(clean_env, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(clean_env / "xdg"))
    assert tools.default_gem5_root() == clean_env / "xdg/waveflow/tools/gem5"
    monkeypatch.setenv("WAVEFLOW_TOOLS_ROOT", str(clean_env / "t"))
    assert tools.default_mcpat_root() == clean_env / "t/mcpat"
    monkeypatch.setenv("WAVEFLOW_GEM5_ROOT", str(clean_env / "g"))
    assert Gem5Runner().gem5_root == clean_env / "g"
    assert tools.default_mcpat_root() == clean_env / "t/mcpat"


def test_a_missing_tool_says_how_to_install_it(clean_env):
    why = Gem5Runner().unavailable()
    assert "waveflow tools install gem5" in why and "WAVEFLOW_GEM5_ROOT" in why
    why = Mcpat().unavailable()
    assert "waveflow tools install mcpat" in why and "WAVEFLOW_MCPAT_ROOT" in why


def test_the_pins_are_the_shipped_platforms():
    """The commit and tag the install checks are the ones the A53 corpus was measured with."""
    corpus = (Path(tools.__file__).resolve().parents[2] / "calib/platforms"
              / "a53_hpi_1200mhz_gem5v25_1_vitis2025_1/cpu/sched_ops/corpus.csv")
    text = corpus.read_text()
    assert tools.GEM5_TAG in text and tools.GEM5_COMMIT in text
    assert tools.GEM5_COMMIT.startswith("c8222cc")
    assert tools.MCPAT_COMMIT.startswith("74d4759f")


def test_the_cross_compiler_is_mounted_from_above_its_gnu_tree():
    assert tools.cross_mount(VITIS_GCC) == Path("/tools/Xilinx/Vitis/2025.1")
    with pytest.raises(RuntimeError, match="WAVEFLOW_AARCH64_GCC"):
        tools.cross_mount("/usr/bin/aarch64-linux-gnu-gcc")


class _Recorder:
    """Stands in for the shell: records each command; ``git rev-parse`` answers a commit."""

    def __init__(self, head: dict[str, str]):
        self.cmds: list[list[str]] = []
        self.head = head

    def __call__(self, cmd, cwd=None):
        self.cmds.append(cmd)
        if cmd[:2] == ["git", "-C"] and cmd[3:] == ["rev-parse", "HEAD"]:
            return self.head[Path(cmd[2]).name] + "\n"
        if cmd[:1] == ["git"] and cmd[1] == "clone":
            Path(cmd[-1]).mkdir(parents=True)
            (Path(cmd[-1]) / ".git").mkdir()
        if "--version" in cmd:
            return "aarch64-linux-gnu-gcc (GCC) 13.3.0\n"
        if cmd[:3] == ["docker", "image", "inspect"]:
            return "ghcr.io/gem5/ubuntu-24.04_all-dependencies@sha256:00\n"
        return ""


def test_the_install_runs_the_recipe_and_records_it(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_default_cc", lambda: VITIS_GCC)
    rec = _Recorder({"gem5": tools.GEM5_COMMIT, "mcpat": tools.MCPAT_COMMIT})
    out = tools.install(["gem5", "mcpat"], root=tmp_path, jobs=4, run=rec)
    assert "error" not in out, out
    flat = [" ".join(c) for c in rec.cmds]
    assert any(f"clone --branch {tools.GEM5_TAG} --depth 1" in c for c in flat)
    assert any(c.endswith("scons build/ARM/gem5.opt -j4") for c in flat)
    m5 = next(c for c in flat if "libm5.a" in c)
    assert "arm64.CROSS_COMPILE=" + VITIS_GCC.removesuffix("gcc") in m5
    assert "-v /tools/Xilinx/Vitis/2025.1:/tools/Xilinx/Vitis/2025.1:ro" in m5
    assert any(f"checkout {tools.MCPAT_COMMIT}" in c for c in flat)
    assert any(c.endswith("make CXX=g++ CC=gcc -j4") for c in flat)
    for tool, commit in (("gem5", tools.GEM5_COMMIT), ("mcpat", tools.MCPAT_COMMIT)):
        build = json.loads((tmp_path / tool / tools.BUILD_RECORD).read_text())
        assert build["commit"] == commit and build["image"] == tools.GEM5_IMAGE
        assert build["image_digest"].endswith("sha256:00")
    assert json.loads((tmp_path / "gem5" / tools.BUILD_RECORD).read_text())["cross_gcc_version"]


def test_a_checkout_at_another_commit_is_refused(tmp_path, monkeypatch):
    (tmp_path / "gem5" / ".git").mkdir(parents=True)
    rec = _Recorder({"gem5": "0" * 40})
    out = tools.install(["gem5"], root=tmp_path, run=rec)
    assert "not the pinned" in out["error"]
    assert not any(c[:2] == ["docker", "run"] for c in rec.cmds)


def test_finished_steps_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_default_cc", lambda: VITIS_GCC)
    (tmp_path / "gem5" / ".git").mkdir(parents=True)
    (tmp_path / "gem5/build/ARM").mkdir(parents=True)
    (tmp_path / "gem5/build/ARM/gem5.opt").write_text("")
    rec = _Recorder({"gem5": tools.GEM5_COMMIT})
    tools.install(["gem5"], root=tmp_path, run=rec)
    assert not any("build/ARM/gem5.opt" in " ".join(c) for c in rec.cmds if c[:2] == ["docker", "run"])
    assert any("libm5.a" in " ".join(c) for c in rec.cmds)


def test_the_cli_dry_run_prints_the_commands(tmp_path, capsys):
    assert cli_main(["tools", "install", "mcpat", "--dry-run", "--root", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    cmds = [s.get("cmd", "") for s in out["tools"]["mcpat"]["steps"]]
    assert any("make CXX=g++ CC=gcc" in c for c in cmds)
    assert not (tmp_path / "mcpat").exists()
    assert cli_main(["tools", "status", "--text"]) == 0
    assert "gem5" in capsys.readouterr().out
