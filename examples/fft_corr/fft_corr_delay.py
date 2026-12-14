"""fft_corr_delay.py -- what the buffered commutators bought the correlator (``plans/ssr_fft_gap_throughput.md``).

    python -m examples.fft_corr.fft_corr_delay            # build both forms, run, write delay.json
    python -m examples.fft_corr.fft_corr_delay --report   # print delay.json

The correlator is built twice through the system flow at RTL: its FFTs' commutators buffered (the default)
and delay lines (``SsrFft(commutator="delay")``).  The default form is the example's own build; the other lives in its own root, ``work/fft_corr_<form>``
(the example's ``src/`` copied in), so the example's build is untouched.  Per scenario it records the
cycle of every status (one a command) and the intervals between them; per build csynth's estimate and
resources for the top.  Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz.
"""
from __future__ import annotations

import argparse
import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from examples.fft_corr.fft_corr_build import HERE, SCENARIOS, TOP, WORK_DIR, build_dag
from waveflow.build.build import BuildConfig
from waveflow.dsp.ssr_fft.hls import COMMUTATORS, DEFAULT_COMMUTATOR

REPO = HERE.parents[1]
#: Short roots: a long build path makes csynth fail silently on Windows.
WORK = REPO / "work"
RECORD = HERE / "delay.json"
#: The scenarios measured: the two-command test, the long command, and the one-pair commands back to back.
KINDS = ("test", "long", "stream")
TOOLS = "Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz"


def root_of(form: str) -> Path:
    """The default form is the example's own build; the other has a root of its own."""
    return HERE if form == DEFAULT_COMMUTATOR else WORK / f"fft_corr_{form}"


def build(form: str) -> Path:
    """The correlator with *form* commutators through each measured scenario's ``compare``."""
    root = root_of(form)
    if root != HERE:
        root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(HERE / "src", root / "src", dirs_exist_ok=True)
    dag = build_dag(work_dir=root / WORK_DIR, commutator=form)
    prefix = {k: p for p, k in SCENARIOS.items()}
    for kind in KINDS:
        res = dag.run(BuildConfig(root_dir=root, params={"synth": "build"}), through=f"{prefix[kind]}compare")
        bad = {n: r.message for n, r in res.items() if not r.success}
        if bad:
            raise RuntimeError(f"{form} {kind}: {bad}")
    return root


def _cycles(work: Path, port: str) -> list[int]:
    return np.fromfile(work / "traces" / port / "cycles.bin", dtype="<u8").astype(np.int64).tolist()


def _compared_clean(work: Path) -> bool:
    return json.loads((work / "compare.json").read_text(encoding="utf-8"))["trace_mismatches"] == []


def csynth(root: Path) -> dict:
    """The top's estimate (ns) and resources from csynth's report."""
    (xml,) = root.glob("*_proj/solution1/syn/report/csynth.xml")
    r = ET.parse(xml).getroot()
    res = r.find("AreaEstimates/Resources")
    return {"estimate_ns": float(r.findtext("PerformanceEstimates/SummaryOfTimingAnalysis/EstimatedClockPeriod")),
            **{k: int(res.findtext(k)) for k in ("BRAM_18K", "DSP", "FF", "LUT", "URAM")}}


def measure(form: str) -> dict:
    root = root_of(form)
    prefix = {k: p for p, k in SCENARIOS.items()}
    out = {"csynth": csynth(root), "scenarios": {}}
    for kind in KINDS:
        work = root / WORK_DIR / f"{prefix[kind]}{TOP}"
        st = _cycles(work, "m_status")
        out["scenarios"][kind] = {"compared_clean": _compared_clean(work), "status": st,
                                  "intervals": np.diff(st).tolist()}
    return out


def write_record(rec: dict) -> None:
    RECORD.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true", help="print the record, build nothing")
    ap.add_argument("--forms", nargs="+", default=list(COMMUTATORS), choices=COMMUTATORS)
    a = ap.parse_args()
    if not a.report:
        rec = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {"tools": TOOLS}
        for form in a.forms:
            build(form)
            rec[form] = measure(form)
            write_record(rec)
    print(RECORD.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
