"""l3_mem.py -- S0b L3: the behavioural memory's burst timing at the toy's options (``plans/
toy_shared_memory.md``).

The toy's memory options on the framework's behavioural memory RTL, met by real HLS ``m_axi``
masters -- ``examples/mem_copy``'s ``MemCopy`` (a ``MemRStream`` reading on ``gmem0`` and a
``MemWStream`` writing on ``gmem1``), csynth'd for the ``xczu48dr`` at 250 MHz with
``max_read_burst_length`` / ``max_write_burst_length`` = 4, 8, 16, 32:

* banks 1, 2, 4: each bank its own ``MemoryMod`` on its own port of the AMD crossbar (2 x banks),
  inside the cut, so at RTL each is ``axi_slave_front.v`` + its BRAM leaf;
* rate 2 (``MemoryMod``, ``mm_bram_port.v``: a read word every 2 cycles) and rate 1
  (``PipelinedMemoryMod``, ``mm_bram_port_p1.v``: a word a cycle);
* address mapping ``split`` (source in bank 0, destination in bank 1) or ``same`` (both in bank 0:
  the reader and the writer meet on one slave).  One bank is ``same`` only.

Each point runs one 1-burst job (the lone burst), then three 256-word copies back to back, traced.
From the VCD of the kernel's two bundles (``VALID && READY`` before each rising edge):

* read: each burst's cycles from its AR handshake to RLAST, and the period between the first beats
  of two back-to-back bursts (the next address accepted before the last beat) -- dse_cg's ``2n + 2``;
* write: each burst's cycles from its AW handshake to its B, the period between bursts, and the
  writer's wait: cycles from a B to the next AW's request -- whether it waits for each response
  (dse_cg's 21 cycles a 16-beat write);
* the turnaround (``waveflow.calib.mem_timing.fit_turnaround``, as dse_cg step 1f): the back-to-back
  read periods less what pysim holds the memory for one transaction, from the memory's own harness
  (``memory_harness`` + ``MemCalibStep``, run here once per rate, filed in ``BUILD/l3/calib``).

    python -m examples.toy_s0b_lab.l3_mem hls        # the four csynth builds
    python -m examples.toy_s0b_lab.l3_mem memcal     # the memory harness at both rates
    python -m examples.toy_s0b_lab.l3_mem run        # every point; resumable
"""
from __future__ import annotations

import itertools
import json
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np

from examples.toy_s0b_lab.common import (
    BUILD,
    PART,
    REPO,
    Results,
    check_disk,
    load_snapshot,
    make_logger,
)

L3B = BUILD / "l3"
CALIB = L3B / "calib"
log = make_logger("l3")

BURSTS = (4, 8, 16, 32)
RATES = (2, 1)
POINTS = [(1, "same"), (2, "split"), (2, "same"), (4, "split"), (4, "same")]
SPAN = 1 << 14              # words a bank (128 KB), a power of two for the crossbar's ranges
F = 250e6
JOB_WORDS = 256
N_JOBS = 3
N_CYCLES = 12_000


# -------------------------------------------------------------------------------------------------
# csynth per burst length
# -------------------------------------------------------------------------------------------------
TCL = """set part {{{part}}}
set cf "-Isrc -Iinclude"
puts "WAVEFLOW_INFO: mem_copy max burst {b}"
open_project -reset mem_copy_proj
set_top mem_copy
add_files gen/mem_copy.cpp -cflags $cf
open_solution -reset "solution1"
set_part $part
create_clock -period 4
if {{[catch {{csynth_design}} res]}} {{ puts "WAVEFLOW_ERROR: csynth"; puts $res; exit 1 }}
puts "WAVEFLOW_CSYNTH_OK"
exit 0
"""


def hls_root(b: int) -> Path:
    return L3B / f"hls_b{b}"


