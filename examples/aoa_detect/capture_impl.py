"""capture_impl.py -- the front-end device at C = 12 implemented: Vivado out of context at 4 ns
(``plans/aoa_site_c12_rtl.md``, Part A, step 4).

    python -m examples.aoa_detect.capture_impl run    [--banks 2 4] [--R 2 4 8] [--root DIR] [--jobs N]
                                                      [--post-route-opt] [--cascade N]
    python -m examples.aoa_detect.capture_impl report [--banks 2 4] [--R 2 4 8] [--root DIR]
                                                      [--post-route-opt] [--cascade N]
                                                      # -> examples/aoa_detect/capture_impl.json
    python -m examples.aoa_detect.capture_impl run --pool --R 4     # the buffer pool's device (key _pool)
    python -m examples.aoa_detect.capture_impl run --pool --catch-up --R 1 2      # with catch-up (_cu_pool)

The device is the capture's sub-top in the system of ``capture_system.py`` (the capture kernel, csynth'd by
Vitis HLS 2025.1, with its ring windows -- each bank a ``bram_t2p`` padded to a power of two -- the
header window, the register bank and their adaptor), at ``R`` = 2, 4, 8 and two banks of 512 bits or
four of 256, catch-up on, 16 credits.  The sub-top is synthesized out of context
(:func:`waveflow.build.system_ooc.synth_sub_ooc`, its netlist kept), then placed and routed from that
checkpoint here (``opt_design``, ``place_design``, ``phys_opt_design``, ``route_design``): the routed
utilization (URAM against the design-space model, :func:`model`) and timing (WNS, WHS, the worst path).
Ports carry no I/O delay, as ``export_design -flow impl`` gives.  Two tool settings, each its own record
(not a design change): ``--post-route-opt`` (a ``phys_opt_design -directive AggressiveExplore`` after
routing, key ``_ppo``) and ``--cascade N`` (``synth_design -max_bram_cascade_height N``, key ``_casN``) --
at R = 8 neither bank shape closes 4 ns without one (``plans/aoa_site_c12_rtl.md``'s record).  The build roots are their own (default
``<this directory>/impl_c12/rtl<bits>``), so a run never shares generated files with the gates' roots.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "capture_impl.json"
C = 12


def variant(nb: int, R: int, store: str = "ring", catch_up: bool = False) -> tuple:
    """The ring's point (catch-up on, 16 credits), or the buffer pool's (``plans/aoa_buffer_pool.md``: no
    credits; catch-up as *catch_up*)."""
    if store == "pool":
        return (int(nb), bool(catch_up), 16, int(R), C, "pool")
    return (int(nb), True, 16, int(R), C)


def root_of(base: Path, nb: int) -> Path:
    from examples.aoa_detect import capture_build as cb

    return Path(base) / f"rtl{cb.bus_bits(nb, C)}"


def _dag(nb: int, R: int, store: str = "ring", catch_up: bool = False):
    from examples.aoa_detect.capture_system_build import build_dag

    run = (variant(nb, R, store, catch_up), "siteg")
    dag, prefixes = build_dag(nb, [run], readers=[], C=C)
    return dag, prefixes[run]


def sub_of(spec) -> str:
    """The capture device's sub-top: the one holding the capture kernel."""
    return next(s.name for s in spec.subs if any(m.startswith("aoa_capture") for m in spec.sources_of(s.name)[1]))


def pr_tcl(dcp: str, post_route_opt: bool = False) -> str:
    return "\n".join([
        "proc wf_slack {tag} {",
        "  set s [get_timing_paths -quiet -max_paths 1 -nworst 1 -setup]",
        "  if {[llength $s]} {",
        '    puts "WF_WNS_$tag [get_property SLACK $s]"',
        '    puts "WF_LEVELS_$tag [get_property LOGIC_LEVELS $s]"',
        '    puts "WF_PATH_$tag [get_property STARTPOINT_PIN $s] -> [get_property ENDPOINT_PIN $s]"',
        "  }",
        "  set h [get_timing_paths -quiet -max_paths 1 -nworst 1 -hold]",
        '  if {[llength $h]} { puts "WF_WHS_$tag [get_property SLACK $h]" }',
        "}",
        f"open_checkpoint {{{dcp}}}",
        "set t0 [clock milliseconds]",
        "opt_design",
        "place_design",
        "phys_opt_design",
        "route_design",
        # an implementation strategy, not a design change: a post-route physical optimization
        *(["phys_opt_design -directive AggressiveExplore"] if post_route_opt else []),
        "set t1 [clock milliseconds]",
        "report_utilization -file util_impl.rpt",
        "report_utilization -hierarchical -hierarchical_depth 4 -file util_impl_hier.rpt",
        "report_timing_summary -max_paths 10 -file timing_impl.rpt",
        "wf_slack impl",
        "set wf_clks {}",
        'foreach c [get_clocks] { lappend wf_clks "[get_property NAME $c]:[get_property PERIOD $c]" }',
        'puts "WF_CLOCKS [join $wf_clks ,]"',
        'puts "WF_SECONDS [expr {($t1 - $t0) / 1000.0}]"',
        'puts "WF_VERSION [version -short]"',
        'puts "WF_DONE 1"',
    ]) + "\n"


