"""dut_timing.py -- timing closure of a design's whole DUT at 4 ns, out of context (Vivado 2025.1):
``plans/aoa_timing_closure.md``.

The same sources and synthesis as ``dut_impl.py`` (its ``prepare``), with the tool's settings exposed: the
synthesis options, each implementation command's options or directive, a post-route ``phys_opt_design``, TCL sourced
before ``opt_design`` or before ``place_design`` (a pblock, a net property, another clock period), and the checkpoint
after synthesis reused by later runs.  Each run writes its routed checkpoint and a diagnosis of its timing: the
summary, the 20 worst setup paths (logic levels, logic and route delay, fanout, the blocks crossed, the clock
regions), the failing endpoints grouped by the net into them, congestion, high-fanout nets, and each instance's
placement by clock region.

    python -m examples.aoa_detect.dut_timing run --which 0 --tag base                     # synthesize, implement
    python -m examples.aoa_detect.dut_timing run --which 0 --tag x --synth-from base \\
        --place "-directive Explore" --physopt "-directive AggressiveExplore" --post-route "-directive AggressiveExplore"
    python -m examples.aoa_detect.dut_timing report                                     # -> dut_timing.json

``--which`` indexes ``dut_impl.designs()``: 0 the paper's pool (R = 2, one search unit), 1 the paper's ring (R = 4),
2 the pool with two search units.  One run at a time: a whole-DUT implementation takes about 15 GB.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from examples.aoa_detect import dut_impl as DI

HERE = Path(__file__).resolve().parent
OUT = HERE / "dut_timing.json"
LOGS = HERE / "logs" / "dut_timing"
ROOT = Path("/tmp/claude-1000/wf/timing")
TIMEOUT_S = 8 * 3600

#: TCL run after routing: the reports the diagnosis reads (files in the run's directory) and its markers.
_DIAG = r"""
proc wf_t {tag t} { puts "WF_T_$tag [expr {([clock milliseconds] - $t) / 1000.0}]" }
proc wf_diag {insts} {
  report_timing_summary -max_paths 20 -file timing_impl.rpt
  report_timing -setup -max_paths 20 -nworst 1 -file worst20.rpt
  report_design_analysis -timing -setup -max_paths 20 -extend -file da_timing.rpt
  report_design_analysis -congestion -file da_congestion.rpt
  report_high_fanout_nets -timing -load_types -max_nets 30 -file hfn.rpt
  report_clock_utilization -file clock_util.rpt
  # the 20 worst setup paths, one line each
  set f [open worst20.tsv w]
  puts $f "slack\tlevels\tdelay\tlogic\troute\tmax_fanout\tbufg\tdsp\tbram\tstart_cr\tend_cr\tstart\tend\tcells"
  foreach p [get_timing_paths -setup -max_paths 20 -nworst 1] {
    set cells [get_cells -quiet -of_objects $p]
    set refs [get_property REF_NAME $cells]
    set fo 0
    foreach n [get_nets -quiet -of_objects $p] {
      set c [get_property FLAT_PIN_COUNT $n]
      if {$c - 1 > $fo} { set fo [expr {$c - 1}] }
    }
    set nb 0; set nd 0; set nr 0
    foreach r $refs {
      if {[string match BUFG* $r]} { incr nb }
      if {[string match DSP* $r]} { incr nd }
      if {[string match RAMB* $r]} { incr nr }
    }
    set sc [get_cells -quiet -of_objects [get_property STARTPOINT_PIN $p]]
    set ec [get_cells -quiet -of_objects [get_property ENDPOINT_PIN $p]]
    set scr [get_property CLOCK_REGION [get_sites -quiet -of_objects $sc]]
    set ecr [get_property CLOCK_REGION [get_sites -quiet -of_objects $ec]]
    puts $f "[get_property SLACK $p]\t[get_property LOGIC_LEVELS $p]\t[get_property DATAPATH_DELAY $p]\t[get_property DATAPATH_LOGIC_DELAY $p]\t[get_property DATAPATH_NET_DELAY $p]\t$fo\t$nb\t$nd\t$nr\t$scr\t$ecr\t[get_property STARTPOINT_PIN $p]\t[get_property ENDPOINT_PIN $p]\t[join $refs ,]"
  }
  close $f
  # the failing endpoints grouped by the net into them
  set f [open failnets.tsv w]
  set cnt [dict create]; set worst [dict create]
  foreach p [get_timing_paths -setup -max_paths 100000 -nworst 1 -slack_lesser_than 0] {
    set n [get_nets -quiet -of_objects [get_pins -quiet [get_property ENDPOINT_PIN $p]]]
    set s [get_property SLACK $p]
    dict incr cnt $n
    if {![dict exists $worst $n] || $s < [dict get $worst $n]} { dict set worst $n $s }
  }
  dict for {n c} $cnt { puts $f "$c\t[dict get $worst $n]\t$n" }
  close $f
  # each instance's placement: its sites by clock region
  set f [open regions.tsv w]
  foreach inst $insts {
    set cells [get_cells -quiet -hierarchical -filter "IS_PRIMITIVE && NAME =~ $inst/*"]
    if {![llength $cells]} { continue }
    set reg [dict create]
    foreach r [get_property CLOCK_REGION [get_sites -quiet -of_objects $cells]] { dict incr reg $r }
    dict for {r c} $reg { puts $f "$inst\t$r\t$c" }
  }
  close $f
  set s [get_timing_paths -quiet -max_paths 1 -nworst 1 -setup]
  if {[llength $s]} {
    puts "WF_WNS_impl [get_property SLACK $s]"
    puts "WF_LEVELS_impl [get_property LOGIC_LEVELS $s]"
    puts "WF_PATH_impl [get_property STARTPOINT_PIN $s] -> [get_property ENDPOINT_PIN $s]"
  }
  set h [get_timing_paths -quiet -max_paths 1 -nworst 1 -hold]
  if {[llength $h]} { puts "WF_WHS_impl [get_property SLACK $h]" }
}
"""


def _rss_tree(root_pid: int) -> int:
    """The resident memory (bytes) of *root_pid* and every process under it."""
    kids: dict[int, list[int]] = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as fh:
                ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        kids.setdefault(ppid, []).append(int(d))
    total, todo = 0, [root_pid]
    while todo:
        pid = todo.pop()
        todo += kids.get(pid, [])
        try:
            with open(f"/proc/{pid}/status") as fh:
                m = re.search(r"^VmRSS:\s+(\d+) kB", fh.read(), re.MULTILINE)
            total += int(m.group(1)) * 1024 if m else 0
        except OSError:
            pass
    return total


def _vivado(work: Path, script: str) -> tuple[str, float, float]:
    """Run Vivado on *script* in *work*: (its output, wall seconds, peak resident GB of its process tree)."""
    from waveflow.toolchain.toolchain import _tool_env, find_vivado_path

    (work / "run.tcl").write_text(script, encoding="utf-8")
    peak, done = [0], threading.Event()
    t0 = time.perf_counter()
    with open(work / "vivado_stdout.txt", "w", encoding="utf-8") as so:
        proc = subprocess.Popen([find_vivado_path(), "-mode", "batch", "-nojournal", "-log", "vivado.log",
                                 "-source", "run.tcl"], cwd=str(work), stdout=so, stderr=subprocess.STDOUT,
                                env=_tool_env(None))

        def sample():
            while not done.wait(5.0):
                peak[0] = max(peak[0], _rss_tree(proc.pid))

        th = threading.Thread(target=sample, daemon=True)
        th.start()
        try:
            proc.wait(timeout=TIMEOUT_S)
        finally:
            done.set()
            th.join()
    wall = time.perf_counter() - t0
    return (work / "vivado_stdout.txt").read_text(encoding="utf-8"), round(wall, 1), round(peak[0] / 2**30, 2)


def _summary(rpt: str) -> dict:
    """WNS, TNS, failing and total endpoints, WHS, THS from a ``report_timing_summary``'s design table."""
    m = re.search(r"WNS\(ns\)\s+TNS\(ns\).*?\n\s*-+.*?\n\s*(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)",
                  rpt)
    if not m:
        return {}
    g = m.groups()
    return {"wns_ns": float(g[0]), "tns_ns": float(g[1]), "failing_endpoints": int(g[2]),
            "endpoints": int(g[3]), "whs_ns": float(g[4]), "ths_ns": float(g[5])}


