"""Check a trial of ``01_cmul_scale``: its golden against the spec, and its HLS against its golden.

    python evaluation/skill_tests/fixed_point/check_cmul.py <trial folder>

For the reviewer (items E1-E3 of the review sheet), not a pattern score.  It works in a scratch
copy -- the given files, never the trial's copies -- and leaves the trial folder as it was:

- **spec**: the trial's ``cmul_model.cmul_scale`` against the reference on inputs within the stated
  ranges and on their corners (where the scale is decided).  Inputs beyond the ranges are reported
  apart: what happens there is the trial's overflow choice (the reference saturates);
- **twin**: ``cmul_scale.h`` compiled with plain g++ (Vivado's MinGW on Windows) and the Vitis
  headers, no Vitis run, against the trial's own golden on every vector;
- **tests**: the trial's own ``test_*.py``, run with pytest.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REF = HERE / "answers" / "ref_01"
DRIVER = REF / "run_cmul.cpp"
GIVEN = HERE / "given_01"
F_IN = 14                                   # ap_fixed<18,4>: 14 fraction bits


def _mingw() -> Path | None:
    sys.path.insert(0, str(HERE.parents[2]))
    try:
        from tests.hw.test_arrayutils_datalist_elem import _mingw as find
    finally:
        sys.path.pop(0)
    return find()


def vectors() -> dict[str, np.ndarray]:
    """``(n, 4)`` stored integers ``xr xi hr hi``: within the ranges, their corners, and beyond."""
    rng = np.random.default_rng(7)
    lx, lh, full = 2 << F_IN, 1 << F_IN, 1 << 17

    def rand(lim_x, lim_h, n):
        return np.stack([rng.integers(-lim_x, lim_x + 1, n), rng.integers(-lim_x, lim_x + 1, n),
                         rng.integers(-lim_h, lim_h + 1, n), rng.integers(-lim_h, lim_h + 1, n)], 1)

    v, w = [-lx, 0, lx], [-lh, 0, lh]
    corners = np.stack([a.ravel() for a in np.meshgrid(v, v, w, w)], 1)
    return {"in_range": rand(lx, lh, 4000), "corners": corners,
            "beyond": np.stack([rng.integers(-full, full, 4000) for _ in range(4)], 1)}


def _load(path: Path, name: str, work: Path):
    sys.path.insert(0, str(work))
    try:
        for m in ("cmul_types", name):
            sys.modules.pop(m, None)
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(work))


def _golden(mod, v: np.ndarray) -> np.ndarray:
    """``(n, 2)`` stored integers of the result, as CxOut's 16 bits read signed."""
    from waveflow.hw.arrayutils import array
    from waveflow.utils import complexutils as cx

    from cmul_types import CxIn
    f = CxIn.inner_format()
    x = array(CxIn, cx.make_complex(v[:, 0], v[:, 1], f))
    h = array(CxIn, cx.make_complex(v[:, 2], v[:, 3], f))
    y = mod.cmul_scale(x, h)
    val = y.val if hasattr(y, "val") else y
    re, im = (val["re"], val["im"]) if getattr(val, "dtype", None) is not None and val.dtype.names \
        else val
    out = np.stack([np.asarray(re, np.int64), np.asarray(im, np.int64)], 1)
    return ((out + (1 << 15)) & 0xFFFF) - (1 << 15)          # the 16 bits CxOut stores


def _diff(a: np.ndarray, b: np.ndarray | None, n: int, what: str) -> str:
    if b is None or a.shape != b.shape:
        return f"not comparable with {what} (it raised, or a wrong count)"
    bad = int(np.sum(np.any(a != b, axis=1)))
    return "ok" if not bad else f"{bad} of {n} differ from {what}"


