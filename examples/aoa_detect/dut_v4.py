"""dut_v4.py -- the whole DUT at C = 12 at RTL against pysim (``plans/aoa_site_c12_rtl.md``, Part D).

Five v4 designs (:data:`DESIGNS`, ``dse.space.Design``, two sample words a cycle) on ``dse.oracle``'s gated
site (``siteg``, seed 1, 500 blocks at 2,083 cycles): the front end (the capture kernel, gated, with its
ring windows -- 2 x 512 or 4 x 256, padded -- header window and register bank behind one adaptor), the
controller's device (the controller and its pools), the search units on the fed engine, its array RTL
(``search_unit.search_device(R, A, (), n_banks, 12)``, v4's ``fed``; ``plans/systolic_core_v2.md``: until
2026-12-03 the HLS core with its store compiled out, ``("no_store",)``, on which the record was run) and the
check units (``units.check_device(n_banks, R, 12)``), on one crossbar, with a ``MemWStream`` the testbench
writes the thresholds through and a ``MemRStream`` that reads the counters back after the run.  The pysim
model it is held to is the study's (``dse.oracle.system_kw(d, "pysim")``: ``AoaSystem`` with the gated
golden), at the RTL's pacing (2,083 cycles a block, 20 blocks of tail).

    python -m examples.aoa_detect.dut_v4 run [--designs 1 2 ...]    # the system flow through compare
    python -m examples.aoa_detect.dut_v4 report                     # -> examples/aoa_detect/dut_v4.json

Per design and backend: each result message's decision time (from its block's last sample word: median,
p90, p99, max), the loss (``score.score_sectors``, any sector, against the gated golden's reference) and the
stream-level loss, the late reads, the drops (the capture's counters, read back at RTL), and the RTL run's
xsim time and speed (cycles a second); then the five's order by p99 and by loss in each backend and their
rank correlation (Spearman).  Beside them the **device-level pysim** (:func:`dut_system` run in pysim, what
``compare`` holds the RTL to): its counts, and whether its result messages are the RTL's.  A late read
decides nothing and leaves no message, so the RTL's late reads are the device pysim's where its results and
counters are the RTL's (``rtl["late"]``; ``None`` where they are not).
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

from examples.aoa_detect.capture import MSG_BW, CInt16, capture_kernel, sample_burst
from examples.aoa_detect.dse.space import Design
from examples.aoa_detect.schemas import Counters, ResultMsg, Thresholds
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR
from waveflow.hw.arrayutils import write_array

HERE = Path(__file__).resolve().parent
OUT = HERE / "dut_v4.json"
C = 12
FREQ = 250e6
#: The five designs (the plan's table, Part D as revised 2026-11-30; util under the block-RAM model).
DESIGNS = {
    1: Design(n_banks=2, A=16, n_search=2, n_check=1, R=8, n_cred=16, catch_up=True, wpc=2),
    2: Design(n_banks=2, A=16, n_search=2, n_check=2, R=4, n_cred=4, catch_up=True, wpc=2),
    3: Design(n_banks=4, A=8, n_search=4, n_check=1, R=4, n_cred=16, catch_up=True, wpc=2),
    4: Design(n_banks=2, A=8, n_search=2, n_check=2, R=8, n_cred=16, catch_up=False, wpc=2),
    5: Design(n_banks=4, A=16, n_search=1, n_check=1, R=2, n_cred=4, catch_up=False, wpc=2),
}
#: The workload (``dse.oracle``): the gated site, its seed and length, the RTL's pacing and the tail.
WORKLOAD, SEED, N_BLOCKS, BLOCK_CYCLES, TAIL_BLOCKS = "siteg", 1, 500, 2083, 20
#: v4's search unit's engine options: none -- the fed engine's array is RTL, its default at Pmax 1
#: (plans/systolic_core_v2.md; ``("no_store",)``, the store compiled out, before the option was retired).
OPTS = ()
#: The thresholds go in before the first block: the samples start this many cycles in.
SAMPLES_START = 400
#: The capture <-> controller links, a pooled unit's, a pool of one's (``AoaSystem``'s).
CTL_LINK_DEPTH, POOL_LINK_DEPTH, STRAIGHT_LINK_DEPTH = 64, 4, 64
#: The crossbar at 250 MHz (``bram_window_contention.XBAR_SETTINGS``), as ``AoaSystem``'s.
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
SRC_DIR = "src"
WORK_DIR = "xsi_work"
#: The xsim run's limit: 500 blocks of a 1,024-bit ring and up to four 16 x 16 units take over the system
#: flow's default hour (xsim 2025.1, five runs side by side).
XSIM_TIMEOUT = 8 * 3600


def root(k: int) -> Path:
    """Design *k*'s build root, ``rtl_v4_d<k>/``: a root a design (no two designs share a search unit's top
    -- each has its own ``R`` or side -- so the five build and run side by side)."""
    return HERE / f"rtl_v4_d{int(k)}"


def top(k: int) -> str:
    return f"aoa_dut_v4_d{k}"


def work_of(k: int) -> Path:
    return root(k) / WORK_DIR / f"{top(k)}_{top(k)}"


@cache
def workload():
    """``(blocks, truth, ref, ref_score, wcfg)``: ``dse.oracle``'s gated site, its truth, the reference's
    detected emitters and its sector score (for the stream-level loss)."""
    from examples.aoa_detect.dse import oracle
    from examples.aoa_detect.workload import timing_workload

    blocks, truth, ref = oracle.workload(SEED, N_BLOCKS, WORKLOAD)
    return (list(blocks), truth, ref, oracle._ref_scores[(SEED, N_BLOCKS, WORKLOAD)],
            timing_workload(seed=SEED, **oracle.WORKLOADS[WORKLOAD]))


def golden():
    from examples.aoa_detect.dse.oracle import golden_kw
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    return AoaGolden(GoldenConfig(C=C, **golden_kw(WORKLOAD)))


def thresholds() -> Thresholds:
    import math

    g = golden()
    return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))


def model(k: int):
    """The study's pysim of design *k* (``AoaSystem``, ``oracle.system_kw(d, "pysim")``) on the workload,
    at the RTL's pacing, run."""
    from examples.aoa_detect.dse.oracle import system_kw
    from examples.aoa_detect.system import AoaSystem

    blocks = workload()[0]
    s = AoaSystem(golden=golden(), **system_kw(DESIGNS[k], "pysim"))
    s.run(blocks, block_cycles=BLOCK_CYCLES, tail_blocks=TAIL_BLOCKS)
    return s