def prepare_hls_root(b: int) -> Path:
    """A csynth root for burst length *b*: mem_copy's ``include/`` and ``gen/`` copied, the two
    ``m_axi`` pragmas given ``max_read_burst_length`` / ``max_write_burst_length`` = *b*, and a TCL at
    the toy's part and clock."""
    src = REPO / "examples" / "mem_copy"
    root = hls_root(b)
    root.mkdir(parents=True, exist_ok=True)
    for d in ("include", "gen"):
        if (root / d).exists():
            shutil.rmtree(root / d)
        shutil.copytree(src / d, root / d)
    cpp = root / "gen" / "mem_copy.cpp"
    text = cpp.read_text()
    new, n = re.subn(r"(#pragma HLS INTERFACE m_axi port=(m_in|m_out) offset=off bundle=gmem[01] depth=8192)",
                     rf"\1 max_read_burst_length={b} max_write_burst_length={b}", text)
    if n != 2:
        raise RuntimeError(f"expected 2 m_axi pragmas in {cpp}, found {n}")
    cpp.write_text(new)
    (root / "mem_copy.tcl").write_text(TCL.format(part=PART, b=b))
    return root


# -------------------------------------------------------------------------------------------------
# The system
# -------------------------------------------------------------------------------------------------
def jobs_for(b: int, banks: int, mapping: str) -> list[tuple[int, int, int]]:
    """``(src_off, dst_off, n)`` in words: a lone ``b``-word job, then three 256-word jobs."""
    dst0 = SPAN if mapping == "split" else SPAN // 2
    jobs = [(64, dst0 + 64, b)]
    for k in range(N_JOBS):
        jobs.append((1024 + k * JOB_WORDS, dst0 + 1024 + k * JOB_WORDS, JOB_WORDS))
    return jobs


def l3_system(b: int, rate: int, banks: int, mapping: str):
    from examples.mem_copy.mem_copy import CopyCmd, MemCopy
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.memory import AddrUnit, MemoryMod, PipelinedMemoryMod
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver, StreamSink
    from waveflow.utils.burst_io import write_burst_bundle

    sim = Simulation()
    clk = Clock(freq=F)
    cls = PipelinedMemoryMod if rate == 1 else MemoryMod
    mems = []
    for k in range(banks):
        m = cls(name=f"bank{k}", sim=sim, word_size=64, inline=False, clk=clk, nwords_tot=SPAN,
                addr_unit=AddrUnit.byte, calib_dir=None)
        assert m.alloc(SPAN) == 0
        mems.append(m)
    dut = MemCopy(name="copier", sim=sim, mem_dwidth=64, clk=clk)
    for ep in (dut.m_in, dut.m_out):
        ep.axi_burst = int(b)
    jobs = jobs_for(b, banks, mapping)
    cmds = [np.asarray(CopyCmd(src_off=s, dst_off=d, n_words=n, tx_id=j).serialize(word_bw=64),
                       dtype=np.uint64) for j, (s, d, n) in enumerate(jobs)]
    driver = StreamDriver(sim=sim, bitwidth=64, in_bundle="vectors/s_cmd")
    sink = StreamSink(sim=sim, bitwidth=64, out_bundle="vectors/s_done", has_tlast=True)
    cmd_if = StreamIF(name="cmd_if", sim=sim, clk=clk, bitwidth=64)
    cmd_if.bind("master", driver.stream_ep)
    cmd_if.bind("slave", dut.s_cmd)
    done_if = StreamIF(name="done_if", sim=sim, clk=clk, bitwidth=64)
    done_if.bind("master", dut.s_done)
    done_if.bind("slave", sink.stream_ep)
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=2, nports_slave=banks,
                           bitwidth=64)
    xbar.bind("master_0", dut.m_in)
    xbar.bind("master_1", dut.m_out)
    for k, m in enumerate(mems):
        xbar.bind(f"slave_{k}", m.s_mm)
    assign_address_ranges([m.s_mm for m in mems], [(k * SPAN * 8, SPAN * 8) for k in range(banks)])
    top = DutTop.of("l3_dut", sim, comps=[dut, *mems], ifs=[xbar])

    def inputs(root):
        write_burst_bundle(cmds, Path(root) / "vectors" / "s_cmd")

    sysm = HwSystem(sim, top, n_cycles=N_CYCLES, inputs=inputs,
                    fresh=lambda: l3_system(b, rate, banks, mapping))
    sysm.kernel, sysm.mems, sysm.jobs = dut, mems, jobs
    return sysm


