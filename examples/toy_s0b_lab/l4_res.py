"""l4_res.py -- S0b L4: resources per option, out of context at the ``xczu48dr`` (``plans/
toy_shared_memory.md``).  Vivado 2025.1, 250 MHz (4 ns).

* ``rf``  -- the sample buffer (``RfSampBufRx``: the HLS kernel and its ``bram_t2p``) at depths 256
  to 8192 words: generated and csynth'd per depth, then the system flow's ``system_synth`` (the
  wrapper through Vivado, every instance attributed from ``report_utilization -hierarchical``);
* ``xbar`` -- the AMD ``axi_crossbar`` at 2 x 1, 2 x 2 and 3 x 1, 64 and 128 bits, SAMD and SASD
  (``synth_axi_xbar``: synthesis, place and route; ``examples/xbar_profile``'s records were taken at
  the stand-in ``xczu7ev``);
* ``mc``  -- ``MemRStream`` / ``MemWStream`` at the burst lengths of L3: ``mem_copy`` (the two plus
  its sequencer) from L3's csynth roots, synthesized out of context with a hierarchical report, so
  the reader's and the writer's tasks are separate rows.

The memory's block RAM comes from a formula (``dse_cg`` decision 2): not synthesized here.

    python -m examples.toy_s0b_lab.l4_res xbar      # one stream
    python -m examples.toy_s0b_lab.l4_res rf mc     # another
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from examples.toy_s0b_lab.common import (
    BUILD,
    PART,
    Results,
    check_disk,
    load_snapshot,
    make_logger,
)

L4B = BUILD / "l4"
PERIOD = 4.0
DEPTHS = (256, 512, 1024, 2048, 4096, 8192)
SHAPES = ("2x1", "2x2", "3x1")
WIDTHS = (64, 128)
MODES = ("SAMD", "SASD")
BURSTS = (4, 8, 16, 32)


def logger(stream: str):
    return make_logger(f"l4_{stream}")


# -------------------------------------------------------------------------------------------------
# the crossbar
# -------------------------------------------------------------------------------------------------
def cmd_xbar() -> None:
    from examples.xbar_profile.xbar_profile import xbar_config
    from waveflow.build.axi_xbar import generate_axi_xbar, synth_axi_xbar

    log = logger("xbar")
    res = Results("L4")
    for shape in SHAPES:
        for dw in WIDTHS:
            for mode in MODES:
                key = f"xbar/{shape}/{mode}/d{dw}"
                if res.has(key):
                    continue
                if not check_disk(log):
                    return
                cfg = xbar_config(shape, mode, dw, part=PART)
                load = load_snapshot()
                t0 = time.perf_counter()
                ip = generate_axi_xbar(cfg, BUILD / "ip")
                t_ip = time.perf_counter() - t0
                s = synth_axi_xbar(cfg, ip, L4B / "xbar", PERIOD, impl=True)
                res.put(key, {"part": "xbar", "shape": shape, "mode": mode, "dw": dw, "name": cfg.name,
                              "synth": s.synth, "impl": s.impl, "wns_ns": s.wns_ns, "met": s.met,
                              "wns_synth_ns": s.wns_synth_ns, "tool": s.tool,
                              "ip_gen_s": round(t_ip, 1), "synth_s": s.synth_seconds,
                              "impl_s": s.impl_seconds, "wall_s": round(time.perf_counter() - t0, 1),
                              "load": load, "load_after": load_snapshot()})
                log(f"{key}: synth {s.synth} impl {s.impl} WNS {s.wns_ns} ({s.synth_seconds:.0f}+"
                    f"{s.impl_seconds:.0f} s)")
                # The run's checkpoints and IP copy once recorded; the reports and result.json stay.
                for d in (L4B / "xbar").glob(f"{cfg.name}_*/synth_*"):
                    shutil.rmtree(d / "ip", ignore_errors=True)
                    for f in d.glob("*.dcp"):
                        f.unlink()


# -------------------------------------------------------------------------------------------------
# the sample buffer at each depth
# -------------------------------------------------------------------------------------------------
def rf_root(depth: int) -> Path:
    return L4B / f"rf_d{depth}"


def generate_rf(depth: int) -> Path:
    """``rf_samp_buf_rx_build.generate_dut`` at *depth*: the include headers, the top and its TCL
    (the RFSoC 4x2 part at 4 ns) in :func:`rf_root`."""
    from examples.rf_samp_buf_rx.rf_samp_buf_rx import (
        HORIZON_MARGIN,
        SCHEMA_CLASSES,
        WORD_BW,
        RfSampBufRx,
    )
    from examples.rf_samp_buf_rx.rf_samp_buf_rx_build import INCLUDE_DIR, TOP
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.composite_gen import (
        GEN_DIR,
        RFSOC4X2_PART,
        RFSOC4X2_PERIOD_NS,
        composite_top_spec,
        render_tcl,
        render_top,
    )
    from waveflow.build.elaborate import elaborate
    from waveflow.build.streamutils import MemMgrStep, RfSampBufStep, StreamUtilsStep
    from waveflow.hw.dataschema import DataSchemaStep

    out = rf_root(depth)
    out.mkdir(parents=True, exist_ok=True)
    elab = {"bitwidth": WORD_BW, "samp_per_word": 1, "depth": int(depth), "horizon_margin": HORIZON_MARGIN}
    inner = BuildDag()
    inner.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    inner.add(MemMgrStep(output_dir=INCLUDE_DIR))
    inner.add(RfSampBufStep(output_dir=INCLUDE_DIR))
    for cls in SCHEMA_CLASSES:
        inner.add(DataSchemaStep(cls, word_bw_supported=[WORD_BW], include_dir=INCLUDE_DIR))
    r = inner.run(BuildConfig(root_dir=out, params={}), force=True)
    bad = [n for n, x in r.items() if not x.success]
    if bad:
        raise RuntimeError(f"gen-include failed: {bad}")
    gen = out / GEN_DIR
    gen.mkdir(parents=True, exist_ok=True)
    comp = elaborate(RfSampBufRx, dict(elab), name=TOP)
    spec = composite_top_spec(comp, width=WORD_BW)
    (gen / f"{spec.top_name}.cpp").write_text(render_top(spec), encoding="utf-8")
    (out / f"{spec.top_name}.tcl").write_text(render_tcl(spec.top_name, part=RFSOC4X2_PART,
                                                         period_ns=RFSOC4X2_PERIOD_NS), encoding="utf-8")
    return out


def rf_system(depth: int):
    from examples.rf_samp_buf_rx.rf_samp_buf_rx import RfSampBufRxSystem, RfSampBufRxTB
    from waveflow.simulation.simulation import Simulation

    @dataclass
    class RfDepthSystem(RfSampBufRxSystem):
        depth: int = 1024

        def graph(self) -> RfSampBufRxTB:
            return RfSampBufRxTB(name="xsi_tb", sim=Simulation(), n_cycles=int(self.n_cycles),
                                 depth=int(self.depth))

    return RfDepthSystem(depth=int(depth))


def flow_rtl(sysm, root: Path, work_dir: Path, top: str, tcls: dict) -> dict:
    """The system flow through ``system_rtl`` (csynth first if stale); the events' tool seconds."""
    from waveflow import events
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.system_dag import add_system_steps

    dag = BuildDag()
    xsi = add_system_steps(dag, sysm, work_dir=work_dir, top=top, tcls=tcls)
    t0 = time.perf_counter()
    with events.collect() as evs:
        r = dag.run(BuildConfig(root_dir=root, params={"synth": "build"}), through="system_rtl")
    bad = {n: x.message for n, x in r.items() if not x.success}
    if bad:
        raise RuntimeError(f"system_rtl failed: {bad}")
    tools: dict = {}
    for e in evs:
        if e.get("kind") == "tool":
            tools[e["name"]] = round(tools.get(e["name"], 0) + float(e.get("elapsed") or 0), 2)
    return {"tool_s": tools, "wall_s": round(time.perf_counter() - t0, 1), "work": str(xsi.work)}


