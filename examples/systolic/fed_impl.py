"""fed_impl.py -- the fed systolic engine implemented: Vivado out of context at 4 ns, against csynth's
estimates (``plans/systolic_engine_fed.md``; the design-space study's request of 2026-11-28).

    python -m examples.systolic.fed_impl run    --root DIR [--points ...]   # Vivado on each csynth'd point
    python -m examples.systolic.fed_impl report --root DIR [--points ...] [--suffix S]   # -> fed_impl.json

The points are ``engine_csim.FED_POINTS`` -- 16 x 16 at 512 bits and 8 x 8 at 256, ``GRAM``, ``Kmax``
256 -- whose csynth projects ``fed_measure csynth`` (or the harness's ``csynth`` step) left under
``<root>/<point>/systolic_engine_proj``.  ``run`` calls ``export_design -flow impl`` in that project:
Vivado's out-of-context synthesis, placement and routing at the solution's 4 ns (Vitis HLS / Vivado
2025.1).  ``report`` reads the implemented utilization (LUT, FF, DSP, BRAM, URAM: the export report and
the routed utilization; BRAM in 18K units, a RAMB36 two) and the routed timing (WNS from the timing
summary), beside csynth's estimate.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from datetime import date
from pathlib import Path

from examples.systolic import aoa_points as AP
from examples.systolic import engine_csim as EC
from examples.systolic import engine_harness as EH
from examples.systolic.systolic_measure import _resources

HERE = Path(__file__).resolve().parent
OUT = HERE / "fed_impl.json"
TOP = EH.KERNEL
#: The points: the gate's two (``engine_csim.FED_POINTS``) and the emitter search's 8 x 8 fed point
#: (``aoa_points``: ``Nmax`` 256 directions), whose csynth ``aoa_points`` leaves under its own root.
POINTS = {**EC.FED_POINTS, "r8c8l8_fed": {**AP.SEARCH, **AP.FED8}}
_TCL = """\
open_project {top}_proj
open_solution solution1
if {{[catch {{export_design -flow impl -rtl verilog}} res]}} {{ puts "IMPL_ERROR: $res"; exit 2 }}
puts "IMPL_OK"
exit 0
"""


def impl_dir(root: Path, name: str, top: str = TOP) -> Path:
    return Path(root) / name / f"{top}_proj" / "solution1" / "impl"


def run(name: str, root: Path, top: str = TOP) -> dict:
    """Vivado implementation of one csynth'd point; its log and wall time beside the project."""
    from waveflow.toolchain import toolchain

    out = Path(root) / name
    if not (out / f"{top}_proj" / "solution1" / "syn" / "report" / "csynth.xml").is_file():
        raise FileNotFoundError(f"{name}: no csynth under {out}")
    vtop = out / f"{top}_proj" / "solution1" / "syn" / "verilog" / f"{top}.v"
    if vtop.is_file() and "feed_TDATA" in vtop.read_text(encoding="utf-8", errors="replace"):
        # Pmax 1 since plans/systolic_core_v2.md: the array is RTL beside this kernel, which export_design
        # would implement alone
        raise ValueError(f"{name}: {top} joins the RTL systolic array; implement its wrapper with it "
                         "(examples/systolic/engine_scale.py impl3, examples/systolic/core_impl.py)")
    (out / "impl.tcl").write_text(_TCL.format(top=top), encoding="utf-8")
    t = time.perf_counter()
    try:
        r = toolchain.run_vitis_hls(out / "impl.tcl", work_dir=out, capture_output=True)
        log = (r.stdout or "") + (r.stderr or "")
    except subprocess.CalledProcessError as exc:
        log = f"IMPL_FAILED: {exc}\n" + (exc.stdout or "") + (exc.stderr or "")
    secs = round(time.perf_counter() - t, 1)
    (out / "impl.log").write_text(log, encoding="utf-8")
    (out / "impl.seconds").write_text(f"{secs}\n", encoding="utf-8")
    return {"point": name, "ok": "IMPL_OK" in log, "seconds": secs}