def script(*, insts, synth_from: Path | None, prep: dict | None, synth_args: str, synth_xdc: str | None,
           opt: str, place: str, physopt: str | None, route: str, post_route: str | None,
           pre_opt: str | None, pre_place: str | None, synth_only: bool, routed_from: Path | None = None,
           pre_route: str | None = None) -> str:
    """The run's TCL: synthesize (writing ``post_synth.dcp``) or open a run's, then implement and diagnose.  With
    *routed_from*, a run's ``routed.dcp`` is opened instead and only the post-route optimization (if any) runs."""
    lines = [_DIAG]
    tail = ["set t1 [clock milliseconds]",
            "write_checkpoint -force routed.dcp",
            "report_utilization -file util_impl.rpt",
            "report_utilization -hierarchical -hierarchical_depth 3 -file util_hier_impl.rpt",
            "set t [clock milliseconds]", "wf_diag {" + " ".join(insts) + "}", "wf_t diag $t",
            'puts "WF_SECONDS [expr {($t1 - $t0) / 1000.0}]"']
    if routed_from is not None:
        lines += [f"open_checkpoint {{{routed_from / 'routed.dcp'}}}", "set t0 [clock milliseconds]"]
        if post_route is not None:
            lines += ["set t [clock milliseconds]", f"phys_opt_design {post_route}".rstrip(), "wf_t post_route $t"]
        lines += tail
    elif synth_from is None:
        head = prep["tcl"].split("\nopt_design\n", 1)[0]      # the procs, the reads, synthesis and its reports
        if synth_xdc:
            head = head.replace("read_xdc clocks.xdc", f"read_xdc clocks.xdc\nread_xdc {{{synth_xdc}}}", 1)
        head = head.replace("-mode out_of_context", f"-mode out_of_context {synth_args}".rstrip(), 1)
        lines += [head, "write_checkpoint -force post_synth.dcp"]
    else:
        lines += [f"open_checkpoint {{{synth_from / 'post_synth.dcp'}}}"]
    if routed_from is None:
        lines += ["set t0 [clock milliseconds]"]
    if not synth_only and routed_from is None:
        if pre_opt:
            lines += [f"source {{{pre_opt}}}"]
        lines += ["set t [clock milliseconds]", f"opt_design {opt}".rstrip(), "wf_t opt $t"]
        if pre_place:
            lines += [f"source {{{pre_place}}}"]
        lines += ["set t [clock milliseconds]", f"place_design {place}".rstrip(), "wf_t place $t",
                  "report_design_analysis -congestion -file da_congestion_placed.rpt"]
        if physopt is not None:
            lines += ["set t [clock milliseconds]", f"phys_opt_design {physopt}".rstrip(), "wf_t physopt $t"]
        if pre_route:
            lines += [f"source {{{pre_route}}}"]
        lines += ["set t [clock milliseconds]", f"route_design {route}".rstrip(), "wf_t route $t"]
        if post_route is not None:
            lines += ["set t [clock milliseconds]", f"phys_opt_design {post_route}".rstrip(), "wf_t post_route $t"]
        lines += tail
    lines += ['puts "WF_CLOCK [get_property PERIOD [get_clocks ap_clk]]"', 'puts "WF_VERSION [version -short]"',
              'puts "WF_DONE 1"']
    return "\n".join(lines) + "\n"