def cmd_rf() -> None:
    """Per depth: codegen, csynth and ``system_rtl`` through the system flow, then the system top
    out of context with a hierarchical report.  Not ``system_synth``: its step generates a crossbar
    IP unconditionally (``dataclasses.replace(spec.xbar, ...)`` on ``None`` -- this system has no
    crossbar), and ``synth_system`` needs one; NOTE.md says so.  The system top is the wrapper (the
    kernel and its ``bram_t2p``) inside the cut's sub-top, with nothing else."""
    log = logger("rf")
    res = Results("L4")
    for d in DEPTHS:
        key = f"rf/d{d}"
        if res.has(key):
            continue
        if not check_disk(log):
            return
        load = load_snapshot()
        t0 = time.perf_counter()
        root = generate_rf(d)
        fl = flow_rtl(rf_system(d), root, L4B / "w", "rf_top", {"rf_samp_buf_rx": Path("rf_samp_buf_rx.tcl")})
        work = Path(fl["work"])
        m = json.loads((work / "rtl.json").read_text())
        files = [Path(f) if Path(f).is_absolute() else work / f for f in m["rtl_files"]]
        o = ooc_synth(m["top"], files, L4B / "rf_ooc" / f"d{d}", depth=4)
        inst = {h["instance"]: h["counters"] for h in o["hier"]
                if h["module"].startswith("bram_t2p") or h["module"] == "rf_samp_buf_rx"}
        res.put(key, {"part": "rf_samp_buf_rx", "depth": d, "total": o["total"], "instances": inst,
                      "hier": o["hier"], "wns_synth_ns": o["wns_synth_ns"], "synth_s": o["synth_s"],
                      "vivado_wall_s": o["wall_s"], "tool_s": fl["tool_s"], "tool": o["tool"],
                      "wall_s": round(time.perf_counter() - t0, 1), "load": load, "load_after": load_snapshot()})
        log(f"rf d{d}: total {o['total']} instances {inst} (csynth {fl['tool_s'].get('vitis-run')} s, "
            f"synth {o['synth_s']:.0f} s)")
        _clean_rf(d, str(L4B / "rf_ooc" / f"d{d}"))