def tag(b, rate, banks, mapping) -> str:
    return f"b{b}r{rate}k{banks}{mapping[:2]}"


def run_point(b: int, rate: int, banks: int, mapping: str) -> dict:
    """The system flow through ``system_xsi``, traced, in ``BUILD/l3/w/<tag>``; csynth from the
    burst length's root.  Returns the VCD path and the flow's timings."""
    from waveflow import events
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.system_dag import add_system_steps

    t = tag(b, rate, banks, mapping)
    sysm = l3_system(b, rate, banks, mapping)
    dag = BuildDag()
    add_system_steps(dag, sysm, work_dir=L3B / "w", top="l3_top", workspace=t,
                     tcls={"mem_copy": Path("mem_copy.tcl")}, timeout=3600, trace=True)
    t0 = time.perf_counter()
    with events.collect() as evs:
        res = dag.run(BuildConfig(root_dir=hls_root(b), params={"synth": "build"}), through="system_xsi")
    wall = time.perf_counter() - t0
    bad = {n: r.message for n, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"{t}: flow failed: {bad}")
    work = L3B / "w" / t
    phases = {}
    for e in evs:
        if e.get("kind") in ("phase", "tool"):
            phases[f"{e['kind']}:{e['name']}"] = round(phases.get(f"{e['kind']}:{e['name']}", 0)
                                                       + float(e.get("elapsed") or 0), 3)
    return {"work": str(work), "vcd": str(work / "l3_top_trace.vcd"), "wall_s": round(wall, 2),
            "tool_s": phases}


# -------------------------------------------------------------------------------------------------
# The waveform
# -------------------------------------------------------------------------------------------------
def find_bundle_prefix(vcd_signals, bundle: str) -> str:
    """The hierarchical prefix ``<scope>.m_axi_<bundle>_`` of the kernel's bundle in the VCD."""
    cands = sorted({s.rsplit(".", 1)[0] for s in vcd_signals if s.endswith(f"m_axi_{bundle}_ARVALID")
                    or s.endswith(f"m_axi_{bundle}_AWVALID")}, key=len)
    if not cands:
        raise RuntimeError(f"no m_axi_{bundle} in the VCD")
    return f"{cands[0]}.m_axi_{bundle}_"


def bursts_from_vcd(vcd: Path) -> dict:
    """The reader's and the writer's bursts (``VcdParser.extract_aximm_bursts``), in cycles."""
    from vcdvcd import VCDVCD

    from waveflow.utils.vcd import VcdParser

    v = VCDVCD(str(vcd))
    out = {}
    for name, bundle, d in (("read", "gmem0", "read"), ("write", "gmem1", "write")):
        prefix = find_bundle_prefix(v.signals, bundle)
        scope = prefix.split(".m_axi_")[0]
        p = VcdParser(v)
        clock = f"{scope}.ap_clk"
        p.add_signal(clock)
        sigs, _bits = p.add_aximm_signals(prefix=prefix, dir=d)
        writes, reads, period = p.extract_aximm_bursts(clock, sigs)
        out[name] = writes if d == "write" else reads
        out["period"] = period
        # B handshakes (extract_aximm_bursts does not time them): sampled the same way.
        if d == "write":
            out["b_times"] = b_handshakes(v, prefix, clock)
    return out


