"""l1_speed.py -- S0b L1: XSI simulation speed at the toy's size (``plans/toy_shared_memory.md``).

Three existing designs near the toy's size, each built once and run at three lengths (10^6, 3x10^6
and 10^7 cycles), so the build, a run's fixed start-up and its per-cycle cost separate:

* ``rf``  -- ``examples/rf_samp_buf_rx`` through the system flow: the sample buffer (the toy's front
  end), fed by the RFDC model at 64 MSPS on the 250 MHz fabric for the whole run, with a 256-sample
  capture command every 8192 samples (the gate's 16 blocks and four commands, lengthened);
* ``mc``  -- ``examples/mem_copy`` through the system flow: ``MemRStream`` + ``MemWStream`` copying
  back-to-back 512-word jobs (16 source and 16 destination regions, reused) on the testbench memory;
* ``xb``  -- the 2 x 1 ``axi_crossbar`` of ``examples/xbar_profile`` (SAMD, 64 bits, generated for the
  ``xczu48dr``) between two host BFMs and one memory BFM: each master alternates a 16-beat write and
  a 16-beat read for the whole run.

The run length is a run parameter (``vectors/run.json``'s ``n_cycles``), so one build serves the
three lengths.  Each design is measured under two conditions: **alone** (no other tool process on the
machine, checked) and **beside** one other RTL run (a companion: the ``mc`` design's 10^7-cycle run
in a workspace of its own, looped for the whole condition).  Per condition: one forced build (the
run.sh phases compile_rtl / elaborate / compile_tb), then the three runs.

    python -m examples.toy_s0b_lab.l1_speed prepare        # build the workspaces (system flow)
    python -m examples.toy_s0b_lab.l1_speed measure        # alone, then beside; resumable
    python -m examples.toy_s0b_lab.l1_speed pysim          # pysim at 10^6 cycles (rf, mc), the ratio
"""
from __future__ import annotations

import json
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from examples.toy_s0b_lab.common import (
    BUILD,
    LOGS,
    PART,
    REPO,
    VIV,
    Results,
    check_disk,
    load_snapshot,
    make_logger,
    run_sh,
    wait_alone,
)

LENGTHS = (1_000_000, 3_000_000, 10_000_000)
L1B = BUILD / "l1"
log = make_logger("l1")

# -------------------------------------------------------------------------------------------------
# rf: the sample buffer, lengthened
# -------------------------------------------------------------------------------------------------
from examples.rf_samp_buf_rx.rf_samp_buf_rx import (  # noqa: E402
    SAMP_BW,
    RfSampBufRxSystem,
    RfSampBufRxTB,
    _signed,
    command_bursts,
    ramp_samples,
)
from waveflow.simulation.simulation import Simulation  # noqa: E402

RF_BLK = 256
#: 64 MSPS on the 250 MHz fabric: a 256-sample block every 1000 cycles.  Enough blocks for 10^7.
RF_NBLK = 10_500
RF_CAPTURE_EVERY = 8192
RF_CAPTURE_N = 256


def rf_commands(nblk: int = RF_NBLK) -> list[tuple[int, int, int]]:
    """A 256-sample capture every 8192 samples, each in the future when issued (served one at a
    time, each waits for its window).  16-bit indices wrap; the buffer compares them modulo."""
    nsamp = nblk * RF_BLK
    n = (nsamp - 4096) // RF_CAPTURE_EVERY
    return [((k % 65535) + 1, (4096 + k * RF_CAPTURE_EVERY) % 65536, RF_CAPTURE_N) for k in range(n)]