def _clean_rf(depth: int, work: str) -> None:
    """Once recorded: the csynth project's bulk (the reports stay) and the synthesis checkpoints."""
    proj = rf_root(depth) / "rf_samp_buf_rx_proj" / "solution1"
    for sub in (".autopilot", "impl", ".debug"):
        shutil.rmtree(proj / sub, ignore_errors=True)
    for f in Path(work).rglob("*.dcp"):
        f.unlink()


# -------------------------------------------------------------------------------------------------
# mem_copy (MemRStream + MemWStream) at each burst length
# -------------------------------------------------------------------------------------------------
OOC_TCL = """create_project -in_memory -part {part}
foreach f {files} {{ read_verilog $f }}
read_xdc clocks.xdc
set t0 [clock milliseconds]
synth_design -top {top} -part {part} -mode out_of_context
set t1 [clock milliseconds]
report_utilization -file util_synth.rpt
report_utilization -hierarchical -hierarchical_depth {depth} -file util_hier.rpt
set s [get_timing_paths -quiet -max_paths 1 -nworst 1 -setup]
if {{[llength $s]}} {{ puts "WF_WNS_synth [get_property SLACK $s]" }}
puts "WF_SECONDS [expr {{($t1 - $t0) / 1000.0}}]"
puts "WF_VERSION [version -short]"
puts "WF_DONE 1"
"""


def ooc_kernel(top: str, vdir: Path, work: Path) -> dict:
    """*top* out of context from every ``.v`` of csynth's *vdir*."""
    return ooc_synth(top, sorted(Path(vdir).glob("*.v")), work, depth=2)