def dut_system(k: int, n_cycles: int | None = None):
    """Design *k*'s whole DUT and testbench (the module docstring), as ``HwSystem(sim, dut)``."""
    from examples.aoa_detect.capture_build import gating
    from examples.aoa_detect.controller import controller_device
    from examples.aoa_detect.search_unit import search_device
    from examples.aoa_detect.units import PLATFORM, check_device
    from waveflow.calib.fixtures.bram_window_contention import TimedSink
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemRStream, MemWStream, MRCmd, MWCmd
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver
    from waveflow.utils.burst_io import write_burst_bundle

    d = DESIGNS[k]
    blocks = workload()[0]
    sim = Simulation()
    clk = Clock(freq=FREQ)
    nb, R = d.n_banks, d.R
    cap = capture_kernel(nb, d.catch_up, d.n_cred, R=R, C=C, **gating(C))(name="cap", sim=sim, clk=clk)
    bw, kc = cap.bank_bits, cap.bank_bits // 64
    front = build_mm_device(cap, sim=sim, clk=clk, mem_dwidth=bw, prefix="cap_")
    for v in front.views.values():                    # the windows timed from their records
        if hasattr(v, "b_port"):
            v.calib_dir = PLATFORM
    ctl = controller_device(d.n_search, d.n_check, C)(name="ctl", sim=sim, clk=clk, platform_dir=PLATFORM)
    srch = [search_device(R, d.A, OPTS, nb, C)(name=f"srch{u}", sim=sim, clk=clk) for u in range(d.n_search)]
    chk = [check_device(nb, R, C)(name=f"chk{u}", sim=sim, clk=clk) for u in range(d.n_check)]
    wr = MemWStream(name="wr", sim=sim, mem_dwidth=bw, clk=clk)
    rd = MemRStream(name="rd", sim=sim, mem_dwidth=bw, clk=clk)
    masters = [wr.m_mem, rd.m_mem, *(u.m_mem for u in srch), *(u.m_mem for u in chk)]
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=len(masters), nports_slave=1,
                           bitwidth=bw, **XBAR)
    for i, m in enumerate(masters):
        xbar.bind(f"master_{i}", m)
    slaves, ranges = front.ranges(0)
    for i, sl in enumerate(slaves):
        xbar.bind(f"slave_{i}", sl)
    assign_address_ranges(slaves, ranges)

    def link(nm, master, slave, bits, depth=None):
        i = StreamIF(name=nm, sim=sim, clk=clk, bitwidth=bits, **({} if depth is None else {"depth": int(depth)}))
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)

    link("notif_if", cap.m_notif, ctl.s_notif, MSG_BW, CTL_LINK_DEPTH)
    link("state_if", ctl.m_state, cap.s_state, MSG_BW, CTL_LINK_DEPTH)
    for tag, units, n in (("a", srch, d.n_search), ("d", chk, d.n_check)):
        depth = STRAIGHT_LINK_DEPTH if n == 1 else POOL_LINK_DEPTH
        for u, dev in enumerate(units):
            link(f"{tag}job{u}_if", getattr(ctl, f"m_{tag}job{u}"), dev.s_job, MSG_BW, depth)
            link(f"{tag}res{u}_if", dev.m_res, getattr(ctl, f"s_{tag}res{u}"), MSG_BW, depth)
    nw = cap.C * cap.B // cap.wpc                     # beats a block
    sw = 512 * cap.wpc
    samp = StreamDriver(name="samp", sim=sim, bitwidth=sw, in_bundle="vectors/samp", has_tlast=True,
                        start_gap_cycles=SAMPLES_START, burst_gap_cycles=max(BLOCK_CYCLES - nw, 0),
                        accept_bundle="vectors/samp_acc")
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    res = TimedSink(name="res", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/res", has_tlast=True, queue_size=64)
    # Under contention pysim's front and the AMD crossbar serve concurrent readers in different orders, so
    # two results close together can leave the arbiter the other way round (dut_system's ``rate``): the
    # example checks the set, and each one's time.
    res.recording_check = "example"
    link("samp_if", samp.stream_ep, cap.s_samp, sw)
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    link("res_if", ctl.m_result, res.stream_ep, MSG_BW, 64)
    if n_cycles is None:
        n_cycles = SAMPLES_START + (len(blocks) + TAIL_BLOCKS) * BLOCK_CYCLES
    read_at = int(n_cycles) - 1000                    # the counters, after the last block's end
    rcmd = StreamDriver(name="rcmd", sim=sim, bitwidth=bw, in_bundle="vectors/rcmd", start_gap_cycles=read_at)
    out = TimedSink(name="out", sim=sim, bitwidth=bw, out_bundle="vectors/out", queue_size=64)
    link("rcmd_if", rcmd.stream_ep, rd.s_cmd, bw)
    link("out_if", rd.m_out, out.stream_ep, bw)
    dut = DutTop.of(f"aoa_dut_v4_{nb}b", sim, comps=[front, ctl, *srch, *chk, wr, rd], ifs=[xbar])
    regs = front.layout["regs"]
    bpw = bw // 8
    ncfg = Thresholds.nwords_per_inst(bw)
    wcmds = [MWCmd(addr=regs.base // bpw, len=ncfg), MWCmd(addr=regs.commit_addr // bpw, len=1)]
    wdata = [np.asarray(thresholds().serialize(word_bw=bw), dtype=np.uint64).reshape(ncfg, -1),
             np.ones((1, kc), dtype=np.uint64)]

    def rows(msg, w):
        return np.asarray(msg.serialize(word_bw=w), dtype=np.uint64).reshape(-1, max(1, w // 64))

    def inputs(rootdir) -> None:
        v = Path(rootdir) / "vectors"
        write_burst_bundle([np.asarray(write_array(sample_burst(re, im), elem_type=CInt16, word_bw=sw),
                                       dtype=np.uint64).reshape(-1, sw // 64) for _n, re, im in blocks],
                           v / "samp", word_chunks=sw // 64)
        write_burst_bundle([rows(c, bw) for c in wcmds], v / "wcmd", word_chunks=kc)
        write_burst_bundle(wdata, v / "wdat", word_chunks=kc)
        nstat = Counters.nwords_per_inst(bw)
        write_burst_bundle([rows(MRCmd(addr=regs.status_addr // bpw, len=nstat), bw)], v / "rcmd",
                           word_chunks=kc)

    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, fresh=lambda: dut_system(k, n_cycles))
    sysm.clk, sysm.kernel, sysm.front, sysm.ctl, sysm.design = clk, cap, front, ctl, k
    sysm.srch, sysm.chk, sysm.res, sysm.samp, sysm.out = srch, chk, res, samp, out
    return sysm


# -- the build --------------------------------------------------------------------------------------------

def generate(out: Path, designs) -> Path:
    """Everything before csynth under *out* (one bus width) for *designs*: every device's headers, bodies
    and tops, each message generated last at the widest set of widths any device needs."""
    from examples.aoa_detect import capture_build, check_build, ctl_build, search_build
    from examples.aoa_detect.schemas import (
        ArrivalJob,
        ArrivalResult,
        KindField,
        ReadStatusField,
        SlotHeader,
    )
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.hw.dataschema import DataList, DataSchemaStep

    ds = [DESIGNS[k] for k in designs]
    nb = ds[0].n_banks
    if any(d.n_banks != nb for d in ds):
        raise ValueError(f"one root a bank count: {designs}")
    out = Path(out)
    for pools in dict.fromkeys((d.n_search, d.n_check) for d in ds):
        ctl_build.generate(out, pools, C=C)
    for R in dict.fromkeys(d.R for d in ds):
        check_build.generate(nb, out, R, C=C)
    capture_build.generate(nb, list(dict.fromkeys((nb, d.catch_up, d.n_cred, d.R) for d in ds)), out, C=C)
    # the search units: the side whose engine word is the bus's first, so the other's headers carry the
    # union of the widths (each generation writes its own set)
    bw = capture_build.bus_bits(nb, C)
    ew = {16: 512, 8: 256}
    for A, R in sorted(dict.fromkeys((d.A, d.R) for d in ds), key=lambda p: ew[p[0]] != bw):
        search_build.generate(out, R, A, OPTS, nb, C)
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    for cls in (KindField, ReadStatusField, ArrivalJob, ArrivalResult, SlotHeader):
        dag.add(DataSchemaStep(cls, word_bw_supported=sorted({128, bw, 256, 512, 1024}), include_dir=INCLUDE_DIR,
                               framed=issubclass(cls, DataList)))
    res = dag.run(BuildConfig(root_dir=out, params={}), force=True)
    bad = [n for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"aoa dut v4 generate: {bad}")
    return out


@dataclass(kw_only=True)
class DutV4CodegenStep(BuildStep):
    """``codegen``: every device's headers, bodies and tops for the root's designs.  Never fresh."""

    description = "Generate every device's headers, bodies and tops (the v4 DUT)."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR), "src": Path(SRC_DIR)}
    designs: tuple = ()

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        out = generate(Path(config.root_dir), list(self.designs))
        return {"include": out / INCLUDE_DIR, "gen": out / GEN_DIR, "src": out / SRC_DIR}


def build_dag(designs, work_dir=WORK_DIR) -> tuple[BuildDag, dict]:
    """``codegen`` and each design's system steps (one bus width), prefixed by its top."""
    from waveflow.build.system_dag import add_system_steps

    dag = BuildDag()
    dag.add(DutV4CodegenStep(name="codegen", designs=tuple(designs)))
    prefixes = {}
    for k in designs:
        add_system_steps(dag, dut_system(k), work_dir=work_dir, top=top(k), prefix=f"{top(k)}_",
                         sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR), timeout=XSIM_TIMEOUT)
        prefixes[k] = f"{top(k)}_"
    return dag, prefixes


def run(designs) -> dict:
    """The system flow through ``compare`` for each of *designs*, in its own root, each step's wall time."""
    out = {}
    for k in designs:
        dag, prefixes = build_dag([k])
        t0 = time.time()
        res = dag.run(BuildConfig(root_dir=root(k), params={}), through=f"{prefixes[k]}compare")
        out[k] = {"ok": all(r.success for r in res.values()), "seconds": round(time.time() - t0, 1),
                  "failed": {n: (r.message or "")[-1500:] for n, r in res.items() if not r.success},
                  "steps": {n: round(getattr(r, "elapsed_seconds", 0) or 0, 1) for n, r in res.items()}}
        print(k, out[k]["ok"], out[k]["seconds"], "s", out[k]["failed"] or "", flush=True)
    return out


# -- the measures ------------------------------------------------------------------------------------------

def _stats(x) -> dict:
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        return {"median": None, "p90": None, "p99": None, "max": None, "n": 0}
    return {"median": float(np.median(x)), "p90": float(np.percentile(x, 90)),
            "p99": float(np.percentile(x, 99)), "max": float(x.max()), "n": len(x)}


def as_decisions(msgs):
    """Result messages as the golden's ``Decision`` records (``study.system_decisions``'s form)."""
    from examples.aoa_detect.golden import Decision
    from examples.aoa_detect.schemas import Kind

    g = golden()
    out = []
    for m in msgs:
        ell = int(m.ell)
        if int(m.kind) == Kind.ARRIVAL:
            out.append(Decision(int(m.channel), int(m.block), "arrival", ell, float(g.grid_phi[ell]),
                                float(g.grid_eps[ell]), g.gamma_hat(int(m.p), ell)))
        else:
            out.append(Decision(int(m.channel), int(m.block), "departure", ell))
    return out


def losses(decisions) -> dict:
    """The loss (the reference's detected emitters the system missed, any sector) and the stream-level loss."""
    from examples.aoa_detect.score import score_sectors, stream_loss

    blocks, truth, ref, ref_score, wcfg = workload()
    sc = score_sectors(decisions, truth, len(blocks), wcfg, golden().cfg)
    det = np.asarray(sc.emitter_detected, dtype=bool)
    return {"loss": float((ref & ~det).sum() / max(1, ref.sum())), "n_missed": int((ref & ~det).sum()),
            "n_ref": int(ref.sum()), "stream_loss": stream_loss(ref_score, sc)}


def results_of(words) -> list:
    return [ResultMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW) for w in words]


def counters_of(bursts, bw: int) -> dict:
    w = np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, bw // 64) for b in bursts])
    c = Counters().deserialize(w, word_bw=bw)
    return {"blocks": int(c.blocks), "notified": int(c.notified), "dropped": int(c.dropped)}


def device(k: int, rtl_keys, rtl_counters: dict) -> dict:
    """Design *k*'s device-level pysim (:func:`dut_system`, run): its controller's counts, its capture's, and
    whether its result messages (``compare``'s pysim trace) are the RTL's, as a set."""
    from waveflow.utils.burst_io import read_burst_bundle

    s = dut_system(k)
    s.run()
    keys = {(int(m.block), int(m.channel), int(m.kind))
            for m in results_of(list(read_burst_bundle(work_of(k) / "pysim_traces" / "res")))}
    cap = {a: int(s.kernel.counts[a]) for a in ("blocks", "notified", "dropped")}
    return {**{a: int(b) for a, b in s.ctl.ctl.counts.items()}, "capture": cap, "results": len(keys),
            "same_results_as_rtl": keys == set(rtl_keys), "only_rtl": len(set(rtl_keys) - keys),
            "only_device": len(keys - set(rtl_keys)), "same_counters_as_rtl": cap == rtl_counters}


def measure(k: int, xsim_seconds: float | None = None) -> dict:
    from examples.aoa_detect.schemas import Kind
    from examples.aoa_detect.study import system_decisions
    from waveflow.utils.burst_io import read_burst_bundle

    d = DESIGNS[k]
    v = work_of(k) / "xsi_run" / "vectors"
    msgs = results_of(list(read_burst_bundle(v / "res")))
    cyc = np.fromfile(v / "res" / "cycles.bin", dtype="<u8").astype(int)
    acc = np.fromfile(v / "samp_acc" / "cycles.bin", dtype="<u8").astype(int)
    nw = C * 256 // d.wpc
    last = acc.reshape(-1, nw)[:, -1]
    rtl_t = {(int(m.block), int(m.channel), int(m.kind)): int(c) - int(last[int(m.block)])
             for m, c in zip(msgs, cyc)}
    t0 = time.time()
    s = model(k)
    wall = time.time() - t0
    pys_t = {(int(m.block), int(m.channel), int(m.kind)): float(t - s.block_in[int(m.block)])
             for m, t in s.results}
    cnt = counters_of(list(read_burst_bundle(work_of(k) / "xsi_run" / "vectors" / "out")), s.cap.bank_bits)
    arr = int(Kind.ARRIVAL)
    n_cycles = SAMPLES_START + (N_BLOCKS + TAIL_BLOCKS) * BLOCK_CYCLES
    diff = [rtl_t[key] - pys_t[key] for key in pys_t if key in rtl_t]
    dev = device(k, rtl_t, cnt)
    agree = dev["same_results_as_rtl"] and dev["same_counters_as_rtl"]
    return {"design": k, "params": asdict(d),
            "rtl": {"search": _stats([t for key, t in rtl_t.items() if key[2] == arr]),
                    "all": _stats(list(rtl_t.values())), **losses(as_decisions(msgs)),
                    "dropped": cnt["dropped"], "notified": cnt["notified"], "results": len(msgs),
                    "late": dev["late"] if agree else None, "xsim_seconds": xsim_seconds,
                    "xsim_cycles_per_s": (n_cycles / xsim_seconds) if xsim_seconds else None},
            "pysim": {"search": _stats([t for key, t in pys_t.items() if key[2] == arr]),
                      "all": _stats(list(pys_t.values())), **losses(system_decisions(s)),
                      "dropped": int(s.cap.counts["dropped"]), "notified": int(s.cap.counts["notified"]),
                      "late": int(s.ctl.counts["late"]), "results": len(s.results), "seconds": round(wall, 1)},
            "device": dev,
            "same_results": sorted(rtl_t) == sorted(pys_t),
            "rtl_minus_pysim": _stats(diff) if diff else None,
            "abs_rtl_minus_pysim": _stats(np.abs(diff)) if diff else None}


def spearman(a, b) -> float:
    from examples.aoa_detect.dut_designs import spearman as _s

    return _s(a, b)


def report(designs, times: dict) -> dict:
    rows = [measure(k, times.get(k)) for k in designs]
    out = {"workload": {"name": WORKLOAD, "seed": SEED, "blocks": N_BLOCKS, "block_cycles": BLOCK_CYCLES,
                        "tail_blocks": TAIL_BLOCKS}, "search_unit": "fed",
           "tools": "Vitis HLS / Vivado / xsim 2025.1, xczu48dr at 4 ns", "designs": rows}
    for key, get in (("p99", lambda r, b: r[b]["search"]["p99"]), ("loss", lambda r, b: r[b]["loss"]),
                     ("stream_loss", lambda r, b: r[b]["stream_loss"])):
        a = [get(r, "rtl") for r in rows]
        b = [get(r, "pysim") for r in rows]
        out[f"order_by_{key}"] = {
            "rtl": [r["design"] for r in sorted(rows, key=lambda r: (get(r, "rtl") is None, get(r, "rtl") or 0))],
            "pysim": [r["design"] for r in sorted(rows, key=lambda r: (get(r, "pysim") is None, get(r, "pysim") or 0))],
            "spearman": spearman(a, b) if None not in a + b and len(rows) > 1 else None}
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    data.update(out)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--designs", nargs="*", type=int, default=list(DESIGNS))
    ap.add_argument("--times", type=Path, default=HERE / "logs",
                    help="the directory of the runs' step times, dut_v4_d<k>.json a design")
    a = ap.parse_args(argv)
    if a.what == "run":
        a.times.mkdir(parents=True, exist_ok=True)
        for k, r in run(a.designs).items():
            (a.times / f"dut_v4_d{k}.json").write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
        return
    times = {}
    for k in a.designs:
        f = a.times / f"dut_v4_d{k}.json"
        if f.exists():
            x = [v for n, v in json.loads(f.read_text())["steps"].items() if n.endswith("system_xsi")]
            if x:
                times[k] = x[0]
    out = report(a.designs, times)
    for r in out["designs"]:
        print(r["design"], "rtl", {k: r["rtl"][k] for k in ("loss", "stream_loss", "dropped")}, r["rtl"]["search"],
              "pysim", {k: r["pysim"][k] for k in ("loss", "stream_loss", "dropped", "late")}, r["pysim"]["search"])
    print({k: v for k, v in out.items() if k.startswith("order")})


if __name__ == "__main__":     # pragma: no cover
    main()