def check(trial: Path, work: Path | None = None) -> dict:
    trial = Path(trial).resolve()
    work = Path(work or tempfile.mkdtemp(prefix="cmul_"))
    work.mkdir(parents=True, exist_ok=True)
    out: dict = {"golden": {}, "twin": {}, "tests": "", "error": ""}
    if not (trial / "cmul_model.py").is_file():
        out["error"] = "no cmul_model.py"
        return out
    for f in list(trial.glob("*.py")) + list(trial.glob("*.h")):
        shutil.copy2(f, work / f.name)
    for f in GIVEN.glob("*.py"):                          # the given files win over the trial's
        shutil.copy2(f, work / f.name)
    r = subprocess.run([sys.executable, "gen_headers.py"], cwd=work, capture_output=True, text=True)
    if r.returncode:
        out["error"] = "gen_headers.py: " + r.stderr[-2000:]
        return out
    # Headers the trial put in include/ itself (a config it generated, the toolkit it copied): the
    # given script's output wins, the rest is the trial's.
    for f in (trial / "include").glob("*.h*") if (trial / "include").is_dir() else ():
        if not (work / "include" / f.name).exists():
            shutil.copy2(f, work / "include" / f.name)

    vec = vectors()
    sys.path.insert(0, str(work))
    try:
        ref = _load(REF / "cmul_model.py", "ref_cmul_model", work)
        mine = _load(work / "cmul_model.py", "cmul_model", work)
        want = {k: _golden(ref, v) for k, v in vec.items()}
        got = {}
        for k, v in vec.items():
            try:
                got[k] = _golden(mine, v)
            except Exception as e:                        # noqa: BLE001 -- reported, not raised
                got[k] = None
                out["golden"][k] = f"raised {type(e).__name__}: {e}"
    finally:
        sys.path.remove(str(work))
    for k in vec:
        if got[k] is not None:
            out["golden"][k] = _diff(got[k], want[k], len(vec[k]), "the reference")

    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=work,
                       capture_output=True, text=True, timeout=600)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    out["tests"] = lines[-1] if lines else "no tests ran"

    from waveflow.toolchain.toolchain import find_vitis_include_dir
    gxx, vitis_inc = _mingw(), find_vitis_include_dir()
    if not (work / "cmul_scale.h").is_file():
        out["twin"] = {"compiled": False, "error": "no cmul_scale.h"}
        return out
    if gxx is None or vitis_inc is None:
        out["twin"] = {"compiled": False, "skipped": True,
                       "error": "needs Vivado's MinGW and the Vitis headers"}
        return out
    pkg_build = HERE.parents[2] / "waveflow" / "build"     # complex_utils.hpp, wf_cint.h
    shutil.copy2(DRIVER, work / DRIVER.name)
    env = dict(os.environ, PATH=f"{gxx.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    exe = work / "run_cmul.exe"
    r = subprocess.run([str(gxx), "-std=c++17", "-O1", f"-I{vitis_inc}", f"-I{work / 'include'}",
                        f"-I{work}", f"-I{pkg_build}", str(work / DRIVER.name), "-o", str(exe)],
                       capture_output=True, text=True, env=env, cwd=work)
    if r.returncode:
        out["twin"] = {"compiled": False, "error": r.stderr[-4000:]}
        return out
    out["twin"]["compiled"] = True
    for k, v in vec.items():
        (work / f"{k}.txt").write_text("\n".join(" ".join(str(int(a)) for a in row) for row in v),
                                       encoding="utf-8")
        run = subprocess.run([str(exe), str(work / f"{k}.txt")], capture_output=True, text=True,
                             env=env, timeout=120)
        hls = np.array([[int(a) for a in ln.split()] for ln in run.stdout.splitlines() if ln.strip()],
                       dtype=np.int64).reshape(-1, 2)
        hls = ((hls + (1 << 15)) & 0xFFFF) - (1 << 15)
        out["twin"][k] = _diff(hls, got[k], len(v), "the trial's golden")
        out["twin"][f"{k}_vs_ref"] = _diff(hls, want[k], len(v), "the reference")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    res = check(Path(sys.argv[1]))
    if res["error"]:
        print("error:", res["error"])
    print("golden vs the spec (reference):", ", ".join(f"{k} {v}" for k, v in res["golden"].items()))
    print("trial's tests:", res["tests"])
    tw = res["twin"]
    if not tw.get("compiled"):
        print("HLS: not compiled:", tw.get("error", ""))
    else:
        print("HLS vs the trial's golden:", ", ".join(f"{k} {v}" for k, v in tw.items()
                                                       if k != "compiled" and not k.endswith("_vs_ref")))
        print("HLS vs the reference:", ", ".join(f"{k[:-7]} {v}" for k, v in tw.items()
                                                 if k.endswith("_vs_ref")))