def ooc_synth(top: str, files, work: Path, depth: int = 2) -> dict:
    """*top* from *files*, synthesized out of context at the xczu48dr, 4 ns on ``ap_clk``: the flat
    utilization, the hierarchical one to *depth*, the post-synthesis slack and the seconds."""
    from waveflow.toolchain.toolchain import _tool_env, find_vivado_path
    from waveflow.utils.vivado_report import (
        parse_markers,
        parse_utilization,
        parse_utilization_hierarchical,
    )

    work.mkdir(parents=True, exist_ok=True)
    (work / "clocks.xdc").write_text(f"create_clock -period {PERIOD:g} -name ap_clk [get_ports ap_clk]\n")
    flist = "{" + " ".join(f"{{{Path(f).resolve().as_posix()}}}" for f in files) + "}"
    (work / "ooc.tcl").write_text(OOC_TCL.format(part=PART, files=flist, top=top, depth=depth))
    t0 = time.perf_counter()
    r = subprocess.run([find_vivado_path(), "-mode", "batch", "-nojournal", "-log", "vivado.log",
                        "-source", "ooc.tcl"], cwd=str(work), capture_output=True, text=True,
                       timeout=3600, env=_tool_env(None))
    wall = time.perf_counter() - t0
    out = (r.stdout or "") + (r.stderr or "")
    (work / "vivado_stdout.txt").write_text(out)
    mk = parse_markers(out)
    if r.returncode != 0 or "DONE" not in mk:
        raise RuntimeError(f"OOC synthesis of {top} failed:\n{out[-3000:]}")
    hier = parse_utilization_hierarchical((work / "util_hier.rpt").read_text())
    return {"total": parse_utilization((work / "util_synth.rpt").read_text()),
            "hier": [{"instance": h["instance"], "module": h["module"], "depth": h["depth"],
                      "counters": h["counters"]} for h in hier if h["depth"] <= depth],
            "wns_synth_ns": float(mk["WNS_synth"]) if mk.get("WNS_synth") else None,
            "synth_s": float(mk.get("SECONDS") or 0), "wall_s": round(wall, 1),
            "tool": f"vivado {mk.get('VERSION', '')}"}


def csynth_estimates(sol: Path) -> dict:
    """The csynth report's estimates: the top's total and each RTL module's (``<top>_csynth.xml``
    under ``syn/report``), BRAM_18K / DSP / FF / LUT."""
    import xml.etree.ElementTree as ET

    out: dict = {}
    for xml in sorted((sol / "syn" / "report").glob("*_csynth.xml")):
        try:
            root = ET.parse(xml).getroot()
        except ET.ParseError:
            continue
        res = root.find(".//AreaEstimates/Resources")
        if res is not None:
            out[xml.stem.removesuffix("_csynth")] = {c.tag: c.text for c in res}
    return out


def cmd_mc() -> None:
    log = logger("mc")
    res = Results("L4")
    from examples.toy_s0b_lab.l3_mem import hls_root

    for b in BURSTS:
        key = f"mc/b{b}"
        if res.has(key):
            continue
        sol = hls_root(b) / "mem_copy_proj" / "solution1"
        vdir = sol / "syn" / "verilog"
        if not vdir.is_dir():
            log(f"mc b{b}: no csynth output at {vdir} (run l3_mem hls first); skipped")
            continue
        load = load_snapshot()
        o = ooc_kernel("mem_copy", vdir, L4B / "mc" / f"b{b}")
        res.put(key, {"part": "mem_copy", "burst": b, **o, "csynth": csynth_estimates(sol),
                      "load": load, "load_after": load_snapshot()})
        log(f"mc b{b}: total {o['total']} ({o['synth_s']:.0f} s); "
            + "; ".join(f"{h['instance']}={h['counters']}" for h in o["hier"] if h["depth"] == 1))


if __name__ == "__main__":
    for c in sys.argv[1:]:
        {"xbar": cmd_xbar, "rf": cmd_rf, "mc": cmd_mc}[c]()