def b_handshakes(v, prefix: str, clock: str) -> list[float]:
    """The times (ns) of the bundle's B handshakes, sampled as ``extract_aximm_bursts`` samples."""
    from waveflow.utils.vcd import (
        VcdParser,
        clock_sample_times,
        extract_clock_times,
        resample_signal,
    )

    p = VcdParser(v)
    p.add_signal(clock)
    names = {}
    for k in ("BVALID", "BREADY"):
        full = next(s for s in v.signals if s.startswith(prefix + k))
        p.add_signal(full)
        names[k] = full
    for s in p.sig_info.values():
        s.get_values()
    ct = np.asarray(extract_clock_times(p.sig_info[clock]))
    st = clock_sample_times(ct)
    bv = resample_signal(p.sig_info[names["BVALID"]], st)
    br = resample_signal(p.sig_info[names["BREADY"]], st)
    hs = np.flatnonzero((bv > 0) & (br > 0))
    return [float(ct[i]) for i in hs]


def analyse(vcd: Path, b: int) -> dict:
    """Per direction: each burst in cycles (relative to the first address handshake of the run)."""
    raw = bursts_from_vcd(vcd)
    per = float(raw["period"])
    t0 = min([float(x["tstart"]) for x in raw["read"] + raw["write"]])

    def cyc(t):
        return int(round((float(t) - t0) / per))

    def rows(bl, kind):
        out = []
        for x in bl:
            kinds = list(x["beat_type"])
            if 0 not in kinds:
                continue
            first = cyc(float(x["data_tstart"]) + kinds.index(0) * per)
            last = cyc(float(x["data_tstart"]) + (len(kinds) - 1 - kinds[::-1].index(0)) * per)
            out.append({"addr_hs": cyc(x["tstart"]), "first": first, "last": last,
                        "beats": int(len(x["data"])), "addr": int(x["addr"]),
                        "stalls": int(sum(1 for k in kinds if k != 0))})
        return out

    rd, wr = rows(raw["read"], "read"), rows(raw["write"], "write")
    bt = [cyc(t) for t in raw["b_times"]]
    for i, w in enumerate(wr):
        w["b"] = bt[i] if i < len(bt) else None
    return {"read": rd, "write": wr, "clk_period_ns": per, "raw": raw}


def summarize_point(an: dict, b: int, timing: dict | None) -> dict:
    """The table's numbers for one point."""
    from waveflow.calib.mem_timing import back_to_back_rows, fit_turnaround

    rd, wr = an["read"], an["write"]
    out: dict = {}
    full_r = [x for x in rd if x["beats"] == b]
    out["read_lone"] = (full_r[0]["last"] - full_r[0]["addr_hs"] + 1) if full_r else None
    # Back to back: the next address accepted before this burst's last beat.
    bb = [(x, y) for x, y in zip(rd, rd[1:]) if y["addr_hs"] <= x["last"] and x["beats"] == b]
    per = [y["first"] - x["first"] for x, y in bb]
    out["read_b2b_period"] = _stats(per)
    out["read_b2b_n"] = len(per)
    full_w = [x for x in wr if x["beats"] == b and x.get("b") is not None]
    out["write_lone"] = (full_w[0]["b"] - full_w[0]["addr_hs"] + 1) if full_w else None
    out["write_burst"] = _stats([x["b"] - x["addr_hs"] + 1 for x in full_w])
    wper = [y["first"] - x["first"] for x, y in zip(full_w, full_w[1:])
            if y["addr_hs"] - x["addr_hs"] < 4 * b + 64]
    out["write_period"] = _stats(wper)
    # The writer's wait: does the next AW come only after this burst's B?  (addr handshake - B)
    waits = [y["addr_hs"] - x["b"] for x, y in zip(full_w, full_w[1:]) if y["addr_hs"] - x["b"] < 4 * b + 64]
    out["write_aw_after_b"] = _stats(waits)
    out["writer_waits_for_b"] = bool(waits) and min(waits) >= 0
    if timing is not None:
        rows = back_to_back_rows(an["raw"]["write"], an["raw"]["read"], an["clk_period_ns"])
        out["turnaround"] = fit_turnaround(rows, timing)
    return out


def _stats(xs) -> dict | None:
    if not xs:
        return None
    a = np.asarray(xs, dtype=float)
    vals, counts = np.unique(a, return_counts=True)
    return {"median": float(np.median(a)), "min": float(a.min()), "max": float(a.max()), "n": int(a.size),
            "hist": {str(int(v) if v == int(v) else v): int(c) for v, c in zip(vals, counts)}}


