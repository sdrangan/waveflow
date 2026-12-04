"""c12_costs.py -- what each block and each device's calibration costs at C = 12, timed from empty build roots on the
otherwise idle lab machine (Vitis HLS / Vivado / xsim 2025.1; ``plans/aoa_buffer_pool.md``, *Model v8 at RTL, the C = 12
costs and the resource model*, step 4).  The C = 8 counterpart is ``calib_cost.py``; the replay prices from
``dse/costs.py`` / ``dse/replay_site.py``, which this does not touch: it writes ``c12_costs.json`` beside this file,
each number with its source, and the user re-prices from it.

**Blocks** (csynth and out-of-context implementation, each in a root of its own, every step's wall time):

* ``search16`` / ``search8``: the search unit (the sequencer, its ``SystolicEngine``, its reader) at 16 x 16 and
  8 x 8, two banks of 512 bits, R = 4, the ring (the paper's ring), ``no_store`` as recorded in ``c12_costs.json``
  (since ``plans/systolic_core_v2.md`` the engine's array is RTL and the option retired: to be re-measured) --
  csynth, then ``export_design -flow impl`` (``examples/systolic/fed_impl.py``, as ``search_impl.py`` at C = 8);
* ``check``: the check unit, the same bank shape and R;
* ``controller11`` / ``controller21``: the controller's device with its pools at (1, 1) and (2, 1) search and check
  units (the dispatcher and the arbiter inside it at (2, 1));
* ``dispatcher``: ``StreamDispatch`` alone, two workers, 128 bits, first free, one credit (the controller's pool),
  csynth and implementation;
* ``xbar512`` / ``xbar256``: the whole DUT's crossbar (four masters: the writer, the reader, one search and one
  check unit; the capture's front on its slave side), generated and implemented out of context
  (``waveflow.build.axi_xbar.synth_axi_xbar``).

**Calibration harnesses** (each device's gate systems at C = 12, through ``compare``, every build step's wall time,
as ``calib_cost.py``): ``cal_capture`` (Part A, both bank shapes), ``cal_capture_pool`` (the pool's capture, with and
without catch-up), ``cal_controller`` (Part B), ``cal_check`` and ``cal_search`` (Part C, both bank shapes, the search
at 16 x 16 and 8 x 8), ``cal_window`` (Part C: two readers on the 256-bit window), ``cal_dut`` (Part D: one whole
DUT, the pool without catch-up on 200 blocks of load 0.25 -- the run ``replay_site`` scales xsim by).

    python -m examples.aoa_detect.c12_costs --root /a/scratch/dir [--items search16 check ...] [--keep-before KEY]

``--keep-before KEY`` keeps each replaced entry's values under ``KEY`` in its new entry (``before_core_v2``: the
measurements before ``plans/systolic_core_v2.md``), so the change is visible beside the new numbers; an entry
that already holds ``KEY`` carries it forward, so a re-run keeps the first.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "c12_costs.json"
C = 12
PART, PERIOD_NS = "xczu48dr-ffvg1517-2-e", 4.0
#: The paper's ring's bank shape and depth, for the units built alone.
NB, R = 2, 4


def _timed(fn, *a, **k) -> tuple[object, float]:
    t = time.perf_counter()
    out = fn(*a, **k)
    return out, round(time.perf_counter() - t, 1)


def _vitis(tcl: Path, work: Path) -> None:
    from waveflow.toolchain import toolchain

    r = toolchain.run_vitis_hls(tcl, work_dir=work, capture_output=True)
    if getattr(r, "returncode", 0) != 0:
        raise RuntimeError(f"csynth {tcl}: {(r.stdout or '')[-2000:]}")


def _impl(root: Path, top: str, params: dict, module=None) -> dict:
    """``export_design -flow impl`` in the csynth project under *root*, and its report.  A *module* with
    hand-written RTL beside its kernel (the search unit's array, ``plans/systolic_core_v2.md``) is implemented
    with it instead -- its wrapper and the RTL's sources, synthesized then placed and routed out of context
    (``examples/systolic/core_impl.py``, Default placement) -- since ``export_design`` sees the kernel alone."""
    from examples.systolic import fed_impl as FI

    if module is not None and getattr(module, "rtl_mods", None):
        from examples.systolic import core_impl as CI
        from examples.systolic.systolic_measure import _resources

        def flow():
            CI.write_wrapper(root, module)
            s = CI.synth(root, top, threads=4)
            if not s["ok"]:
                raise RuntimeError(f"synth {top}: see {root / 'impl' / 'synth.log'}")
            return CI.run(root, "default", 4)

        _r, secs = _timed(flow)
        run = CI.report(root)["runs"]["default"]
        impl = {k: run.get(k) for k in ("lut", "ff", "dsp", "bram_tiles", "wns_ns", "tns_ns")}
        impl["timing_met"] = (run.get("wns_ns") or -1) >= 0
        impl["flow"] = "core_impl (the wrapper and its RTL), default placement"
        return {"impl_s": secs, "csynth_estimate": _resources(root / f"{top}_proj"), "impl": impl}
    r, secs = _timed(FI.run, "", root, top)
    if not r["ok"]:
        raise RuntimeError(f"impl {top}: see {root / 'impl.log'}")
    rep = FI.report("", root, top, params)
    return {"impl_s": secs, "csynth_estimate": rep["csynth"], "impl": rep["impl"]}


def _block(root: Path, gen, csynth_tcl: Path, top: str, params: dict, module=None) -> dict:
    _r, gen_s = _timed(gen)
    _r, syn_s = _timed(_vitis, csynth_tcl, root)
    out = {"top": top, "params": params, "codegen_s": gen_s, "csynth_s": syn_s,
           **_impl(root, top, params, module)}
    out["total_s"] = round(out["codegen_s"] + out["csynth_s"] + out["impl_s"], 1)
    return out


def search(root: Path, A: int) -> dict:
    from examples.aoa_detect import search_build as sb
    from examples.aoa_detect.search_unit import search_device
    from waveflow.simulation.simulation import Simulation

    opts = ()                 # the RTL array, the engine's default at Pmax 1 (no_store retired)
    top = sb.top_spec(R, A, opts, NB, C).top_name
    module = search_device(R, A, opts, NB, C)(name=top, sim=Simulation())
    return _block(root, lambda: sb.generate(root, R=R, A=A, opts=opts, n_banks=NB, C=C),
                  sb.tcl_path(root, top), top, {"A": A, "n_banks": NB, "R": R, "store": "ring", "opts": list(opts)},
                  module)


def check(root: Path) -> dict:
    from examples.aoa_detect import check_build as kb

    top = kb.top_of(NB, C, R)
    return _block(root, lambda: kb.generate(NB, root, R=R, C=C), kb.tcl_path(root, top), top,
                  {"n_banks": NB, "R": R, "store": "ring"})


def controller(root: Path, pools: tuple[int, int]) -> dict:
    from examples.aoa_detect import ctl_build as cb

    top = cb.top_of(*pools, C)
    return _block(root, lambda: cb.generate(root, pools, C), cb.tcl_path(root, top), top,
                  {"n_search": pools[0], "n_check": pools[1]})


def dispatcher(root: Path) -> dict:
    """``StreamDispatch`` alone (``waveflow.streams.rtl.build_block_dag``): its csynth step, then implemented."""
    from examples.aoa_detect.capture import MSG_BW
    from waveflow.build.build import BuildConfig
    from waveflow.calib.fixtures.stream_blocks import credit_bursts, widen
    from waveflow.streams import rtl
    from waveflow.streams.dispatch import jobs_of

    work = {"s_in": widen(jobs_of(1, "long"), MSG_BW), "s_free": widen(credit_bursts(0), MSG_BW)}
    (dag, top), gen_s = _timed(rtl.build_block_dag, root / "xw", "dispatch", 2, MSG_BW, 1, "first_free",
                               workload=work, credits=1, part=PART, period_ns=PERIOD_NS)
    res, syn_s = _timed(dag.run, BuildConfig(root_dir=root, params={}), through="csynth")
    bad = {k: r.message[-400:] for k, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"dispatcher csynth: {bad}")
    # the HLS project is the block's own top (``stream_dispatch``), not the harness's top
    proj = next(p for p in root.rglob("*_proj") if (p / "solution1" / "syn" / "report" / "csynth.xml").is_file())
    hls_top = proj.name[: -len("_proj")]
    params = {"n_out": 2, "bitwidth": MSG_BW, "policy": "first_free", "credits": 1}
    out = {"top": hls_top, "harness_top": top, "params": params, "codegen_s": gen_s, "csynth_s": syn_s,
           "csynth_steps": {k: round(float(r.elapsed_seconds or 0), 1) for k, r in res.items()},
           **_impl(proj.parent, hls_top, params)}
    out["total_s"] = round(out["csynth_s"] + out["impl_s"], 1)
    return out


def xbar(root: Path, bits: int) -> dict:
    """The whole DUT's crossbar at *bits* (from the paper's ring at 2 banks, the pool on 4 banks at 256 bits)."""
    import dataclasses

    from examples.aoa_detect import dut_rtl as D
    from waveflow.build.axi_xbar import generate_axi_xbar, synth_axi_xbar

    run = D.SIX_RUNS[2] if bits == 512 else D.SIX_RUNS[1]
    dag, p = D.build_dag(run)
    spec = dag._step_by_name[f"{p}system_rtl"].spec
    cfg = dataclasses.replace(spec.xbar, part=PART)
    if cfg.data_width != bits:
        raise ValueError(f"{run.name}: its crossbar is {cfg.data_width} bits, not {bits}")
    ip, gen_s = _timed(generate_axi_xbar, cfg, root / "ip")
    res, wall = _timed(synth_axi_xbar, cfg, ip, root / "synth", PERIOD_NS, impl=True)
    r = res.to_json() if hasattr(res, "to_json") else dataclasses.asdict(res)
    return {"from_design": run.name, "config": {k: v for k, v in dataclasses.asdict(cfg).items()
                                                if isinstance(v, (int, str, float, bool))},
            "generate_s": gen_s, "synth_s": r.get("synth_seconds"), "impl_s": r.get("impl_seconds"),
            "wall_s": wall, "total_s": round(gen_s + wall, 1),
            "impl": r.get("impl"), "wns_ns": r.get("wns_ns"), "whs_ns": r.get("whs_ns"), "tool": r.get("tool")}


# -- the calibration harnesses (each device's gate systems through compare) ------------------------------------

def _run(dag, root: Path, throughs: list[str], allow_compare: bool = False) -> list[dict]:
    from examples.aoa_detect.calib_cost import _run as run

    return run(dag, root, throughs, allow_compare=allow_compare)


def cal_capture(root: Path) -> dict:
    from examples.aoa_detect import capture_system_build as csb

    out = {}
    for nb in (2, 4):
        dag, prefixes = csb.build_dag(nb, C=C)
        out[f"{nb} banks"] = _run(dag, root / f"b{nb}", [f"{p}compare" for p in prefixes.values()])
    return out


def cal_capture_pool(root: Path) -> dict:
    from examples.aoa_detect import capture_system_build as csb

    out = {}
    for nb in (2, 4):
        runs = [r for r in list(csb.RUNS_POOL_C12) + list(csb.RUNS_POOL_CU_C12) if r[0][0] == nb]
        dag, prefixes = csb.build_dag(nb, runs, readers=[], C=C)
        out[f"{nb} banks"] = _run(dag, root / f"b{nb}", [f"{p}compare" for p in prefixes.values()])
    return out


def cal_controller(root: Path) -> dict:
    from examples.aoa_detect import ctl_system_build as tsb

    dag, p = tsb.build_dag(C=C)
    # compare's known difference at C = 12 (test_aoa_controller_c12.py, a strict xfail): two results from the two
    # pools reach the controller 1 cycle apart at RTL and 5 in pysim, so compare's per-stream order differs
    return {"2 + 2 units": _run(dag, root, [f"{p}compare"], allow_compare=True)}


def cal_check(root: Path) -> dict:
    from examples.aoa_detect import check_system_build as ksb

    out = {}
    for nb in (2, 4):
        dag, prefixes = ksb.build_dag(nb, C=C)
        out[f"{nb} banks"] = _run(dag, root / f"b{nb}", [f"{p}compare" for p in prefixes.values()])
    return out


def cal_search(root: Path) -> dict:
    from examples.aoa_detect.search_system_build import RUNS_C12, build_dag

    out = {}
    for nb, A in ((2, 16), (2, 8), (4, 16), (4, 8)):
        dag, prefixes = build_dag(RUNS_C12, A=A, opts=(), n_banks=nb, C=C)
        out[f"{nb} banks, {A} x {A}"] = _run(dag, root / f"b{nb}_a{A}", [f"{prefixes[s]}compare" for s in RUNS_C12])
    return out


def cal_window(root: Path) -> dict:
    import waveflow.calib.fixtures.bram_window_contention as bc
    from waveflow.calib.platform import packaged_platforms_dir

    plat = packaged_platforms_dir() / "xczu48dr_250mhz_vitis2025_1"
    runs = bc.build_dag(root / "fixture", plat, [(2, "mm_bram_port_pipe", 256)])
    (dag, r, p, _work), = runs.values()
    return {"two readers, 256 bits": _run(dag, Path(r), [f"{p}compare"])}


def cal_dut(root: Path) -> dict:
    from examples.aoa_detect import dut_rtl as D

    run = D.POOL_RUNS[0]
    dag, p = D.build_dag(run)
    return {run.name: _run(dag, root, [f"{p}compare"])}


BLOCKS = {"search16": lambda r: search(r, 16), "search8": lambda r: search(r, 8), "check": check,
          "controller11": lambda r: controller(r, (1, 1)), "controller21": lambda r: controller(r, (2, 1)),
          "dispatcher": dispatcher, "xbar512": lambda r: xbar(r, 512), "xbar256": lambda r: xbar(r, 256)}
HARNESSES = {"cal_capture": cal_capture, "cal_capture_pool": cal_capture_pool, "cal_controller": cal_controller,
             "cal_check": cal_check, "cal_search": cal_search, "cal_window": cal_window, "cal_dut": cal_dut}


def _summary(points: dict) -> dict:
    per = {p: round(sum(s["seconds"] for s in steps), 1) for p, steps in points.items()}
    kinds: dict[str, float] = {}
    for steps in points.values():
        for s in steps:
            kinds[s["kind"]] = round(kinds.get(s["kind"], 0) + s["seconds"], 1)
    return {"seconds_per_point": per, "seconds": round(sum(per.values()), 1), "by_kind": kinds}


def _others() -> list[str]:
    """Tool processes not started by this run (the machine must be otherwise idle)."""
    out = subprocess.run(["ps", "-eo", "pid,user,args"], capture_output=True, text=True,
                         check=False).stdout.splitlines()
    mine, pid = set(), os.getpid()                   # this run and every process above it (its launcher's
    while pid > 1 and str(pid) not in mine:          # command line may name the tools)
        mine.add(str(pid))
        try:
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
    mine.add(str(os.getppid()))
    return [ln.strip()[:160] for ln in out
            if any(t in ln for t in ("vivado", "vitis_hls", "xsim", "xelab")) and ln.split()[0] not in mine]


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", required=True, help="an empty scratch directory (each item gets a fresh root in it)")
    ap.add_argument("--items", nargs="*", default=list(BLOCKS) + list(HARNESSES))
    ap.add_argument("--keep-before", default=None, metavar="KEY",
                    help="keep each replaced entry's values under KEY in its new entry (e.g. before_core_v2)")
    a = ap.parse_args(argv)
    base = Path(a.root).resolve()
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    data.setdefault("blocks", {})
    data.setdefault("calibration", {})
    for item in a.items:
        root = base / item
        if root.exists():
            shutil.rmtree(root)                # empty: every step runs
        root.mkdir(parents=True)
        others, load0 = _others(), os.getloadavg()[0]
        t0 = time.time()
        try:
            got = (BLOCKS.get(item) or HARNESSES[item])(root)
            err = None
        except Exception as e:  # noqa: BLE001 -- recorded, and the next item runs
            got, err = {}, f"{type(e).__name__}: {e}"[-1500:]
        wall = round(time.time() - t0, 1)
        meta = {"wall_s": wall, "error": err, "started": datetime.fromtimestamp(t0).isoformat(timespec="seconds"),
                "load_at_start": round(load0, 2), "other_tool_processes_at_start": others,
                "source": f"examples/aoa_detect/c12_costs.py --items {item}, root {root}; Vitis HLS / Vivado / xsim "
                          f"2025.1, {os.cpu_count()} cores"}
        section = "blocks" if item in BLOCKS else "calibration"
        prev = data[section].get(item)
        if item in BLOCKS:
            entry = {**got, **meta}
        else:
            entry = {"points": got, **(_summary(got) if got else {}), **meta}
        if a.keep_before and prev:
            entry[a.keep_before] = prev.get(a.keep_before) or {k: v for k, v in prev.items() if k != a.keep_before}
        data[section][item] = entry
        OUT.write_text(json.dumps(data, indent=1, default=str) + "\n", encoding="utf-8")
        print(item, "error" if err else "ok", wall, "s", err or "", flush=True)


if __name__ == "__main__":     # pragma: no cover
    main()