def run(nb: int, R: int, base: Path, post_route_opt: bool = False, cascade: int | None = None,
        store: str = "ring", catch_up: bool = False) -> dict:
    """csynth and the system's Verilog (the DAG through ``system_rtl``), the sub-top's synthesis, then
    place and route: the point's record (also ``<work>/result.json``).  *post_route_opt*: a
    ``phys_opt_design -directive AggressiveExplore`` after routing (``<work>_ppo``).  *cascade*: the
    sub-top synthesized again with ``synth_design -max_bram_cascade_height`` *cascade* (``<work>_casN``):
    a synthesis setting, not a design change -- a deep bank is then several shorter block-RAM cascades
    and a LUT mux, instead of one cascade as deep as the bank."""
    from examples.aoa_detect import capture_build as cb
    from waveflow.build.build import BuildConfig
    from waveflow.build.system_dag import rtl_rel
    from waveflow.build.system_ooc import synth_sub_ooc
    from waveflow.toolchain.toolchain import _tool_env, find_vivado_path
    from waveflow.utils.vivado_report import parse_markers, parse_utilization

    root = root_of(base, nb)
    dag, p = _dag(nb, R, store, catch_up)
    cfg = BuildConfig(root_dir=root, params={})
    res = dag.run(cfg, through=f"{p}system_rtl")
    bad = {k: r.message for k, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"{p}system_rtl: {bad}")
    # The study's part and clock, as the capture's csynth (capture_build.PART / PERIOD_NS): a build with
    # no platform selected would give the toolchain's default (tcl_target), another part altogether.
    part, period = cb.PART, cb.PERIOD_NS
    spec = dag._step_by_name[f"{p}system_rtl"].spec
    sub = sub_of(spec)
    kdirs = {m: root / rtl_rel(m) for m in spec.modules}
    syn, _cached = synth_sub_ooc(spec, sub, kernel_dirs=kdirs, part=part, period_ns=period,
                                 out_dir=root / "ooc")
    work = root / "impl" / (f"{p.rstrip('_')}" + (f"_cas{cascade}" if cascade else "")
                            + ("_ppo" if post_route_opt else ""))
    stamp = work / "result.json"
    if stamp.is_file() and json.loads(stamp.read_text())["synth_key"] == syn.key \
            and json.loads(stamp.read_text())["part"] == part:
        return json.loads(stamp.read_text())
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    dcp, synth_counters, wns_synth = syn.checkpoint, syn.counters, syn.wns_ns
    if cascade:                      # the same sources and script, the cascade height bounded
        sdir = work / "syn"
        sdir.mkdir()
        src = Path(syn.checkpoint).parent
        shutil.copy(src / "clocks.xdc", sdir / "clocks.xdc")
        tcl = (src / "synth_ooc.tcl").read_text(encoding="utf-8")
        assert "-mode out_of_context" in tcl
        tcl = tcl.replace("-mode out_of_context", f"-mode out_of_context -max_bram_cascade_height {int(cascade)}")
        if "write_checkpoint" not in tcl:
            tcl = tcl.replace('puts "WF_SECONDS', 'write_checkpoint -force design.dcp\nputs "WF_SECONDS')
        (sdir / "synth_ooc.tcl").write_text(tcl, encoding="utf-8")
        rs = subprocess.run([find_vivado_path(), "-mode", "batch", "-nojournal", "-log", "vivado.log",
                             "-source", "synth_ooc.tcl"], cwd=str(sdir), capture_output=True, text=True,
                            timeout=4 * 3600, env=_tool_env(None))
        so = (rs.stdout or "") + (rs.stderr or "")
        (sdir / "vivado_stdout.txt").write_text(so, encoding="utf-8")
        smk = parse_markers(so)
        if rs.returncode != 0 or "DONE" not in smk:
            raise RuntimeError(f"synthesis of {sub} with cascade {cascade} failed:\n{so[-3000:]}")
        dcp = (sdir / "design.dcp").resolve().as_posix()
        synth_counters = parse_utilization((sdir / "util_synth.rpt").read_text(encoding="utf-8"))
        wns_synth = float(smk["WNS_synth"]) if smk.get("WNS_synth") else None
    (work / "pr.tcl").write_text(pr_tcl(dcp, post_route_opt), encoding="utf-8")
    r = subprocess.run([find_vivado_path(), "-mode", "batch", "-nojournal", "-log", "vivado.log",
                        "-source", "pr.tcl"], cwd=str(work), capture_output=True, text=True,
                       timeout=4 * 3600, env=_tool_env(None))
    out = (r.stdout or "") + (r.stderr or "")
    (work / "vivado_stdout.txt").write_text(out, encoding="utf-8")
    mk = parse_markers(out)
    if r.returncode != 0 or "DONE" not in mk:
        raise RuntimeError(f"place and route of {sub} ({p}) failed:\n{out[-3000:]}")
    rec = {"n_banks": nb, "R": R, "C": C, "store": store, "catch_up": bool(catch_up) if store == "pool" else True,
           "sub": sub, "part": part, "period_ns": period,
           "synth_key": syn.key, "synth": synth_counters, "wns_synth_ns": wns_synth,
           "max_bram_cascade_height": cascade,
           "impl": parse_utilization((work / "util_impl.rpt").read_text(encoding="utf-8")),
           "wns_ns": float(mk["WNS_impl"]) if mk.get("WNS_impl") else None,
           "whs_ns": float(mk["WHS_impl"]) if mk.get("WHS_impl") else None,
           "logic_levels": int(float(mk["LEVELS_impl"])) if mk.get("LEVELS_impl") else None,
           "critical_path": mk.get("PATH_impl", ""), "clocks": mk.get("CLOCKS", ""),
           "tool": f"vivado {mk.get('VERSION', '')}".strip(), "pr_seconds": float(mk.get("SECONDS") or 0),
           "synth_seconds": syn.seconds, "post_route_opt": bool(post_route_opt)}
    stamp.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    try:                                   # the checkpoints are large; the numbers are kept
        for f in work.rglob("*.dcp"):
            f.unlink()
    except OSError:
        pass
    return rec