@dataclass
class RfLongSystem(RfSampBufRxSystem):
    n_cycles: int = 20_000
    n_blk: int = RF_NBLK

    def graph(self) -> RfSampBufRxTB:
        return RfSampBufRxTB(name="xsi_tb", sim=Simulation(), n_cycles=int(self.n_cycles),
                             n_blk=int(self.n_blk))

    def write_inputs(self, root) -> None:
        from waveflow.simulation.rf_tb import write_rf_bundle
        from waveflow.utils.burst_io import write_burst_bundle

        root = Path(root)
        nsamp = int(self.n_blk) * RF_BLK
        ramp = ramp_samples(nsamp)
        full = float(1 << (SAMP_BW - 1))
        sig = np.asarray(_signed(ramp), dtype=float) / full
        blocks = [sig[i * RF_BLK:(i + 1) * RF_BLK].reshape(1, -1) for i in range(int(self.n_blk))]
        write_rf_bundle(blocks, root / "vectors" / "rf_in")
        spw = int(self.tb.word.samp_per_word)
        write_burst_bundle(command_bursts(rf_commands(int(self.n_blk)), word_bw=SAMP_BW * spw),
                           root / "vectors" / "cmd")


def rf_check(vec: Path) -> dict:
    """Responses the RTL run produced: count and statuses (0 = OK)."""
    from examples.rf_samp_buf_rx.rf_samp_buf_rx import RxResp
    from waveflow.utils.burst_io import read_burst_bundle

    d = vec / "resp"
    if not (d / "words.bin").exists():
        return {"resp": 0}
    flat = np.concatenate(read_burst_bundle(d)).astype(np.uint64)
    n = RxResp.nwords_per_inst(16)
    st = [int(RxResp().deserialize(flat[i:i + n], word_bw=16).status) for i in range(0, flat.size - n + 1, n)]
    adc = vec / "counters" / "xsi_tb_adc_axis.json"
    out = {"resp": len(st), "resp_ok": sum(1 for s in st if s == 0)}
    if adc.exists():
        a = json.loads(adc.read_text())
        out.update(adc_words=a.get("words_sent"), adc_dropped=a.get("dropped"))
    return out


# -------------------------------------------------------------------------------------------------
# mc: mem_copy, lengthened
# -------------------------------------------------------------------------------------------------
MC_N = 512
MC_REGIONS = 16
MC_JOBS = 20_000      # more than 10^7 cycles can finish (12,000 finished in about 8x10^6)


def mc_jobs(n_jobs: int = MC_JOBS):
    from examples.mem_copy.mem_copy_sim import CopyJob

    dst0 = 64 + MC_REGIONS * MC_N + 64
    return tuple(CopyJob(64 + MC_N * (k % MC_REGIONS), dst0 + MC_N * (k % MC_REGIONS), MC_N)
                 for k in range(n_jobs))


def mc_system(n_cycles: int = 20_000, n_jobs: int = MC_JOBS):
    from examples.mem_copy.mem_copy_sim import mem_copy_system

    return mem_copy_system(jobs=mc_jobs(n_jobs), n_cycles=n_cycles)


def mc_check(vec: Path) -> dict:
    from waveflow.utils.burst_io import read_burst_bundle

    d = vec / "s_done"
    if not (d / "words.bin").exists():
        return {"done": 0}
    words = np.concatenate(read_burst_bundle(d)) if (d / "words.bin").stat().st_size else []
    return {"done_words": int(len(words))}     # one CopyResp word per job at 64 bits


# -------------------------------------------------------------------------------------------------
# xb: the 2 x 1 crossbar between BFMs, a free-running two-master load
# -------------------------------------------------------------------------------------------------
XB_TOP = "xb_top"
XB_TB = "xb_tb"


def xb_cfg(mode: str = "SAMD", dw: int = 64):
    from examples.xbar_profile.xbar_profile import xbar_config

    return xbar_config("2x1", mode, dw, part=PART)