def _first(pattern: str, text: str, cast=float):
    m = re.search(pattern, text, re.MULTILINE)
    return cast(m.group(1)) if m else None


def report(name: str, root: Path, top: str = TOP, params: dict | None = None) -> dict:
    """The implemented point beside its csynth estimate."""
    d = impl_dir(root, name, top)
    exp = (d / "report" / "verilog" / f"{top}_export.rpt").read_text(encoding="utf-8", errors="replace")
    impl = {k: _first(rf"^{lab}:\s+(\d+)", exp, int) for k, lab in
            (("lut", "LUT"), ("ff", "FF"), ("dsp", "DSP"), ("bram", "BRAM"), ("uram", "URAM"), ("srl", "SRL"))}
    impl["cp_post_synth_ns"] = _first(r"^CP achieved post-synthesis:\s+([\d.]+)", exp)
    impl["cp_post_impl_ns"] = _first(r"^CP achieved post-implementation:\s+([\d.]+)", exp)
    impl["timing_met"] = re.search(r"^Timing met", exp, re.MULTILINE) is not None
    impl["tool"] = (_first(r"^Implementation tool:\s+(.+)$", exp, str) or "").strip()
    # WNS: the routed timing summary's setup slack (the first data row under WNS(ns))
    wns = None
    for f in sorted((d / "verilog" / "report").glob("*timing*routed*.rpt")) + \
            sorted((d / "report" / "verilog").glob("*timing*.rpt")):
        txt = f.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"WNS\(ns\)\s+TNS\(ns\).*?\n[-\s]+\n\s*(-?[\d.]+)\s+(-?[\d.]+)", txt, re.DOTALL)
        if m:
            wns, impl["tns_ns"], impl["timing_report"] = float(m.group(1)), float(m.group(2)), f.name
            break
    impl["wns_ns"] = wns
    # the routed utilization: the block RAM as tiles (a RAMB36 is two of the export report's 18K units)
    for f in (d / "verilog" / "report").glob("*utilization_routed.rpt"):
        u = f.read_text(encoding="utf-8", errors="replace")
        impl["bram_tiles"] = _first(r"^\|\s*Block RAM Tile\s*\|\s*([\d.]+)", u)
        impl["ramb36"] = _first(r"^\|\s*RAMB36/FIFO\*?\s*\|\s*(\d+)", u, int)
        impl["ramb18"] = _first(r"^\|\s*RAMB18\s*\|\s*(\d+)", u, int)
        if impl["uram"] is None:
            impl["uram"] = _first(r"^\|\s*URAM\s*\|\s*(\d+)", u, int)
    secs = Path(root) / name / "impl.seconds"
    est = _resources(Path(root) / name / f"{top}_proj")
    ratio = {c: round(impl[c] / est[c], 3) if est.get(c) and impl.get(c) is not None else None
             for c in ("lut", "ff", "dsp", "bram")}
    return {"params": {k: [v.W, v.int_bits] if hasattr(v, "int_bits") else v
                       for k, v in (POINTS[name] if params is None else params).items()},
            "csynth": est, "impl": impl, "impl_over_csynth": ratio,
            "impl_seconds": float(secs.read_text()) if secs.is_file() else None,
            "date": date.today().isoformat()}


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    from concurrent.futures import ThreadPoolExecutor

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--root", required=True)
    ap.add_argument("--points", nargs="*", default=list(EC.FED_POINTS))   # or r8c8l8_fed, --root aoa's
    ap.add_argument("--suffix", default="", help="appended to each point's key in the record")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.what == "run":
        with ThreadPoolExecutor(max_workers=len(a.points)) as ex:
            for r in ex.map(lambda n: run(n, root), a.points):
                print(r, flush=True)
        return
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    for n in a.points:
        data[n + a.suffix] = report(n, root)
        print(n + a.suffix, json.dumps(data[n + a.suffix]["impl"]), flush=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