def model(nb: int, R: int) -> dict:
    """The design-space study's model of the ring at the point (``dse.space.resources``' URAM term: each
    bank ``ceil(bank_bits / 72)`` URAM wide and ``ceil(mem_words / 4096)`` deep, no block RAM)."""
    import math

    from examples.aoa_detect.ring import RingLayout

    lay = RingLayout(C=C, R=R, n_banks=nb, wpc=2)
    return {"uram": lay.n_banks * math.ceil(lay.bank_bits / 72) * math.ceil(lay.mem_words / 4096),
            "bram": 0, "bank_words": lay.bank_words, "mem_words": lay.mem_words}


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    from concurrent.futures import ThreadPoolExecutor

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--banks", nargs="*", type=int, default=[2, 4])
    ap.add_argument("--R", nargs="*", type=int, default=[2, 4, 8])
    ap.add_argument("--root", default=str(HERE / "impl_c12"))
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--post-route-opt", action="store_true",
                    help="a post-route phys_opt_design -directive AggressiveExplore (key suffix _ppo)")
    ap.add_argument("--cascade", type=int, default=None,
                    help="synth_design -max_bram_cascade_height N (key suffix _casN)")
    ap.add_argument("--pool", action="store_true", help="the buffer pool's device (key c12_<n>b_pool_r<R>)")
    ap.add_argument("--catch-up", action="store_true", help="the pool with catch-up (key c12_<n>b_cu_pool_r<R>)")
    ap.add_argument("--key-suffix", default="", help="report: appended to each record's key (e.g. _energy_tree), so "
                                                     "a re-measurement sits beside the record it repeats")
    a = ap.parse_args(argv)
    store = "pool" if a.pool else "ring"
    cu = bool(a.pool and a.catch_up)
    base = Path(a.root).resolve()
    pts = [(nb, R) for nb in a.banks for R in a.R]
    if a.what == "run":
        # one bank count's points share a root (its codegen, csynth's projects): run them in turn
        def chain(nb):
            out = []
            for R in a.R:
                try:
                    rec = run(nb, R, base, a.post_route_opt, a.cascade, store, cu)
                    out.append(rec)
                    print(f"{nb}b R={R}: WNS {rec['wns_ns']} ns, {rec['impl']}", flush=True)
                except Exception as e:     # noqa: BLE001 - report and go on with the next point
                    print(f"{nb}b R={R}: FAILED {e}"[:3000], flush=True)
            return out

        with ThreadPoolExecutor(max_workers=min(a.jobs, len(a.banks))) as ex:
            list(ex.map(chain, a.banks))
        return
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    for nb, R in pts:
        sfx = (f"_cas{a.cascade}" if a.cascade else "") + ("_ppo" if a.post_route_opt else "")
        stamp = root_of(base, nb) / "impl" / (_dag(nb, R, store, cu)[1].rstrip("_") + sfx) / "result.json"
        if not stamp.is_file():
            print(f"{nb}b R={R}: no result")
            continue
        rec = json.loads(stamp.read_text(encoding="utf-8"))
        rec["model"] = model(nb, R)
        key = f"c12_{nb}b" + ("_cu" if cu else "") + ("_pool" if a.pool else "") + f"_r{R}{sfx}{a.key_suffix}"
        data[key] = rec
        print(key, rec["wns_ns"], rec["impl"], rec["model"], flush=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