def run(a) -> dict:
    from examples.aoa_detect import dut_rtl as D
    from waveflow.utils.vivado_report import parse_markers, parse_utilization

    design = DI.designs()[a.which]
    root = Path(a.root)
    routed = root / a.routed_from / design.name if a.routed_from else None
    if a.synth_from or routed:
        dag, p = D.build_dag(design)
        spec = dag._step_by_name[f"{p}system_synth"].rtl.spec
        work = root / a.tag / design.name
        work.mkdir(parents=True, exist_ok=False)
        prep, src = None, (root / a.synth_from / design.name) if a.synth_from else None
        need = (routed / "routed.dcp") if routed else (src / "post_synth.dcp")
        if not need.is_file():
            raise FileNotFoundError(need)
    else:
        prep = DI.prepare(design, root / a.tag)
        spec, work, src = prep["spec"], prep["dir"], None
    insts = [i.path for i in spec.instances()]
    opts = {"synth_from": a.synth_from, "routed_from": a.routed_from, "synth_args": a.synth_args, "synth_xdc": a.synth_xdc, "opt": a.opt,
            "place": a.place, "physopt": a.physopt, "route": a.route, "post_route": a.post_route,
            "pre_opt": a.pre_opt, "pre_place": a.pre_place, "pre_route": a.pre_route}
    tcl = script(insts=insts, synth_from=src, prep=prep, synth_args=a.synth_args,
                 synth_xdc=str(Path(a.synth_xdc).resolve()) if a.synth_xdc else None,
                 opt=a.opt, place=a.place, physopt=None if a.physopt == "none" else a.physopt, route=a.route,
                 post_route=a.post_route, pre_opt=str(Path(a.pre_opt).resolve()) if a.pre_opt else None,
                 pre_place=str(Path(a.pre_place).resolve()) if a.pre_place else None, synth_only=a.synth_only,
                 routed_from=routed, pre_route=str(Path(a.pre_route).resolve()) if a.pre_route else None)
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    others = subprocess.run(["pgrep", "-af", "vivado|vitis_hls|xsim|xelab"], capture_output=True,
                            text=True, check=False).stdout.strip().splitlines()
    out, wall, peak = _vivado(work, tcl)
    mk = parse_markers(out)
    log = (work / "vivado.log").read_text(encoding="utf-8", errors="replace")
    vpeak = max((float(x) for x in re.findall(r"Memory \(MB\): peak = ([\d.]+)", log)), default=None)
    res = {"design": design.name, "which": a.which, "tag": a.tag, "settings": opts,
           "pre_opt_tcl": Path(a.pre_opt).read_text() if a.pre_opt else None,
           "pre_place_tcl": Path(a.pre_place).read_text() if a.pre_place else None,
           "pre_route_tcl": Path(a.pre_route).read_text() if a.pre_route else None,
           "synth_xdc_text": Path(a.synth_xdc).read_text() if a.synth_xdc else None,
           "period_ns": float(mk["CLOCK"]) if mk.get("CLOCK") else None, "part": DI.PART,
           "tool": f"vivado {mk.get('VERSION', '')}".strip(), "ok": "DONE" in mk, "started": started,
           "other_tool_processes_at_start": others, "wall_seconds": wall, "peak_rss_gb_tree": peak,
           "vivado_peak_mb": vpeak, "dir": str(work),
           "stage_seconds": {k[2:]: float(v) for k, v in mk.items() if k.startswith("T_")},
           "impl_seconds": float(mk["SECONDS"]) if mk.get("SECONDS") else None}
    if "DONE" in mk and not a.synth_only:
        res.update(_summary((work / "timing_impl.rpt").read_text(encoding="utf-8")))
        util = (work / "util_impl.rpt").read_text(encoding="utf-8")
        flat = parse_utilization(util)

        def first(pat, cast=int):
            m = re.search(pat, util, re.MULTILINE)
            return cast(m.group(1)) if m else None

        res.update({"lut": flat.get("lut"), "ff": flat.get("ff"), "dsp": flat.get("dsp"),
                    "ramb36": first(r"^\|\s*RAMB36/FIFO\*?\s*\|\s*(\d+)"),
                    "ramb18": first(r"^\|\s*RAMB18\s*\|\s*(\d+)"),
                    "logic_levels": int(mk["LEVELS_impl"]) if mk.get("LEVELS_impl") else None,
                    "critical_path": mk.get("PATH_impl", "")})
        res["worst20"] = _tsv(work / "worst20.tsv")
        fn = [r.split("\t") for r in (work / "failnets.tsv").read_text().splitlines() if r.strip()]
        res["failing_nets"] = sorted(({"endpoints": int(c), "worst_ns": float(s), "net": n} for c, s, n in fn),
                                     key=lambda d: d["worst_ns"])[:40]
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / f"{design.name}__{a.tag}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    return res


