"""common.py -- shared helpers for the S0b lab calibration (``plans/toy_shared_memory.md``, S0b).

Every task writes ``~/sundeep/toy/lab/<task>.json``: a header (tool version, part, commit, date,
machine) and a ``rows`` dict keyed by what was measured, so a task re-run skips what is recorded.
Builds go under ``~/sundeep/toy/b`` (short paths); logs under ``~/sundeep/toy/lab/logs``.

Load: :func:`load_snapshot` lists every process of an AMD tool or an XSI testbench on the machine
(any user), with the load average, so each timed run records what ran beside it.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LAB = Path(os.environ.get("TOY_LAB", Path.home() / "sundeep" / "toy" / "lab"))
BUILD = Path(os.environ.get("TOY_BUILD", Path.home() / "sundeep" / "toy" / "b"))
LOGS = LAB / "logs"
VIV = os.environ.get("VIV", "/tools/Xilinx/2025.1/Vivado")
TOOL_VERSION = "Vitis HLS / Vivado 2025.1"
PART = "xczu48dr-ffvg1517-2-e"

#: A process whose command line matches this is a tool job (ours or another user's).
TOOL_RE = re.compile(r"(vivado|vitis|vitis_hls|vitis-run|xsim|xelab|xvlog|xvhdl|csynth|hls_compile|"
                     r"_tb\.bin|xsimk|gem5|vpl|v\+\+)", re.I)


def commit() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                               capture_output=True, text=True).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except Exception:  # noqa: BLE001
        return "unknown"


def header(task: str, **extra) -> dict:
    return {"task": task, "tool": TOOL_VERSION, "vivado": VIV, "part": PART, "commit": commit(),
            "branch": "lab/toy_s0b", "machine": socket.gethostname(), "cores": os.cpu_count(),
            "created": now(), **extra}


def now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


class Results:
    """``<LAB>/<task>.json``: ``{"header": ..., "rows": {key: row}}``, rewritten after each row."""

    def __init__(self, task: str, **extra) -> None:
        self.path = LAB / f"{task}.json"
        LAB.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.data = json.loads(self.path.read_text())
            self.data["header"]["updated"] = now()
            self.data["header"]["commit_last"] = commit()
        else:
            self.data = {"header": header(task, **extra), "rows": {}}

    def has(self, key: str) -> bool:
        return key in self.data["rows"]

    def get(self, key: str):
        return self.data["rows"].get(key)

    def put(self, key: str, row: dict) -> None:
        row = {"recorded": now(), **row}
        self.data["rows"][key] = row
        self.save()

    def save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, indent=1, default=str) + "\n")
        tmp.replace(self.path)

    @property
    def rows(self) -> dict:
        return self.data["rows"]


def tool_procs(exclude_pids: set[int] | None = None) -> list[dict]:
    """Every tool process on the machine (any user): pid, user, %cpu, elapsed, command."""
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,user=,pcpu=,etimes=,args="], capture_output=True,
                         text=True).stdout
    me = os.getpid()
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        pid, ppid, user, pcpu, et, args = parts
        pid = int(pid)
        if pid == me or (exclude_pids and pid in exclude_pids):
            continue
        if "ps -eo" in args or "grep" in args.split()[0:1]:
            continue
        if TOOL_RE.search(args) and "toy_s0b_lab" not in args.split()[0]:
            rows.append({"pid": pid, "ppid": int(ppid), "user": user, "pcpu": float(pcpu),
                         "etime_s": int(et), "cmd": args[:200]})
    return rows


def busy_procs(min_cpu: float = 20.0) -> list[dict]:
    """Every process using more than *min_cpu* %CPU (lifetime average), for the load record."""
    out = subprocess.run(["ps", "-eo", "pid=,user=,pcpu=,etimes=,args="], capture_output=True,
                         text=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        pid, user, pcpu, et, args = parts
        if float(pcpu) >= min_cpu and int(pid) != os.getpid():
            rows.append({"pid": int(pid), "user": user, "pcpu": float(pcpu), "etime_s": int(et),
                         "cmd": args[:160]})
    return rows


def load_snapshot() -> dict:
    la = os.getloadavg()
    return {"t": now(), "loadavg": [round(x, 2) for x in la], "tool_procs": tool_procs(),
            "busy_procs": busy_procs()}


def others_running(own_pids: set[int] | None = None) -> list[dict]:
    """Tool processes not started by this session's process tree (own_pids, and their children)."""
    own = set(own_pids or ())
    procs = tool_procs()
    # Anything descended from this process is ours.
    tree = _descendants(os.getpid())
    return [p for p in procs if p["pid"] not in tree and p["pid"] not in own]


