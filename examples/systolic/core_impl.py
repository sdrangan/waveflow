"""core_impl.py -- a csynth'd engine or systolic unit implemented out of context at 4 ns, three times,
differing only in placement (``plans/systolic_core_v2.md``, Phase 1).

    python -m examples.systolic.core_impl synth  --dir BUILD --top TOP [--wrapper MOD]
    python -m examples.systolic.core_impl run    --dir BUILD --runs default explore alt
    python -m examples.systolic.core_impl report --dir BUILD

``BUILD`` is a build directory of ``engine_scale`` (``<point>_<tag>``, ``unit_a<A>_<tag>``): its csynth
project ``<top>_proj`` is read as it is.  A top with hand-written RTL beside it (the ``rtl_array`` core)
is implemented as its wrapper -- the csynth'd kernel, ``waveflow/build/rtl/systolic_array.v`` and the
wrapper ``wrapper_gen`` renders for it -- so the RTL array is inside the measured scope, as it is in the
design.  Every build, the baseline included, goes through this one flow (Vivado 2025.1, ``xczu48dr``):

* ``synth``: ``synth_design -mode out_of_context`` (defaults), a 4 ns clock on ``ap_clk``; the
  checkpoint is kept, so the runs differ in implementation only;
* ``run``: ``opt_design``, ``place_design`` with the run's directive, ``phys_opt_design``,
  ``route_design``, all at their defaults otherwise.  The runs: ``default`` (no directive),
  ``explore`` (``-directive Explore``), ``alt`` (``-directive AltSpreadLogic_high``: a placement driven
  by spreading, not timing -- Vivado 2025.1's placer has no seed), ``net`` (``-directive
  ExtraNetDelay_high``); where two land on one placement (the 16 x 16 engine: Default and Explore), the
  others still give three;
* ``report``: per run WNS / TNS / WHS, failing endpoints, the worst path (its source and destination,
  levels, route share, the largest fanout on it), LUT / FF / DSP / BRAM, into ``BUILD/impl.json``.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from pathlib import Path

PART = "xczu48dr-ffvg1517-2-e"
VIVADO = "/tools/Xilinx/2025.1/Vivado/bin/vivado"
RTL_DIR = Path(__file__).resolve().parents[2] / "waveflow" / "build" / "rtl"
#: The placement of each run (``place_design -directive``); ``None`` is the default.  ``net``
#: (``ExtraNetDelay_high``: long and high-fanout nets weighted pessimistically) because Explore placed the
#: 16 x 16 engine exactly as the default did -- three runs must be three placements.
RUNS = {"default": None, "alt": "AltSpreadLogic_high", "net": "ExtraNetDelay_high", "explore": "Explore"}

_SYNTH = """\
set_param general.maxThreads {threads}
foreach f [glob -nocomplain {vdir}/*.v] {{ read_verilog $f }}
{extra}
synth_design -top {top} -part {part} -mode out_of_context
create_clock -period 4.000 -name ap_clk [get_ports ap_clk]
write_checkpoint -force post_synth.dcp
report_utilization -file synth_util.rpt
report_timing_summary -file synth_timing.rpt
puts "CORE_IMPL_SYNTH_OK"
"""

_RUN = """\
set_param general.maxThreads {threads}
open_checkpoint ../post_synth.dcp
opt_design
place_design {place}
phys_opt_design
route_design
report_timing_summary -max_paths 20 -report_unconstrained -file timing.rpt
report_utilization -file util.rpt
report_utilization -hierarchical -hierarchical_depth 4 -file util_hier.rpt
report_high_fanout_nets -max_nets 30 -file hfn.rpt
report_design_analysis -timing -max_paths 20 -file da_timing.rpt
set f [open worst.tsv w]
puts $f "slack\\tsource\\tdestination\\tlevels\\tlogic_ns\\troute_ns\\tmax_fanout"
foreach p [get_timing_paths -setup -max_paths 20 -nworst 1 -unique_pins] {{
    set fo 0
    foreach n [get_nets -quiet -of_objects $p] {{
        set d [get_property FLAT_PIN_COUNT $n]
        if {{$d > $fo}} {{ set fo $d }}
    }}
    puts $f "[get_property SLACK $p]\\t[get_property STARTPOINT_PIN $p]\\t[get_property ENDPOINT_PIN $p]\\t[get_property LOGIC_LEVELS $p]\\t[get_property DATAPATH_LOGIC_DELAY $p]\\t[get_property DATAPATH_NET_DELAY $p]\\t[expr {{$fo - 1}}]"
}}
close $f
set g [open endpoints.txt w]
puts $g "failing_setup [llength [get_timing_paths -setup -max_paths 100000 -slack_lesser_than 0]]"
close $g
puts "CORE_IMPL_RUN_OK"
"""


def _vivado(tcl: Path, cwd: Path, log: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", f"source /tools/Xilinx/2025.1/Vivado/settings64.sh >/dev/null 2>&1; "
                       f"{VIVADO} -mode batch -source {tcl.name} -log {log} -nojournal"],
        cwd=cwd, capture_output=True, text=True)


def wrapper_sources(build: Path, top: str) -> tuple[list[Path], str]:
    """The extra sources for *top*'s implementation and the module to implement: for a kernel with
    hand-written RTL beside it, the wrapper (rendered from the module that built it, recorded in
    ``build/wrapper.json`` by :func:`write_wrapper`) and its leaves; else nothing and the kernel."""
    meta = build / "wrapper.json"
    if not meta.is_file():
        return [], top
    m = json.loads(meta.read_text(encoding="utf-8"))
    return [build / m["file"], *(Path(f) for f in m["leaves"])], m["module"]


def write_wrapper(build: Path, mod) -> None:
    """Render *mod*'s wrapper (``wrapper_gen``) beside the build, with the list of its leaves, for
    :func:`wrapper_sources`.  *mod* is the engine or the unit the build's csynth top was made from."""
    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.build.rtl_gen import resolve_rtl_module, rtl_source_paths
    from waveflow.build.wrapper_gen import render_wrapper, wrapper_spec

    width = int(getattr(mod, "word_bits", 64) or 64)
    spec = composite_top_spec(mod, width=width)
    ws = wrapper_spec(mod, spec)
    (build / f"{ws.name}.v").write_text(render_wrapper(ws), encoding="utf-8")
    leaves = sorted({str(p) for m in mod.rtl_mods.values()
                     for p in rtl_source_paths(resolve_rtl_module(m))})
    (build / "wrapper.json").write_text(json.dumps(
        {"module": ws.name, "file": f"{ws.name}.v", "kernel": spec.top_name, "leaves": leaves},
        indent=1) + "\n", encoding="utf-8")


def synth(build: Path, top: str, threads: int = 8) -> dict:
    build = Path(build)
    vdir = build / f"{top}_proj" / "solution1" / "syn" / "verilog"
    if not vdir.is_dir():
        raise FileNotFoundError(f"no csynth Verilog at {vdir}")
    extra, mod = wrapper_sources(build, top)
    out = build / "impl"
    out.mkdir(exist_ok=True)
    tcl = out / "synth.tcl"
    tcl.write_text(_SYNTH.format(threads=threads, vdir=vdir.as_posix(), part=PART, top=mod,
                                 extra="\n".join(f"read_verilog {p.as_posix()}" for p in extra)),
                   encoding="utf-8")
    t = time.perf_counter()
    r = _vivado(tcl, out, "synth.log")
    secs = round(time.perf_counter() - t, 1)
    ok = "CORE_IMPL_SYNTH_OK" in (r.stdout or "")
    (out / "synth.json").write_text(json.dumps({"top": mod, "ok": ok, "seconds": secs}) + "\n")
    return {"top": mod, "ok": ok, "seconds": secs}


def run(build: Path, name: str, threads: int = 8) -> dict:
    d = Path(build) / "impl" / name
    d.mkdir(parents=True, exist_ok=True)
    directive = RUNS[name]
    tcl = d / "run.tcl"
    tcl.write_text(_RUN.format(threads=threads, place=f"-directive {directive}" if directive else ""),
                   encoding="utf-8")
    t = time.perf_counter()
    r = _vivado(tcl, d, "run.log")
    secs = round(time.perf_counter() - t, 1)
    ok = "CORE_IMPL_RUN_OK" in (r.stdout or "")
    (d / "run.json").write_text(json.dumps({"run": name, "ok": ok, "seconds": secs}) + "\n")
    return {"run": name, "ok": ok, "seconds": secs}


def _num(pat: str, text: str, cast=float):
    m = re.search(pat, text, re.MULTILINE)
    return cast(m.group(1)) if m else None


def _util(path: Path) -> dict:
    u = path.read_text(errors="replace") if path.is_file() else ""
    return {"lut": _num(r"^\|\s*CLB LUTs\*?\s*\|\s*(\d+)", u, int),
            "ff": _num(r"^\|\s*CLB Registers\s*\|\s*(\d+)", u, int),
            "dsp": _num(r"^\|\s*DSPs\s*\|\s*(\d+)", u, int),
            "bram_tiles": _num(r"^\|\s*Block RAM Tile\s*\|\s*([\d.]+)", u),
            "uram": _num(r"^\|\s*URAM\s*\|\s*(\d+)", u, int)}


def hier(path: Path) -> dict:
    """``report_utilization -hierarchical``'s rows: ``{instance path: {"lut", "ff", "dsp", "bram_tiles"}}``,
    the path joined with ``/`` from the top's children (indentation is the depth)."""
    rows, stack = {}, []
    txt = Path(path).read_text(errors="replace") if Path(path).is_file() else ""
    head = None
    for ln in txt.splitlines():
        if not ln.startswith("|"):
            continue
        cells = [c for c in ln.split("|")[1:-1]]
        if head is None:
            if cells and cells[0].strip() == "Instance":
                head = [c.strip() for c in cells]
            continue
        name = cells[0]
        depth = (len(name) - len(name.lstrip(" "))) // 2
        inst = name.strip()
        stack = stack[:depth] + [inst]
        vals = dict(zip(head, (c.strip() for c in cells)))

        def num(k):
            try:
                return float(vals.get(k, "0") or 0)
            except ValueError:
                return 0.0
        rows["/".join(stack[1:]) or stack[0]] = {
            "lut": num("Total LUTs"), "ff": num("FFs"), "dsp": num("DSP Blocks"),
            "bram_tiles": num("RAMB36") + num("RAMB18") / 2.0}
    return rows


def _short(pin: str) -> str:
    return re.sub(r"_fu_\d+|_U\d+|_reg\[\d+\]|_reg", "", pin)


def report(build: Path) -> dict:
    build = Path(build)
    out = {"synth": _util(build / "impl" / "synth_util.rpt"), "runs": {}}
    sj = build / "impl" / "synth.json"
    if sj.is_file():
        out["synth"].update(json.loads(sj.read_text()))
    for name in RUNS:
        d = build / "impl" / name
        t = d / "timing.rpt"
        if not t.is_file():
            continue
        txt = t.read_text(errors="replace")
        m = re.search(r"WNS\(ns\)\s+TNS\(ns\)\s+TNS Failing Endpoints\s+TNS Total Endpoints\s+WHS\(ns\)\s+"
                      r"THS\(ns\)\s+THS Failing Endpoints.*?\n[-\s]+\n\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(\d+)\s+"
                      r"(\d+)\s+(-?[\d.]+)", txt, re.DOTALL)
        rec = {"wns_ns": float(m.group(1)), "tns_ns": float(m.group(2)), "failing": int(m.group(3)),
               "endpoints": int(m.group(4)), "whs_ns": float(m.group(5))} if m else {}
        rec.update(_util(d / "util.rpt"))
        w = d / "worst.tsv"
        if w.is_file():
            rows = [ln.split("\t") for ln in w.read_text().splitlines()[1:] if ln.strip()]
            rec["worst"] = [{"slack": float(r[0]), "source": _short(r[1]), "dest": _short(r[2]),
                             "levels": int(r[3]), "logic_ns": float(r[4]), "route_ns": float(r[5]),
                             "fanout": int(r[6])} for r in rows[:5]]
        rj = d / "run.json"
        if rj.is_file():
            rec["seconds"] = json.loads(rj.read_text())["seconds"]
        if (d / "util_hier.rpt").is_file():
            rec["hier"] = hier(d / "util_hier.rpt")
        out["runs"][name] = rec
    out["tool"] = "Vivado 2025.1, xczu48dr-ffvg1517-2-e, out of context, 4 ns"
    (build / "impl.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    from concurrent.futures import ThreadPoolExecutor

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("synth", "run", "report"))
    ap.add_argument("--dir", required=True)
    ap.add_argument("--top", default="systolic_engine")
    ap.add_argument("--runs", nargs="*", default=list(RUNS))
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--parallel", type=int, default=1)
    a = ap.parse_args(argv)
    build = Path(a.dir).resolve()
    if a.what == "synth":
        print(synth(build, a.top, a.threads), flush=True)
    elif a.what == "run":
        with ThreadPoolExecutor(max_workers=a.parallel) as ex:
            for r in ex.map(lambda n: run(build, n, a.threads), a.runs):
                print(r, flush=True)
    else:
        print(json.dumps(report(build), indent=1))


if __name__ == "__main__":     # pragma: no cover
    main()