def render_xb_load_tb(cfg, dll: str) -> str:
    """Two AxiMmMasters, each alternating a 16-beat write and a 16-beat read to MI 0 at its own
    addresses, refilled so neither ever idles; runs exactly ``n_cycles`` (run.json) cycles."""
    bpw = cfg.data_width // 8
    words = min(cfg.mi[0].size // bpw, 1 << 16)
    return f"""// xb_tb.cpp -- S0b L1: a free-running two-master load through the 2 x 1 crossbar.
#include "xsi_bfm.h"
using namespace wfbfm;

int main() {{
    XsiSim sim("{dll}", "xb.wdb");
    FlatMemory mem0({words}, {bpw});
    AxiMmMaster h0(sim.dut(), "s0_axi", {bpw}, 0);
    AxiMmMaster h1(sim.dut(), "s1_axi", {bpw}, 1);
    AxiMmReadSlave r0(sim.dut(), "m0_axi", mem0);
    AxiMmWriteSlave w0(sim.dut(), "m0_axi", mem0);
    std::vector<XsiSimObj*> all = {{&mem0, &h0, &h1, &r0, &w0}};
    auto drive = [&] {{ for (auto* p : all) p->drive(); }};
    const long n = run_param("n_cycles", 100000);
    AxiMmMaster* hs[2] = {{&h0, &h1}};
    size_t queued[2] = {{0, 0}}, done[2] = {{0, 0}};
    auto refill = [&](int k) {{
        AxiMmMaster& h = *hs[k];
        while (done[k] < h.nops() && h.op(done[k]).done()) ++done[k];
        while (h.nops() - done[k] < 4) {{
            size_t i = queued[k]++;
            uint64_t addr = (uint64_t)k * 0x8000 + (i / 2 % 64) * 0x80;
            if (i % 2 == 0) {{
                std::vector<uint64_t> v(16);
                for (int j = 0; j < 16; ++j) v[j] = (i << 8) + j;
                h.write(addr, v, 0);
            }} else {{
                h.read(addr, 16, 0);
            }}
        }}
    }};
    for (auto* p : all) p->pre_sim();
    sim.reset(drive);
    long cyc = 0;
    for (; cyc < n; ++cyc) {{
        refill(0); refill(1);
        sim.clock_low();  for (auto* p : all) p->sample();
        sim.clock_high(); for (auto* p : all) p->update(); drive();
    }}
    for (auto* p : all) p->post_sim();
    std::printf("XB cycles=%ld done0=%zu done1=%zu\\n", cyc, done[0], done[1]);
    sim.close();
    return 0;
}}
"""


def xb_prepare(work: Path) -> None:
    from waveflow.build.axi_xbar import generate_axi_xbar, render_xbar_bfm_top
    from waveflow.build.xsi_workspace import XsiWorkspace

    cfg = xb_cfg()
    ip = generate_axi_xbar(cfg, BUILD / "ip")
    ws = XsiWorkspace(work, top=XB_TOP)
    ws.prepare(rtl_files=list(ip.sim_files) + [f"{XB_TOP}.v"], include_dirs=ip.include_dirs,
               tb_name=XB_TB, tb_cpp=render_xb_load_tb(cfg, ws.design_dll),
               extra_files={f"{XB_TOP}.v": render_xbar_bfm_top(cfg, XB_TOP)})
    r = run_sh(work, XB_TOP, XB_TB, "build", log=log)
    if not r["ok"]:
        raise RuntimeError(f"xb build failed:\n{r['tail']}")
    vec = work / "xsi_run" / "vectors"
    vec.mkdir(parents=True, exist_ok=True)
    (vec / "run.json").write_text(json.dumps({"n_cycles": 20000}))
    r = run_sh(work, XB_TOP, XB_TB, "run", vec, log=log)
    if not r["ok"]:
        raise RuntimeError(f"xb run failed:\n{r['tail']}")


def xb_check(out_tail: str) -> dict:
    import re

    m = re.search(r"XB cycles=(\d+) done0=(\d+) done1=(\d+)", out_tail)
    return {"cycles": int(m.group(1)), "ops0": int(m.group(2)), "ops1": int(m.group(3))} if m else {}


# -------------------------------------------------------------------------------------------------
# The designs
# -------------------------------------------------------------------------------------------------
def tb_flags(root: Path) -> str:
    from waveflow.toolchain.toolchain import find_vitis_include_dir

    dirs = [d for d in (find_vitis_include_dir(), root / "include") if d is not None and Path(d).is_dir()]
    return " ".join(f"-I{Path(d).resolve().as_posix()}" for d in dirs)


DESIGNS = {
    "rf": {"root": REPO / "examples" / "rf_samp_buf_rx", "top": "rf_samp_buf_rx_system",
           "tcl": {"rf_samp_buf_rx": Path("rf_samp_buf_rx.tcl")},
           "what": "rf_samp_buf_rx system flow: RfSampBufRx (1024-word BRAM) fed by the RFDC model at 64 MSPS "
                   "/ 250 MHz, a 256-sample capture every 8192 samples"},
    "mc": {"root": REPO / "examples" / "mem_copy", "top": "mem_copy_system",
           "tcl": {"mem_copy": Path("mem_copy.tcl")},
           "what": "mem_copy system flow: MemRStream + MemWStream, back-to-back 512-word copies on the "
                   "testbench memory"},
    "xb": {"top": XB_TOP,
           "what": "2 x 1 axi_crossbar (SAMD, 64 bit, xczu48dr IP) between two AxiMmMaster BFMs and one "
                   "memory BFM; each master alternates 16-beat writes and reads"},
}


def work_of(d: str, comp: bool = False) -> Path:
    if d == "xb":
        return L1B / "xb"
    return L1B / (f"{d}_comp" if comp else d) / DESIGNS[d]["top"]


def flow_prepare(d: str, comp: bool = False) -> None:
    """Build *d*'s workspace through the system flow (csynth must be fresh: --synth check), with
    the long scenario and a short bound; the flow's own run (20,000 cycles) checks it works."""
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.system_dag import add_system_steps

    spec = DESIGNS[d]
    sysm = RfLongSystem() if d == "rf" else mc_system()
    dag = BuildDag()
    add_system_steps(dag, sysm, work_dir=L1B / (f"{d}_comp" if comp else d), top=spec["top"],
                     tcls=spec["tcl"], timeout=7200)
    res = dag.run(BuildConfig(root_dir=spec["root"], params={"synth": "check"}), through="system_xsi")
    bad = {n: r.message for n, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"{d}: flow failed: {bad}")
    log(f"{d}{' (companion)' if comp else ''}: workspace ready at {work_of(d, comp)}")


def base_vec(d: str, comp: bool = False) -> Path:
    return work_of(d, comp) / "xsi_run" / "vectors"


def vec_for(d: str, n_cycles: int, tag: str, comp: bool = False) -> Path:
    """A vectors directory for one run: the flow's scenario, copied, its bound set to *n_cycles*."""
    src = base_vec(d, comp)
    dst = work_of(d, comp).parent / "runs" / f"{tag}_{n_cycles}"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for p in src.iterdir():
        if p.is_dir() and p.name in ("out", "resp", "counters", "s_done", "golden", "traces"):
            continue                       # outputs of the flow's run
        if p.suffix == ".wdb":
            continue
        (shutil.copytree if p.is_dir() else shutil.copyfile)(p, dst / p.name)
    rj = dst / "run.json"
    params = json.loads(rj.read_text()) if rj.exists() else {}
    params["n_cycles"] = int(n_cycles)
    rj.write_text(json.dumps(params, indent=1) + "\n")
    return dst


def tb_name(d: str) -> str:
    return XB_TB if d == "xb" else f"{DESIGNS[d]['top']}_tb"


def cxx(d: str) -> str:
    return "" if d == "xb" else tb_flags(DESIGNS[d]["root"])


# -------------------------------------------------------------------------------------------------
# The companion: one other RTL run, looped
# -------------------------------------------------------------------------------------------------
COMP_SCRIPT = L1B / "companion.sh"
COMP_STOP = L1B / "companion.stop"


def start_companion() -> subprocess.Popen:
    """The ``mc`` design's 10^7-cycle run in its own workspace, looped until :data:`COMP_STOP` exists
    (and at most 40 times, so it cannot outlive a dead parent for long)."""
    vec = vec_for("mc", LENGTHS[-1], "comp", comp=True)
    work = work_of("mc", comp=True)
    COMP_STOP.unlink(missing_ok=True)
    COMP_SCRIPT.write_text(f"""#!/bin/bash
export VIV={VIV}
export WF_TB_CXXFLAGS="{cxx('mc')}"
cd {work}
for i in $(seq 1 40); do
  [ -e {COMP_STOP} ] && break
  echo "companion run $i start $(date +%s.%N)"
  bash run.sh mem_copy_system mem_copy_system_tb run {vec} | grep -E "WF_PHASE|XSI_EXITCODE"
  echo "companion run $i end $(date +%s.%N)"
done
""")
    COMP_SCRIPT.chmod(0o755)
    f = open(LOGS / "l1_companion.log", "a")
    p = subprocess.Popen(["bash", str(COMP_SCRIPT)], stdout=f, stderr=subprocess.STDOUT,
                         start_new_session=True)
    log(f"companion started: pid {p.pid} (mc, {LENGTHS[-1]} cycles, looped)")
    time.sleep(15)        # let it get into its simulate phase
    return p


def stop_companion(p: subprocess.Popen) -> None:
    COMP_STOP.touch()
    try:
        import os
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    p.wait(timeout=60)
    log("companion stopped")


# -------------------------------------------------------------------------------------------------
# Measurement
# -------------------------------------------------------------------------------------------------
def measure_design(res: Results, d: str, cond: str) -> None:
    work, top, tb = work_of(d), DESIGNS[d]["top"], tb_name(d)
    key = f"{d}/{cond}/build"
    if not res.has(key):
        before = load_snapshot()
        r = run_sh(work, top, tb, "build", tb_cxxflags=cxx(d), log=log)
        if not r["ok"]:
            raise RuntimeError(f"{d} build failed:\n{r['tail']}")
        res.put(key, {"design": d, "condition": cond, "kind": "build", "wall_s": r["wall_s"],
                      "cpu_s": r["cpu_s"], "phases": r["phases"], "load_before": before,
                      "load_after": load_snapshot()})
    for n in LENGTHS:
        key = f"{d}/{cond}/run/{n}"
        if res.has(key):
            continue
        vec = vec_for(d, n, cond)
        before = load_snapshot()
        r = run_sh(work, top, tb, "run", vec, tb_cxxflags=cxx(d), timeout=4 * 3600, log=log)
        if not r["ok"]:
            raise RuntimeError(f"{d} run {n} failed:\n{r['tail']}")
        check = rf_check(vec) if d == "rf" else mc_check(vec) if d == "mc" else xb_check(r["tail"])
        sim_s = r["phases"].get("simulate", r["wall_s"])
        res.put(key, {"design": d, "condition": cond, "kind": "run", "n_cycles": n,
                      "wall_s": r["wall_s"], "cpu_s": r["cpu_s"], "simulate_s": sim_s,
                      "cycles_per_s": round(n / sim_s, 1), "check": check, "load_before": before,
                      "load_after": load_snapshot()})
        log(f"  {d} {cond} {n}: {sim_s:.1f} s ({n / sim_s:,.0f} cycles/s) {check}")
        shutil.rmtree(vec, ignore_errors=True)


def fit(res: Results) -> None:
    """Per design and condition: run_s = startup + n / rate, least squares over the three lengths."""
    out = {}
    for d in DESIGNS:
        for cond in ("alone", "beside"):
            rows = [res.get(f"{d}/{cond}/run/{n}") for n in LENGTHS]
            if not all(rows):
                continue
            n = np.array([r["n_cycles"] for r in rows], float)
            t = np.array([r["simulate_s"] for r in rows], float)
            slope, icpt = np.polyfit(n, t, 1)
            b = res.get(f"{d}/{cond}/build")
            out[f"{d}/{cond}"] = {"design": d, "condition": cond,
                                  "build_s": b["wall_s"] if b else None,
                                  "build_phases": b["phases"] if b else None,
                                  "startup_s": round(float(icpt), 2),
                                  "cycles_per_s_fit": round(float(1 / slope), 1),
                                  "cycles_per_s_at": {int(r["n_cycles"]): r["cycles_per_s"] for r in rows},
                                  "max_resid_s": round(float(np.max(np.abs(t - (icpt + slope * n)))), 2)}
    res.data["fit"] = out
    res.save()
    for k, v in out.items():
        log(f"FIT {k}: build {v['build_s']} s, startup {v['startup_s']} s, "
            f"{v['cycles_per_s_fit']:,.0f} cycles/s (resid {v['max_resid_s']} s)")


def cmd_prepare() -> None:
    if not check_disk(log):
        sys.exit(1)
    for d in ("rf", "mc"):
        if not (work_of(d) / f"{tb_name(d)}.bin").exists():
            flow_prepare(d)
    if not (work_of("mc", comp=True) / f"{tb_name('mc')}.bin").exists():
        flow_prepare("mc", comp=True)
    if not (work_of("xb") / f"{XB_TB}.bin").exists():
        xb_prepare(work_of("xb"))


def cmd_rescenario() -> None:
    """Rewrite the ``mc`` workspaces' scenario (``xsi_run/vectors``) with :data:`MC_JOBS` jobs -- the
    RTL and the testbench do not depend on the job count, so no rebuild.  (The first 12,000 jobs ran
    dry before 10^7 cycles.)"""
    for comp in (False, True):
        root = work_of("mc", comp) / "xsi_run"
        for p in root.joinpath("vectors").iterdir():
            if p.name != "run.json":
                (shutil.rmtree if p.is_dir() else Path.unlink)(p)
        mc_system().write_scenario(root)
        log(f"mc{' (companion)' if comp else ''}: scenario rewritten with {MC_JOBS} jobs at {root}")


def cmd_measure() -> None:
    res = Results("L1", lengths=list(LENGTHS),
                  designs={k: v["what"] for k, v in DESIGNS.items()},
                  conditions={"alone": "no other tool process on the machine (checked before each design)",
                              "beside": "one companion RTL run (mc system, 10^7 cycles, own workspace) looped "
                                        "for the whole condition"},
                  method="one forced build (run.sh build) then three runs (run.sh run) per design and "
                         "condition; simulate_s is run.sh's simulate phase (load the snapshot, run, dump)")
    for d in DESIGNS:
        if all(res.has(f"{d}/alone/run/{n}") for n in LENGTHS) and res.has(f"{d}/alone/build"):
            continue
        w = wait_alone(log)
        res.put(f"{d}/alone/wait", w)
        measure_design(res, d, "alone")
    if not all(res.has(f"{d}/beside/run/{n}") for d in DESIGNS for n in LENGTHS):
        comp = start_companion()
        try:
            for d in DESIGNS:
                measure_design(res, d, "beside")
        finally:
            stop_companion(comp)
    fit(res)


def cmd_pysim() -> None:
    """pysim's speed on the same scenarios at 10^6 cycles (rf, mc): the RTL/pysim ratio at this size."""
    import tempfile

    res = Results("L1")
    for d in ("rf", "mc"):
        key = f"{d}/pysim/{LENGTHS[0]}"
        if res.has(key):
            continue
        n = LENGTHS[0]
        # The scenario sized to n cycles (pysim runs until its sources run dry): rf at a block a
        # 1,000 cycles; mc at the 1,626 jobs the RTL finished in 10^6 cycles.
        sysm = (RfLongSystem(n_cycles=n, n_blk=n // 1000 + 4) if d == "rf"
                else mc_system(n_cycles=n, n_jobs=1626 * n // 1_000_000))
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            t0 = time.perf_counter()
            sysm.write_scenario(Path(tmp))
            t1 = time.perf_counter()
            try:
                sysm.run()
                ok = True
                err = None
            except Exception as e:  # noqa: BLE001 -- the golden is the gate's, not this workload's
                ok, err = False, repr(e)[:300]
            t2 = time.perf_counter()
        sim_now = float(sysm.sim.env.now)
        cycles = sim_now / float(sysm.clk.period)
        res.put(key, {"design": d, "kind": "pysim", "n_cycles": n, "scenario_s": round(t1 - t0, 2),
                      "run_s": round(t2 - t1, 2), "sim_cycles": round(cycles),
                      "cycles_per_s": round(cycles / (t2 - t1), 1), "ok": ok, "error": err,
                      "load": load_snapshot()})
        log(f"pysim {d}: {cycles:,.0f} cycles in {t2 - t1:.1f} s ({cycles / (t2 - t1):,.0f} cycles/s) ok={ok}")


if __name__ == "__main__":
    {"prepare": cmd_prepare, "measure": cmd_measure, "pysim": cmd_pysim, "rescenario": cmd_rescenario,
     "fit": lambda: fit(Results("L1"))}[sys.argv[1]]()