# -------------------------------------------------------------------------------------------------
# The memory's own harness (its pysim timing, for fit_turnaround)
# -------------------------------------------------------------------------------------------------
#: The harness's memory span: dse_cg's smallest (2^17 words).  At 2^14 its ``calib`` script's
#: addresses wrap, and its 256-word read and write started together land on one address -- an
#: order the RTL and pysim settle differently (the comparison fails).  The leaf is the same RTL at
#: any span; the record is keyed by this one.
MEMCAL_SPAN = 1 << 17


def harness_mem(sim, rate: int, calibrated: bool = False):
    from waveflow.hw.clock import Clock
    from waveflow.hw.memory import AddrUnit, MemoryMod, PipelinedMemoryMod

    cls = PipelinedMemoryMod if rate == 1 else MemoryMod
    return cls(name="bank0", sim=sim, word_size=64, inline=False, clk=Clock(freq=F), nwords_tot=MEMCAL_SPAN,
               addr_unit=AddrUnit.byte, calib_dir=str(CALIB) if calibrated else None)


def memcal(rate: int) -> dict:
    """The memory alone in its harness (``memory_harness`` with dse_cg's ``calib`` script), through
    XSI and pysim, its timing fitted and filed in :data:`CALIB` (``MemCalibStep``)."""
    from examples.ltbf_cg_mem_dse.hw.system import mem_script
    from waveflow import events
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.phase_calib import MemCalibStep
    from waveflow.build.system_dag import add_system_steps
    from waveflow.calib.record_store import ModuleStore
    from waveflow.hw.harness import memory_harness

    CALIB.mkdir(parents=True, exist_ok=True)
    uncal = memory_harness(lambda sim: harness_mem(sim, rate), mem_script("calib", MEMCAL_SPAN),
                           n_cycles=40_000)
    dag = BuildDag()
    prefix = f"memcal_r{rate}_"
    xsi = add_system_steps(dag, uncal, work_dir=L3B / "w", top="l3_mem_unit", prefix=prefix,
                           workspace=f"memcal_r{rate}")
    step = MemCalibStep(sysm=uncal, work=xsi.work, prefix=prefix, store=ModuleStore(CALIB))
    dag.add(step)
    t0 = time.perf_counter()
    with events.collect() as evs:
        res = dag.run(BuildConfig(root_dir=L3B), through=step.name)
    bad = {n: r.message for n, r in res.items() if not r.success}
    if bad:
        raise RuntimeError(f"memcal rate {rate}: {bad}")
    mt = Path(xsi.work) / "mem_timing.json"
    out = json.loads(mt.read_text()) if mt.exists() else None
    tools = {}
    for e in evs:
        if e.get("kind") in ("phase", "tool"):
            k = f"{e['kind']}:{e['name']}"
            tools[k] = round(tools.get(k, 0) + float(e.get("elapsed") or 0), 3)
    return {"wall_s": round(time.perf_counter() - t0, 2), "tool_s": tools, "fit": out}


def stored_timing(rate: int) -> dict | None:
    from waveflow.calib.mem_timing import stored_mem_timing
    from waveflow.calib.record_store import ModuleStore
    from waveflow.simulation.simulation import Simulation

    if not (CALIB / "modules").is_dir():
        return None
    rec = stored_mem_timing(ModuleStore(CALIB), harness_mem(Simulation(), rate))
    return rec.payload if rec else None


