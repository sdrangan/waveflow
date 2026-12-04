"""dut_impl.py -- the whole DUT of a design implemented out of context at 4 ns (Vivado 2025.1), against the study's
resource model (``dse.space.resources``): ``plans/aoa_buffer_pool.md``, *Model v8 at RTL, the C = 12 costs and the
resource model*, step 5.

The system top ``dut_rtl``'s flow renders (its ``system_rtl``: every device's sub-top, the crossbar, the glue) with
every kernel's csynth Verilog and the crossbar IP, synthesized, placed and routed in one out-of-context run -- the
framework's own script (``waveflow.build.system_synth.synth_tcl``, *impl*), with the setup and hold slack and a timing
summary added at the end and a limit of 6 hours (``synth_system`` stops at 2, and a 16 x 16 search unit alone took
2.1 hours to implement at C = 8).  The design's ``dut_rtl`` run must have built through ``system_rtl``.

    python -m examples.aoa_detect.dut_impl run    --which 0 1 2 [--root DIR]   # -> logs/dut_impl_<name>.json
    python -m examples.aoa_detect.dut_impl report --which 0 1 2                # -> dut_impl.json
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "dut_impl.json"
LOGS = HERE / "logs"
TIMEOUT_S = 6 * 3600
#: The part and clock every kernel of the DUT was csynth'd for (the builders' ``PART`` / ``PERIOD_NS``).  Given
#: explicitly: with no platform selected ``tcl_target`` falls back to the toolchain's default (a Zynq-7020 at
#: 10 ns), another part altogether -- as ``capture_impl.py`` notes.
PART, PERIOD_NS = "xczu48dr-ffvg1517-2-e", 4.0
_EXTRA = ("set h [get_timing_paths -quiet -max_paths 1 -nworst 1 -hold]\n"
          "if {[llength $h]} { puts \"WF_WHS_impl [get_property SLACK $h]\" }\n"
          "set s [get_timing_paths -quiet -max_paths 1 -nworst 1 -setup]\n"
          "if {[llength $s]} { puts \"WF_LEVELS_impl [get_property LOGIC_LEVELS $s]\" }\n"
          "report_timing_summary -max_paths 10 -file timing_impl.rpt\n")


def designs():
    """The paper's two (pool R = 2, ring R = 4; catch-up, 2 banks, 16 x 16, one search and one check unit) and the
    pool with two search units."""
    from examples.aoa_detect import dut_rtl as D

    return [D.SIX_RUNS[0], D.SIX_RUNS[2], D.SEVEN_RUNS[0]]


def prepare(run, out_dir: Path) -> dict:
    """*run*'s Vivado directory made afresh under *out_dir* (the crossbar IP, the kernels' data files, the system
    top, the clock) and its whole-DUT script: ``{"dir", "tcl", "spec", "sources", "xci", "ip_s"}``.  Also used by
    ``dut_timing.py``, which runs the same sources with other settings."""
    from examples.aoa_detect import dut_rtl as D
    from waveflow.build.axi_xbar import generate_axi_xbar
    from waveflow.build.build import BuildConfig
    from waveflow.build.system_synth import kernel_files, synth_tcl

    dag, p = D.build_dag(run)
    step = dag._step_by_name[f"{p}system_synth"]
    config = BuildConfig(root_dir=run.root, params={})
    spec, work = step.rtl.spec, step.work_dir(config)
    top_v = work / f"{spec.top}.v"
    if not top_v.is_file():
        raise FileNotFoundError(f"{top_v}: run dut_rtl through system_rtl first")
    part, period = PART, PERIOD_NS
    kdirs = step.kernel_dirs(config)
    t_ip = time.perf_counter()
    ip = generate_axi_xbar(dataclasses.replace(spec.xbar, part=part), step.rtl.ip_dir(config))
    ip_s = round(time.perf_counter() - t_ip, 1)
    w = Path(out_dir) / run.name
    if w.exists():
        shutil.rmtree(w)
    w.mkdir(parents=True)
    ip_copy = w / "ip" / ip.module
    shutil.copytree(ip.root, ip_copy)
    sources = [Path(s).resolve().as_posix() for s in spec.leaf_sources()]
    for d in kdirs.values():
        for f in kernel_files(Path(d)):
            if f.suffix == ".v":
                sources.append(f.resolve().as_posix())
            else:
                shutil.copy2(f, w / f.name)
    (w / top_v.name).write_text(top_v.read_text(encoding="utf-8"), encoding="utf-8")
    sources.append(top_v.name)
    (w / "clocks.xdc").write_text(f"create_clock -period {period:g} -name ap_clk [get_ports ap_clk]\n",
                                  encoding="utf-8")
    tcl = synth_tcl(spec.top, part=part, period_ns=period, xci=(ip_copy / f"{ip.module}.xci").as_posix(),
                    sources=sources, impl=True, insts=[i.path for i in spec.instances()])
    tcl = tcl.replace('puts "WF_SECONDS', _EXTRA + 'puts "WF_SECONDS', 1)
    return {"dir": w, "tcl": tcl, "spec": spec, "sources": sources,
            "xci": (ip_copy / f"{ip.module}.xci").as_posix(), "ip_s": ip_s}


def run(run, out_dir: Path) -> dict:
    """Synthesize, place and route *run*'s whole DUT; its counters, slack and seconds."""
    from waveflow.build.system_synth import attribute, parse_prims
    from waveflow.toolchain.toolchain import _tool_env, find_vivado_path
    from waveflow.utils.vivado_report import (
        parse_markers,
        parse_utilization,
        parse_utilization_hierarchical,
    )

    pr = prepare(run, out_dir)
    w, tcl, spec, ip_s = pr["dir"], pr["tcl"], pr["spec"], pr["ip_s"]
    (w / "dut_impl.tcl").write_text(tcl, encoding="utf-8")
    t0 = time.perf_counter()
    r = subprocess.run([find_vivado_path(), "-mode", "batch", "-nojournal", "-log", "vivado.log", "-source",
                        "dut_impl.tcl"], cwd=str(w), capture_output=True, text=True, timeout=TIMEOUT_S,
                       env=_tool_env(None), check=False)
    wall = round(time.perf_counter() - t0, 1)
    out = (r.stdout or "") + (r.stderr or "")
    (w / "vivado_stdout.txt").write_text(out, encoding="utf-8")
    mk = parse_markers(out)
    if r.returncode != 0 or "DONE" not in mk:
        raise RuntimeError(f"{spec.top}: the implementation failed (see {w / 'vivado.log'})")
    rows = parse_utilization_hierarchical((w / "util_hier_impl.rpt").read_text(encoding="utf-8"))
    total, inst, _unclaimed, _rec = attribute(spec, rows, parse_prims(out, "impl"))
    util = (w / "util_impl.rpt").read_text(encoding="utf-8")
    flat = parse_utilization(util)

    def first(pat, cast=int):
        m = re.search(pat, util, re.MULTILINE)
        return cast(m.group(1)) if m else None

    num = lambda k: float(mk[k]) if mk.get(k) not in (None, "") else None
    res = {"design": run.name, "top": spec.top, "part": PART, "period_ns": PERIOD_NS,
           "lut": flat.get("lut"), "ff": flat.get("ff"), "dsp": flat.get("dsp"), "uram": flat.get("uram"),
           "ramb36": first(r"^\|\s*RAMB36/FIFO\*?\s*\|\s*(\d+)"), "ramb18": first(r"^\|\s*RAMB18\s*\|\s*(\d+)"),
           "bram_tiles": first(r"^\|\s*Block RAM Tile\s*\|\s*([\d.]+)", float),
           "wns_ns": num("WNS_impl"), "whs_ns": num("WHS_impl"), "logic_levels": num("LEVELS_impl"),
           "critical_path": mk.get("PATH_impl", ""), "tool": f"vivado {mk.get('VERSION', '')}".strip(),
           "vivado_seconds": num("SECONDS"), "wall_seconds": wall, "xbar_ip_seconds": ip_s,
           "attributed_total": total, "instances": inst, "dir": str(w)}
    LOGS.mkdir(exist_ok=True)
    (LOGS / f"dut_impl_{run.name}.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    return res


def compare(res: dict, run) -> dict:
    """The implemented counters beside ``dse.space.resources`` (block RAM in RAMB36 units: a RAMB18 a half)."""
    from examples.aoa_detect.dse.space import resources

    m = resources(run.design)
    bram = (res["ramb36"] or 0) + 0.5 * (res["ramb18"] or 0)
    got = {"lut": res["lut"], "ff": res["ff"], "dsp": res["dsp"], "bram": bram}
    return {"model": {k: m[k] for k in ("lut", "ff", "dsp", "bram")}, "model_util": m["util"], "vivado": got,
            "vivado_over_model": {k: round(got[k] / m[k], 3) if m[k] else None for k in got}}


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--which", nargs="*", type=int, default=[0, 1, 2])
    ap.add_argument("--root", default=str(HERE / "impl_dut"), help="where the Vivado runs go")
    ap.add_argument("--keep-before", default=None, metavar="KEY",
                    help="report: keep each replaced entry's values under KEY in its new entry (e.g. before_core_v2)")
    a = ap.parse_args(argv)
    runs = [designs()[i] for i in a.which]
    if a.what == "run":
        for r in runs:
            t = time.time()
            try:
                res = run(r, Path(a.root))
                print(r.name, "ok", round(time.time() - t), "s", res["lut"], res["dsp"], res["wns_ns"], res["whs_ns"],
                      flush=True)
            except Exception as e:  # noqa: BLE001 -- report and go on
                print(r.name, "FAILED", f"{type(e).__name__}: {e}"[-1500:], flush=True)
        return
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    for r in runs:
        f = LOGS / f"dut_impl_{r.name}.json"
        if not f.is_file():
            print(r.name, "no result")
            continue
        res = json.loads(f.read_text())
        prev = data.get(r.name)
        data[r.name] = {k: v for k, v in res.items() if k not in ("instances", "attributed_total", "dir")}
        data[r.name]["instances"] = res["instances"]
        hier = Path(res["dir"]) / "util_hier_impl.rpt"
        if hier.is_file():                  # each block as Vivado counts it: the report's rows below the top
            from waveflow.utils.vivado_report import parse_utilization_hierarchical
            rows = parse_utilization_hierarchical(hier.read_text(encoding="utf-8"))
            data[r.name]["blocks"] = {x["instance"]: x["counters"] for x in rows if x["depth"] == 1}
        data[r.name]["against_model"] = compare(res, r)
        if a.keep_before and prev:          # an entry that holds KEY already carries it forward (a re-run keeps the first)
            data[r.name][a.keep_before] = prev.get(a.keep_before) or {
                k: v for k, v in prev.items() if k not in (a.keep_before, "instances")}
        print(r.name, json.dumps(data[r.name]["against_model"]), flush=True)
    OUT.write_text(json.dumps(data, indent=1, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