def _descendants(root: int) -> set[int]:
    out = subprocess.run(["ps", "-eo", "pid=,ppid="], capture_output=True, text=True).stdout
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        a, b = line.split()
        kids.setdefault(int(b), []).append(int(a))
    seen, todo = set(), [root]
    while todo:
        p = todo.pop()
        for c in kids.get(p, []):
            if c not in seen:
                seen.add(c)
                todo.append(c)
    return seen


def wait_alone(log, max_wait_s: int = 7200, poll_s: int = 600, own_pids: set[int] | None = None) -> dict:
    """Wait until no other tool job runs (checking every *poll_s*, at most *max_wait_s*).  Returns
    ``{"waited_s", "alone", "others"}``: after the limit the run goes ahead and says what ran."""
    t0 = time.time()
    while True:
        others = others_running(own_pids)
        if not others:
            return {"waited_s": round(time.time() - t0, 1), "alone": True, "others": []}
        if time.time() - t0 >= max_wait_s:
            log(f"still {len(others)} other tool process(es) after {max_wait_s} s: running anyway")
            return {"waited_s": round(time.time() - t0, 1), "alone": False, "others": others}
        log(f"{len(others)} other tool process(es) running ({others[0]['cmd'][:80]}...): "
            f"waiting {poll_s} s")
        time.sleep(poll_s)


def disk_free_gb(path: Path = Path.home()) -> float:
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize / 1e9


def check_disk(log, min_gb: float = 20.0) -> bool:
    free = disk_free_gb()
    if free < min_gb:
        log(f"DISK: only {free:.1f} GB free on /home (< {min_gb} GB): not launching builds")
        return False
    return True


_PHASE = re.compile(r"^WF_PHASE (\w+) ([0-9.]+)\s*$", re.M)


def phases(out: str) -> dict[str, float]:
    """``{phase: seconds}`` from run.sh's WF_PHASE lines."""
    marks = [(m.group(1), float(m.group(2))) for m in _PHASE.finditer(out)]
    res: dict[str, float] = {}
    for (n, t0), (_, t1) in zip(marks, marks[1:]):
        res[n] = round(res.get(n, 0.0) + (t1 - t0), 3)
    return res


def run_sh(work: Path, top: str, tb: str, verb: str, vec: "Path | None" = None, trace: bool = False,
           tb_cxxflags: str = "", timeout: int = 7200, log=None) -> dict:
    """``bash run.sh <top> <tb> [trace] <verb> [vec]`` in *work*, timed: wall, CPU (children), the
    run.sh phases, ok, and the output's tail."""
    env = os.environ.copy()
    env["VIV"] = VIV
    if tb_cxxflags:
        env["WF_TB_CXXFLAGS"] = tb_cxxflags
    else:
        env.pop("WF_TB_CXXFLAGS", None)
    cmd = ["bash", "run.sh", top, tb] + (["trace"] if trace else []) + [verb] + ([str(vec)] if vec else [])
    r0 = os.times()
    t0 = time.perf_counter()
    p = subprocess.run(cmd, cwd=str(work), env=env, capture_output=True, text=True, timeout=timeout)
    wall = time.perf_counter() - t0
    r1 = os.times()
    out = (p.stdout or "") + (p.stderr or "")
    if verb in ("run", "all"):
        ok = "XSI_EXITCODE=0" in out
    else:
        levels = re.findall(r"(xvlog|xelab|gpp) errorlevel=(\d+)", out)
        ok = bool(levels) and all(v == "0" for _, v in levels)
    res = {"cmd": " ".join(cmd), "rc": p.returncode, "wall_s": round(wall, 3),
           "cpu_s": round((r1.children_user - r0.children_user)
                          + (r1.children_system - r0.children_system), 3),
           "phases": phases(out), "ok": ok, "tail": out[-1500:]}
    if log:
        log(f"  run.sh {verb}{' trace' if trace else ''}: ok={ok} wall={wall:.1f}s phases={res['phases']}")
    return res


def make_logger(name: str):
    LOGS.mkdir(parents=True, exist_ok=True)
    path = LOGS / f"{name}.log"

    def log(msg: str) -> None:
        line = f"{now()} {msg}"
        print(line, flush=True)
        with open(path, "a") as f:
            f.write(line + "\n")
    return log