# -------------------------------------------------------------------------------------------------
# Commands
# -------------------------------------------------------------------------------------------------
def cmd_hls() -> None:
    from waveflow import events
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.system_dag import add_system_steps

    res = Results("L3")
    for b in BURSTS:
        key = f"hls/b{b}"
        if res.has(key):
            continue
        if not check_disk(log):
            return
        root = prepare_hls_root(b)
        sysm = l3_system(b, 2, 1, "same")
        dag = BuildDag()
        add_system_steps(dag, sysm, work_dir=L3B / "w", top="l3_top", workspace=tag(b, 2, 1, "same"),
                         tcls={"mem_copy": Path("mem_copy.tcl")})
        t0 = time.perf_counter()
        with events.collect() as evs:
            r = dag.run(BuildConfig(root_dir=root, params={"synth": "build"}), through="csynth")
        bad = {n: x.message for n, x in r.items() if not x.success}
        if bad:
            raise RuntimeError(f"csynth b{b}: {bad}")
        vr = sum(float(e.get("elapsed") or 0) for e in evs if e.get("name") == "vitis-run")
        res.put(key, {"burst": b, "csynth_wall_s": round(time.perf_counter() - t0, 2),
                      "vitis_run_s": round(vr, 2), "root": str(root), "load": load_snapshot()})
        log(f"csynth mem_copy b{b}: {vr:.1f} s")


def cmd_memcal() -> None:
    res = Results("L3")
    for rate in RATES:
        key = f"memcal/r{rate}"
        if res.has(key):
            continue
        log(f"memcal rate {rate}")
        out = memcal(rate)
        res.put(key, {"rate": rate, **out, "stored": stored_timing(rate), "load": load_snapshot()})
        log(f"  memcal r{rate}: {out['wall_s']} s, timing {stored_timing(rate)}")


def cmd_run(only: str | None = None) -> None:
    res = Results("L3", bursts=list(BURSTS), rates=list(RATES), points=[list(p) for p in POINTS],
                  span_words=SPAN, jobs=f"one lone burst-length job, then {N_JOBS} x {JOB_WORDS} words",
                  clock_mhz=F / 1e6)
    for b, rate, (banks, mapping) in itertools.product(BURSTS, RATES, POINTS):
        t = tag(b, rate, banks, mapping)
        if only and not re.fullmatch(only, t):
            continue
        key = f"point/{t}"
        if res.has(key):
            continue
        if not check_disk(log):
            return
        log(f"{t}: run")
        load = load_snapshot()
        rp = run_point(b, rate, banks, mapping)
        an = analyse(Path(rp["vcd"]), b)
        summ = summarize_point(an, b, stored_timing(rate))
        res.put(key, {"burst": b, "rate": rate, "banks": banks, "mapping": mapping, "flow": rp,
                      "summary": summ, "read": an["read"], "write": an["write"], "load": load})
        log(f"  {t}: read lone {summ['read_lone']} b2b {summ['read_b2b_period']and summ['read_b2b_period']['median']} | "
            f"write lone {summ['write_lone']} burst {summ['write_burst'] and summ['write_burst']['median']} "
            f"period {summ['write_period'] and summ['write_period']['median']} "
            f"aw-after-b {summ['write_aw_after_b'] and summ['write_aw_after_b']['median']} "
            f"turn {summ.get('turnaround')}")
        # The workspace's bulk (the elaborated snapshot) once its numbers are recorded; the VCD
        # (small), the logs and the reports stay.
        shutil.rmtree(Path(rp["work"]) / "xsim.dir", ignore_errors=True)


def cmd_resummarize() -> None:
    """Every recorded point's summary again, from its kept VCD -- after the memory's harness has
    filed its timing (the turnaround needs it)."""
    res = Results("L3")
    for key, r in list(res.rows.items()):
        if not key.startswith("point/"):
            continue
        vcd = Path(r["flow"]["vcd"])
        if not vcd.exists():
            log(f"{key}: no VCD at {vcd}; summary kept")
            continue
        an = analyse(vcd, r["burst"])
        r["summary"] = summarize_point(an, r["burst"], stored_timing(r["rate"]))
        r["read"], r["write"] = an["read"], an["write"]
        res.put(key, r)
        log(f"{key}: turnaround {r['summary'].get('turnaround')}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "run":
        cmd_run(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        {"hls": cmd_hls, "memcal": cmd_memcal, "resummarize": cmd_resummarize}[cmd]()