def _tsv(path: Path) -> list[dict]:
    rows = path.read_text(encoding="utf-8").splitlines()
    head = rows[0].split("\t")
    return [dict(zip(head, r.split("\t"))) for r in rows[1:] if r.strip()]


def report() -> None:
    """Every run's record (``logs/dut_timing/*.json``) into ``dut_timing.json``, without the bulky lists."""
    data = {}
    for f in sorted(LOGS.glob("*.json")):
        r = json.loads(f.read_text())
        r["worst20"] = r.get("worst20", [])[:3]
        r["failing_nets"] = r.get("failing_nets", [])[:10]
        if r.get("lut"):     # the implemented counters against dse.space.resources, as dut_impl's report
            r["against_model"] = DI.compare(r, DI.designs()[r["which"]])
        data[f.stem] = r
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    for k, r in data.items():
        print(f"{k:60s} WNS {r.get('wns_ns')} TNS {r.get('tns_ns')} WHS {r.get('whs_ns')} "
              f"wall {r.get('wall_seconds')} s peak {r.get('peak_rss_gb_tree')} GB")


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--which", type=int, default=0)
    ap.add_argument("--tag", default="base")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--synth-from", default=None, help="a run tag whose post_synth.dcp to implement")
    ap.add_argument("--routed-from", default=None,
                    help="a run tag whose routed.dcp to open: only --post-route runs, then the diagnosis")
    ap.add_argument("--synth-args", default="", help="appended to synth_design")
    ap.add_argument("--synth-xdc", default=None, help="an XDC read before synthesis (e.g. KEEP_HIERARCHY)")
    ap.add_argument("--synth-only", action="store_true")
    ap.add_argument("--opt", default="")
    ap.add_argument("--place", default="")
    ap.add_argument("--physopt", default="", help='"none" skips the post-place phys_opt_design')
    ap.add_argument("--route", default="")
    ap.add_argument("--post-route", default=None, help="a phys_opt_design after routing, with these options")
    ap.add_argument("--pre-opt", default=None, help="TCL sourced before opt_design")
    ap.add_argument("--pre-place", default=None, help="TCL sourced before place_design")
    ap.add_argument("--pre-route", default=None, help="TCL sourced before route_design")
    a = ap.parse_args(argv)
    if a.what == "report":
        report()
        return
    t = time.time()
    r = run(a)
    print(r["design"], a.tag, "ok" if r["ok"] else "FAILED", round(time.time() - t), "s", "WNS", r.get("wns_ns"),
          "TNS", r.get("tns_ns"), "WHS", r.get("whs_ns"), "peak", r["peak_rss_gb_tree"], "GB", flush=True)


if __name__ == "__main__":     # pragma: no cover
    main()
