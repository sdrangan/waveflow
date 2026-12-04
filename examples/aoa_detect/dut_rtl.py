"""dut_rtl.py -- the whole DUT of one design at RTL against pysim, the ring's or the buffer pool's
(``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole DUT*).

A design (``dse.space.Design``, two sample words a cycle) on a workload (``dse.oracle``'s, a seed, a length,
the RTL's pacing of 2,083 cycles a block, 20 blocks of tail) is a :class:`DutRun`; each run builds in a root of
its own (``rtl_dut/<name>/``), so designs build and run side by side.  The DUT is Part D's
(``dut_v4.dut_system``) with the store a parameter: the capture's top (the ring's or the pool's, with or
without catch-up), the search and check units (``store="pool"``: each job's slot a buffer, no header read),
the controller with its pools (its ``n_cred`` the capture's credits, or the pool's ``layout.held``, as
``system.AoaSystem``), one crossbar, a writer for the thresholds and a reader for the counters.  The pysim it
is held to is the study's (``AoaSystem``, ``oracle.system_kw(d, "pysim")``) at the RTL's pacing.

Timing probes on the nets between the devices give the RTL's job log: each notification as the controller
takes it, each unit's result as the controller takes it (pools of one: the controller's own ports), each
state message the controller sends.  Each RTL job is paired with pysim's in order -- the counts and the
decisions, word for word, are what make that pairing hold.

    python -m examples.aoa_detect.dut_rtl run --design pool                # the two gated pool designs
    python -m examples.aoa_detect.dut_rtl run --design six --which 0 1     # the study's six (step 3)
    python -m examples.aoa_detect.dut_rtl report --design six              # -> logs/dut_rtl_<name>.json
    python -m examples.aoa_detect.dut_rtl run --design l075 --which 0 --rerun-xsim --log-suffix _alone   # xsim alone
    python -m examples.aoa_detect.dut_rtl report --design l075 --record dut_rtl_l075.json --side-by-side 5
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
from examples.aoa_detect.schemas import Counters, Kind, ResultMsg, Thresholds
from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR
from waveflow.hw.arrayutils import write_array

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
C = 12
FREQ = 250e6
OPTS = ()                          # the search unit's engine: the RTL array, its default at Pmax 1
                                   # (plans/systolic_core_v2.md; v4's no_store, retired, was ("no_store",))
SAMPLES_START = 400                # the thresholds go in before the first block
CTL_LINK_DEPTH, POOL_LINK_DEPTH, STRAIGHT_LINK_DEPTH = 64, 4, 64
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
SRC_DIR, WORK_DIR = "src", "xsi_work"
XSIM_TIMEOUT = 8 * 3600
#: The workloads whose runs were named before the workload entered the name: the default (load 0.25) and full
#: load.  Any other workload is named in the run's name (``siteg_load0.75`` -> ``_l075``), so a design's runs
#: on two workloads build in two roots and are recorded and gated apart.
_UNNAMED_WL = ("siteg_load0.25", "siteg")


@dataclass(frozen=True)
class DutRun:
    """A design on a workload, at the RTL's pacing."""

    design: Design
    workload: str = "siteg_load0.25"
    seed: int = 1
    n_blocks: int = 200
    tail_blocks: int = 20
    block_cycles: int = 2083

    @property
    def name(self) -> str:
        d = self.design
        return (f"{d.store}{'cu' if d.catch_up else ''}_{d.n_banks}b_a{d.A}_{d.n_search}s{d.n_check}c_r{d.R}"
                + ("" if d.store == "pool" else f"_c{d.n_cred}") + f"_s{self.seed}_b{self.n_blocks}"
                + ("" if self.workload in _UNNAMED_WL
                   else "_" + self.workload.replace("siteg_load", "l").replace(".", "")))

    @property
    def top(self) -> str:
        return f"dut_{self.name}"

    @property
    def root(self) -> Path:
        return HERE / "rtl_dut" / self.name

    @property
    def work(self) -> Path:
        """The system flow's workspace (with probes, its name ends ``_probes``)."""
        return self.root / WORK_DIR / f"{self.top}_{self.top}_probes"

    @property
    def n_cycles(self) -> int:
        return SAMPLES_START + (self.n_blocks + self.tail_blocks) * self.block_cycles


#: The pool's whole DUT, gated (``plans/aoa_buffer_pool.md``): R = 2, 2 x 512, 16 x 16, one search and one
#: check unit, with and without catch-up, on 200 blocks of the gated site at load 0.25, seed 1.
POOL_RUNS = tuple(DutRun(Design(n_banks=2, A=16, n_search=1, n_check=1, R=2, n_cred=16, catch_up=cu, wpc=2,
                                store="pool")) for cu in (False, True))


def _six(store: str, catch_up: bool, R: int, n_banks: int = 2) -> DutRun:
    return DutRun(Design(n_banks=n_banks, A=16, n_search=1, n_check=1, R=R, n_cred=16, catch_up=catch_up, wpc=2,
                         store=store), workload="siteg", n_blocks=1000)


#: The study's step 3 (``plans/aoa_buffer_pool.md``, *At RTL: the six designs*): 16 x 16, one search and one
#: check unit, two words a cycle, on 1,000 blocks of the site at full load (``siteg``), seed 1 -- (1) the
#: pool with catch-up at R = 2, (2) the same on 4 banks (the front's two pool steps), (3) the ring with
#: catch-up at R = 4 and (4) at R = 8 (16 credits), (5) the pool and (6) the ring at R = 4 without catch-up.
SIX_RUNS = (_six("pool", True, 2), _six("pool", True, 2, n_banks=4), _six("ring", True, 4), _six("ring", True, 8),
            _six("pool", False, 2), _six("ring", False, 4))
#: (7) the front's fast end: the pool with catch-up at R = 2 with two search units (a pool of several: its
#: dispatch traced, :func:`unit_jobs`).
SEVEN_RUNS = (DutRun(Design(n_banks=2, A=16, n_search=2, n_check=1, R=2, n_cred=16, catch_up=True, wpc=2,
                            store="pool"), workload="siteg", n_blocks=1000),)


@cache
def _workload(wl: str, seed: int, n_blocks: int):
    """``(blocks, truth, ref, (block truth, the golden's per-block presence), wcfg)`` (``dse.oracle``)."""
    from examples.aoa_detect.dse import oracle
    from examples.aoa_detect.workload import timing_workload

    blocks, truth, ref = oracle.workload(seed, n_blocks, wl)
    return (list(blocks), truth, ref, oracle._ref_blocks[(seed, n_blocks, wl)],
            timing_workload(seed=seed, **oracle.WORKLOADS[wl]))


def workload(run: DutRun):
    return _workload(run.workload, run.seed, run.n_blocks)


def golden(run: DutRun):
    from examples.aoa_detect.dse.oracle import golden_kw
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    return AoaGolden(GoldenConfig(C=C, **golden_kw(run.workload)))


def thresholds(run: DutRun) -> Thresholds:
    import math

    g = golden(run)
    return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))


def model(run: DutRun):
    """The study's pysim of the run's design (``AoaSystem``, ``oracle.system_kw(d, "pysim")``) on its
    workload, at the RTL's pacing, run."""
    from examples.aoa_detect.dse.oracle import system_kw
    from examples.aoa_detect.system import AoaSystem

    s = AoaSystem(golden=golden(run), **system_kw(run.design, "pysim"))
    s.run(workload(run)[0], block_cycles=run.block_cycles, tail_blocks=run.tail_blocks)
    return s


def dut_system(run: DutRun):
    """The run's whole DUT and testbench (Part D's, ``dut_v4.dut_system``, the store a parameter), as
    ``HwSystem(sim, dut)``."""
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

    d = run.design
    blocks = workload(run)[0]
    sim = Simulation()
    clk = Clock(freq=FREQ)
    nb, R = d.n_banks, d.R
    cap = capture_kernel(nb, d.catch_up, d.n_cred, R=R, C=C, store=d.store, **gating(C))(name="cap", sim=sim,
                                                                                            clk=clk)
    bw, kc = cap.bank_bits, cap.bank_bits // 64
    front = build_mm_device(cap, sim=sim, clk=clk, mem_dwidth=bw, prefix="cap_")
    for v in front.views.values():                    # the windows timed from their records
        if hasattr(v, "b_port"):
            v.calib_dir = PLATFORM
    n_out = cap.layout.held if d.store == "pool" else d.n_cred     # outstanding at most (system.AoaSystem)
    ctl = controller_device(d.n_search, d.n_check, C)(name="ctl", sim=sim, clk=clk, platform_dir=PLATFORM,
                                                      n_cred=n_out)
    srch = [search_device(R, d.A, OPTS, nb, C, d.store)(name=f"srch{u}", sim=sim, clk=clk)
            for u in range(d.n_search)]
    chk = [check_device(nb, R, C, d.store)(name=f"chk{u}", sim=sim, clk=clk) for u in range(d.n_check)]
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
                        start_gap_cycles=SAMPLES_START, burst_gap_cycles=max(run.block_cycles - nw, 0),
                        accept_bundle="vectors/samp_acc")
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    res = TimedSink(name="res", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/res", has_tlast=True, queue_size=64)
    # Under contention pysim's front and the AMD crossbar may serve concurrent readers in different orders
    # (Part D): the result sink's order is checked here, as a set and each one's cycle.
    res.recording_check = "example"
    link("samp_if", samp.stream_ep, cap.s_samp, sw)
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    link("res_if", ctl.m_result, res.stream_ep, MSG_BW, 64)
    read_at = run.n_cycles - 1000                     # the counters, after the last block's end
    rcmd = StreamDriver(name="rcmd", sim=sim, bitwidth=bw, in_bundle="vectors/rcmd", start_gap_cycles=read_at)
    out = TimedSink(name="out", sim=sim, bitwidth=bw, out_bundle="vectors/out", queue_size=64)
    link("rcmd_if", rcmd.stream_ep, rd.s_cmd, bw)
    link("out_if", rd.m_out, out.stream_ep, bw)
    dut = DutTop.of(run.top, sim, comps=[front, ctl, *srch, *chk, wr, rd], ifs=[xbar])
    regs = front.layout["regs"]
    bpw = bw // 8
    ncfg = Thresholds.nwords_per_inst(bw)
    wcmds = [MWCmd(addr=regs.base // bpw, len=ncfg), MWCmd(addr=regs.commit_addr // bpw, len=1)]
    wdata = [np.asarray(thresholds(run).serialize(word_bw=bw), dtype=np.uint64).reshape(ncfg, -1),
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

    sysm = HwSystem(sim, dut, n_cycles=int(run.n_cycles), inputs=inputs, fresh=lambda: dut_system(run))
    sysm.clk, sysm.kernel, sysm.front, sysm.ctl, sysm.run_spec = clk, cap, front, ctl, run
    sysm.srch, sysm.chk, sysm.res, sysm.samp, sysm.out = srch, chk, res, samp, out
    return sysm


def probes(sysm) -> dict:
    """The job log's timing probes, on the nets between the devices (``system_top.beat``): each notification
    the controller takes, each unit's result it takes (its pool's input: a pool of one is its own port),
    each state message it sends, each job it sends."""
    from waveflow.build.system_top import beat

    ctl, d = sysm.ctl, sysm.run_spec.design
    p = {"notif": beat(ctl.s_notif), "state": beat(ctl.m_state)}
    for tag, n in (("a", d.n_search), ("d", d.n_check)):
        for u in range(n):
            p[f"{tag}job{u}"] = beat(getattr(ctl, f"m_{tag}job{u}"))
            p[f"{tag}res{u}"] = beat(getattr(ctl, f"s_{tag}res{u}"))
    return p


# -- the build ---------------------------------------------------------------------------------------------

def generate(out: Path, run: DutRun) -> Path:
    """Everything before csynth under *out* for *run*'s design: every device's headers, bodies and tops."""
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

    d = run.design
    out = Path(out)
    ctl_build.generate(out, (d.n_search, d.n_check), C=C)
    check_build.generate(d.n_banks, out, d.R, C=C, store=d.store)
    capture_build.generate(d.n_banks, [(d.n_banks, d.catch_up, d.n_cred, d.R, d.store)], out, C=C)
    search_build.generate(out, d.R, d.A, OPTS, d.n_banks, C, d.store)
    bw = capture_build.bus_bits(d.n_banks, C)
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    for cls in (KindField, ReadStatusField, ArrivalJob, ArrivalResult, SlotHeader):
        dag.add(DataSchemaStep(cls, word_bw_supported=sorted({128, bw, 256, 512, 1024}), include_dir=INCLUDE_DIR,
                               framed=issubclass(cls, DataList)))
    res = dag.run(BuildConfig(root_dir=out, params={}), force=True)
    bad = [n for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"aoa dut generate: {bad}")
    return out


@dataclass(kw_only=True)
class DutCodegenStep(BuildStep):
    """``codegen``: every device's headers, bodies and tops for the run's design.  Never fresh."""

    description = "Generate every device's headers, bodies and tops (the whole DUT)."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR), "src": Path(SRC_DIR)}
    run_spec: Any = None

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        out = generate(Path(config.root_dir), self.run_spec)
        return {"include": out / INCLUDE_DIR, "gen": out / GEN_DIR, "src": out / SRC_DIR}


def build_dag(run: DutRun, work_dir=WORK_DIR) -> tuple[BuildDag, str]:
    """``codegen`` and the run's system steps (with the job log's probes): ``(dag, prefix)``.  Run it with
    ``root_dir=run.root``."""
    from waveflow.build.system_dag import add_system_steps

    dag = BuildDag()
    dag.add(DutCodegenStep(name="codegen", run_spec=run))
    sysm = dut_system(run)
    add_system_steps(dag, sysm, work_dir=work_dir, top=run.top, prefix=f"{run.top}_",
                     sources=(INCLUDE_DIR, GEN_DIR, SRC_DIR), timeout=XSIM_TIMEOUT, probes=probes(sysm))
    return dag, f"{run.top}_"


def run_flow(run: DutRun, rerun_xsim: bool = False, log_suffix: str = "") -> dict:
    """The run's system flow through ``compare``, its steps' wall times (``logs/dut_rtl_<name><log_suffix>_run.json``).
    *rerun_xsim*: the system simulation run again although fresh (to time it alone, say), and ``compare`` after it."""
    dag, p = build_dag(run)
    t0 = time.time()
    res = dag.run(BuildConfig(root_dir=run.root, params={}), through=f"{p}compare",
                  force=[f"{p}system_xsi"] if rerun_xsim else False)
    out = {"ok": all(r.success for r in res.values()), "seconds": round(time.time() - t0, 1),
           "failed": {n: (r.message or "")[-1500:] for n, r in res.items() if not r.success},
           "steps": {n: round(getattr(r, "elapsed_seconds", 0) or 0, 1) for n, r in res.items()}}
    LOGS.mkdir(exist_ok=True)
    (LOGS / f"dut_rtl_{run.name}{log_suffix}_run.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


# -- the measures ------------------------------------------------------------------------------------------

def probe_beats(work: Path) -> dict[str, np.ndarray]:
    """Each probe's beat cycles at RTL, from the run's output (``PROBE <name> <start>+<length> ...``)."""
    out = json.loads((Path(work) / "report.json").read_text(encoding="utf-8"))["output"]
    beats = {}
    for ln in out.splitlines():
        if ln.startswith("PROBE "):
            parts = ln.split()
            cyc = []
            for r in parts[2:]:
                s, n = (int(v) for v in r.split("+"))
                cyc.extend(range(s, s + n))
            beats[parts[1]] = np.asarray(cyc, dtype=np.int64)
    return beats


def _bursts(work: Path, name: str):
    from waveflow.utils.burst_io import read_burst_bundle

    return list(read_burst_bundle(Path(work) / "xsi_run" / "vectors" / name))


def _cycles(work: Path, name: str) -> np.ndarray:
    return np.fromfile(Path(work) / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(np.int64)


def results_of(words) -> list:
    return [ResultMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW) for w in words]


def as_decisions(run: DutRun, msgs):
    """Result messages as the golden's ``Decision`` records (``study.system_decisions``' form)."""
    from examples.aoa_detect.golden import Decision

    g = golden(run)
    out = []
    for m in msgs:
        ell = int(m.ell)
        if int(m.kind) == Kind.ARRIVAL:
            out.append(Decision(int(m.channel), int(m.block), "arrival", ell, float(g.grid_phi[ell]),
                                float(g.grid_eps[ell]), g.gamma_hat(int(m.p), ell)))
        else:
            out.append(Decision(int(m.channel), int(m.block), "departure", ell))
    return out


def unit_jobs(b: dict, tag: str, n: int) -> list[tuple[int, int, int | None]]:
    """A pool's jobs at RTL in the order the controller sent them: ``(unit, cycle the unit took the job,
    cycle its result left the unit)``.  The probes sit on the nets between the controller's device and each
    unit (a pool of one: the controller's own ports; a pool of several: its dispatch's outputs and its
    arbiter's inputs).  The dispatch is first in, first out over the controller's jobs (in notification
    order), so the k-th job sent across the pool is the k-th notification of its kind; a unit holds one job
    at a time (one credit), so its i-th job is answered by its i-th result."""
    sends = sorted((int(t), u) for u in range(n) for t in b.get(f"{tag}job{u}", ()))
    res = {u: [int(t) for t in b.get(f"{tag}res{u}", ())] for u in range(n)}
    return [(u, t, res[u].pop(0) if res[u] else None) for t, u in sends]


def rtl_job_log(run: DutRun, work: Path, s) -> list:
    """The RTL's job log in the controller's form (``[kind, stream, block, cycle notified, cycle answered,
    late]``): each RTL notification and its unit's result (:func:`unit_jobs`), from the probes, paired in
    order with pysim's job (*s*, the model, run) for its kind, stream and block.  ``cycle answered`` is the
    controller's take of the result for a pool of one, the result leaving its unit for a pool of several (the
    arbiter is inside the controller's device).  Raises if the counts differ (no pairing then)."""
    b = probe_beats(work)
    d = run.design
    jobs = s.ctl.job_log
    if len(b.get("notif", ())) != len(jobs):
        raise AssertionError(f"RTL {len(b.get('notif', ()))} notifications, pysim {len(jobs)}")
    units = {int(Kind.ARRIVAL): unit_jobs(b, "a", d.n_search), int(Kind.DEPARTURE): unit_jobs(b, "d", d.n_check)}
    out = []
    for rec, t_n in zip(jobs, b["notif"]):
        kind = int(rec[0])
        _u, _t_j, t_a = units[kind].pop(0) if units[kind] else (None, None, None)
        out.append([kind, int(rec[1]), int(rec[2]), int(t_n), t_a, bool(rec[5])])
    return out


def rtl_commits(work: Path, job_log: list) -> list:
    """*job_log* (the RTL's) with each answer at the cycle the controller **sent its state message** -- the
    commit, where pysim's controller stamps its job log (after its message cycles) -- rather than at its take
    of the result: the controller answers its results in the order it takes them, one state message each,
    so the state messages pair with the answered jobs by their takes' order."""
    beats = [int(t) for t in probe_beats(work).get("state", ())]
    order = sorted((i for i, r in enumerate(job_log) if r[4] is not None), key=lambda i: job_log[i][4])
    out = [list(r) for r in job_log]
    for i, t in zip(order, beats):
        out[i][4] = t
    return out


def pysim_units(s, kind: str) -> dict[int, tuple[int, float, float]]:
    """pysim's units' own logs (``units._Unit.log``) by the job's ``tx_id``: ``(unit, cycle taken, cycle
    its result was sent)``."""
    f = float(s.clk.freq) if hasattr(s, "clk") else FREQ
    return {int(tx): (u, t0 * f, t1 * f) for u, unit in enumerate(s.units[kind])
            for tx, t0, _tr, t1 in unit.log}


def block_metric(run: DutRun, decisions, job_log, block_in: dict, end_cycles: float) -> dict:
    """The per-block metric (``plans/aoa_buffer_pool.md``; ``dse.oracle._run``'s): against the golden's own
    per-block answers -- the miss and false-alarm rates and the block delay (from the job log's commits) --
    and against the truth."""
    from examples.aoa_detect.score import (
        block_answers,
        score_blocks,
        stream_commit_cycles,
    )

    _blocks, _truth, _ref, ((tp, th, ta), gp), wcfg = workload(run)
    ans = block_answers(decisions, run.n_blocks, wcfg)
    cm = stream_commit_cycles(job_log, block_in, end_cycles, wcfg.C, run.n_blocks)
    return {"golden": score_blocks(ans, gp, commit=cm).summary(),
            "truth": score_blocks(ans, tp, th, ta, commit=cm).summary()}


def job_classes(job_log, msg_cycles: float, result_extra: float, n_units: dict | None = None) -> list[str]:
    """Each pysim job's situation, for reading its residual: ``"queued"`` when as many jobs of its kind as
    its pool has units (*n_units* by kind, 1 by default) were taken before it and answered after it was
    taken (it waited for a unit), ``"overlap"`` when another job was in flight beside it on another unit
    (its read could meet another reader's on the front), both, or ``"alone"``; ``"late"`` for a late read.
    At the controller's takes (its stamps less its own cycles)."""
    inf = float("inf")
    span = [(int(r[0]), float(r[3]) - msg_cycles,
             inf if r[4] is None else float(r[4]) - msg_cycles - result_extra) for r in job_log]
    out = []
    for i, ((k, t0, t1), rec) in enumerate(zip(span, job_log)):
        if rec[5]:
            out.append("late")
            continue
        n = (n_units or {}).get(k, 1)
        ahead = sum(1 for kk, _a0, a1 in span[:i] if kk == k and a1 > t0)
        queued = ahead >= n
        overlap = (n > 1 and ahead > 0) or any(kk != k and a0 < t1 and a1 > t0 for kk, a0, a1 in span)
        out.append("queued+overlap" if queued and overlap else "queued" if queued else
                   "overlap" if overlap else "alone")
    return out


def measure(run: DutRun) -> dict:
    """RTL against pysim (the study's model at the RTL's pacing): the counts, each notification's and
    answer's cycle from its block's last word, the decisions, the counters, the per-block metric."""
    from examples.aoa_detect.dut_v4 import counters_of
    from examples.aoa_detect.study import system_decisions

    work = run.work
    s = model(run)
    d = run.design
    nw = C * 256 // d.wpc
    acc = _cycles(work, "samp_acc").reshape(-1, nw)
    last = acc[:, -1]                                  # each block's last word, RTL
    rtl_in = {n: float(last[n]) for n in range(len(last))}
    jl_rtl = rtl_job_log(run, work, s)
    jl_pys = s.ctl.job_log
    rel = lambda t, n, bi: None if t is None else float(t) - bi[n]
    # pysim's controller stamps a notification msg_cycles after it takes it, a result msg_cycles +
    # result_extra after; the probes give the take: compared at the take
    mc, rx = float(s.ctl.msg_cycles), float(s.ctl.result_extra)
    d_notif = [round(rel(a[3], a[2], rtl_in) - (rel(p[3], p[2], s.block_in) - mc), 3)
               for a, p in zip(jl_rtl, jl_pys)]
    d_ans = [None if a[4] is None or p[4] is None
             else round(rel(a[4], a[2], rtl_in) - (rel(p[4], p[2], s.block_in) - mc - rx), 3)
             for a, p in zip(jl_rtl, jl_pys)]
    # A pool of several: each answer where its result leaves its unit, in both backends (pysim's units' own
    # logs, by the job's tx_id -- the notification's index), and which unit took each job in each.
    b = probe_beats(work)
    pools = {int(Kind.ARRIVAL): ("a", "search", d.n_search), int(Kind.DEPARTURE): ("d", "check", d.n_check)}
    rtl_u = {k: unit_jobs(b, tag, n) for k, (tag, _nm, n) in pools.items()}
    pys_u = {k: pysim_units(s, nm) for k, (_tag, nm, n) in pools.items() if n > 1}
    units_of = []                                      # each job: (RTL's unit, pysim's unit)
    for i, a in enumerate(jl_rtl):
        k = int(a[0])
        u_r, _t_j, t_r = rtl_u[k].pop(0) if rtl_u[k] else (None, None, None)
        if k not in pys_u:
            units_of.append((u_r, 0))
            continue
        u_p, _t0, t1 = pys_u[k].get(i, (None, None, None))
        units_of.append((u_r, u_p))
        d_ans[i] = (None if t_r is None or t1 is None
                    else round((float(t_r) - rtl_in[a[2]]) - (float(t1) - s.block_in[a[2]]), 3))
    msgs = results_of(_bursts(work, "res"))
    cyc = _cycles(work, "res")
    key = lambda m: (int(m.block), int(m.channel), int(m.kind))
    rtl_res = {key(m): float(c) - rtl_in[int(m.block)] for m, c in zip(msgs, cyc)}
    pys_res = {key(m): float(t) - s.block_in[int(m.block)] for m, t in s.results}
    d_res = [rtl_res[k] - pys_res[k] for k in pys_res if k in rtl_res]
    cnt = counters_of(_bursts(work, "out"), s.cap.bank_bits)
    end = float(s.cap.decide.end_cycles)
    # the block delay from each answer's commit in both: the RTL's state message, pysim's stamp
    blk_rtl = block_metric(run, as_decisions(run, msgs), rtl_commits(work, jl_rtl), rtl_in, end)
    blk_pys = block_metric(run, system_decisions(s), jl_pys, s.block_in, end)
    q = lambda x: {"min": float(min(x)), "max": float(max(x)), "mean": round(float(np.mean(x)), 3),
                   "exact": int(sum(1 for v in x if abs(v) < 0.5)), "n": len(x)} if x else None
    cls = job_classes(jl_pys, mc, rx, {int(Kind.ARRIVAL): d.n_search, int(Kind.DEPARTURE): d.n_check})
    by_class: dict[str, dict[int, int]] = {}
    for a, c, da in zip(jl_rtl, cls, d_ans):
        if da is None:
            continue
        h = by_class.setdefault(f"{'search' if int(a[0]) == Kind.ARRIVAL else 'check'}/{c}", {})
        h[round(da)] = h.get(round(da), 0) + 1
    for g in (blk_rtl["golden"], blk_pys["golden"]):
        g["error"] = g["miss_rate"] + g["fa_rate"]
    runlog = LOGS / f"dut_rtl_{run.name}_run.json"
    xsim_s = (json.loads(runlog.read_text(encoding="utf-8"))["steps"].get(f"{run.top}_system_xsi")
              if runlog.exists() else None)
    return {
        "run": {**asdict(run), "design": asdict(d), "name": run.name},
        "counts": {
            "rtl": {"notifications": len(b.get("notif", ())), "state": len(b.get("state", ())),
                    **{f"{nm}_{w}": sum(len(b.get(f"{tag}{w[:3]}{u}", ())) for u in range(n))
                       for tag, nm, n in pools.values() for w in ("jobs", "results")},
                    "decisions": len(msgs), **cnt},
            "pysim": {"notifications": len(jl_pys), "answered": sum(1 for r in jl_pys if r[4] is not None),
                      "search_jobs": int(s.ctl.counts["searches"]), "check_jobs": int(s.ctl.counts["checks"]),
                      "decisions": len(s.results), **{k: int(v) for k, v in s.cap.counts.items()},
                      "late": int(s.ctl.counts["late"])}},
        "same_decisions": sorted(rtl_res) == sorted(pys_res),
        "notif_rtl_minus_pysim": q(d_notif),
        "answer_rtl_minus_pysim": q([v for v in d_ans if v is not None]),
        "decision_rtl_minus_pysim": q(d_res),
        #: each job: (kind, stream, block, notification RTL - pysim, answer RTL - pysim), at the controller's take
        "jobs": [[int(a[0]), int(a[1]), int(a[2]), dn, da] for a, dn, da in zip(jl_rtl, d_notif, d_ans)],
        #: each job's class (:func:`job_classes`), in the job log's order, and the answers' residuals by class
        "classes": cls,
        "by_class": {k: dict(sorted(v.items())) for k, v in sorted(by_class.items())},
        #: each job's unit, RTL and pysim (a pool of one: 0 and 0), and how many differ
        "units": [list(u) for u in units_of],
        "units_differ": sum(1 for u_r, u_p in units_of if u_r != u_p),
        "block": {"rtl": blk_rtl, "pysim": blk_pys},
        #: the xsim run's wall time (s), from the run's log, and its cycles
        "xsim": {"seconds": xsim_s, "cycles": run.n_cycles},
        "last": {"notif": int(b["notif"][-1]) if len(b.get("notif", ())) else None,
                 "out": int(_cycles(work, "out")[-1])},
        "end_cycles": end,
        "tools": "Vitis HLS / Vivado / xsim 2025.1, xczu48dr at 4 ns",
    }


def report(runs) -> list:
    out = []
    for run in runs:
        m = measure(run)
        LOGS.mkdir(exist_ok=True)
        (LOGS / f"dut_rtl_{run.name}.json").write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8")
        out.append(m)
    return out


#: Model v8 at RTL (``plans/aoa_buffer_pool.md``, *Model v8 at RTL*): the paper's ring with catch-up at R = 4 again
#: (the ring's catch-up end of block by R), and the replay's optimum at 65% and 80% -- the pool with catch-up at
#: R = 1 with two search units.
V8_RUNS = (SIX_RUNS[2], DutRun(Design(n_banks=2, A=16, n_search=2, n_check=1, R=1, n_cred=16, catch_up=True, wpc=2,
                                      store="pool"), workload="siteg", n_blocks=1000))
#: The paper's designs on the systolic core v2 (``plans/aoa_buffer_pool.md``, *The study on the systolic core
#: v2*): the pool with catch-up at R = 2, the ring with catch-up at R = 4, and the pool with two search units.
CORE_V2_RUNS = (SIX_RUNS[0], SIX_RUNS[2], SEVEN_RUNS[0])


def _l075(store: str, catch_up: bool, R: int, n_search: int = 1, n_cred: int = 16) -> DutRun:
    return DutRun(Design(n_banks=2, A=16, n_search=n_search, n_check=1, R=R, n_cred=n_cred, catch_up=catch_up, wpc=2,
                         store=store), workload="siteg_load0.75", n_blocks=1000)


#: The study at load 0.75 (``plans/aoa_buffer_pool.md``, *At RTL at load 0.75*; ``dse.scan.STUDY_WL``), 1,000
#: blocks of ``siteg_load0.75``, seed 1: (1) the pool with catch-up at R = 2 and (2) the ring with catch-up at R =
#: 4, 16 credits (the paper's two), (3) the pool with catch-up at R = 2 with two search units, (4) the same pool
#: without catch-up (the front's fast end, the replay's optimum at 65% and 80%), (5) the ring without catch-up at
#: R = 4, 4 credits, two search units (the front's fastest step).
L075_RUNS = (_l075("pool", True, 2), _l075("ring", True, 4), _l075("pool", True, 2, n_search=2),
             _l075("pool", False, 2, n_search=2), _l075("ring", False, 4, n_search=2, n_cred=4))
RUN_SETS = {"pool": POOL_RUNS, "six": SIX_RUNS, "seven": SEVEN_RUNS, "v8": V8_RUNS, "core_v2": CORE_V2_RUNS,
            "l075": L075_RUNS}


def record(runs, path: Path, ms: list, side_by_side: int | None = None) -> None:
    """Each run's measure (*ms*, :func:`report`'s) and its flow's steps (``logs/dut_rtl_<name>_run.json``; a
    timing of the system simulation alone, ``..._alone_run.json``, beside it) into *path*, an entry a run by
    name; the entries of other runs kept.  *side_by_side*: how many flows ran at once on the machine."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for run, m in zip(runs, ms):
        e = dict(m)
        for key, sfx in (("flow", ""), ("flow_xsim_alone", "_alone")):
            f = LOGS / f"dut_rtl_{run.name}{sfx}_run.json"
            if f.exists():
                e[key] = json.loads(f.read_text(encoding="utf-8"))
        if side_by_side is not None:
            e["flow"]["side_by_side"] = side_by_side
        elif "flow" in data.get(run.name, {}) and "side_by_side" in data[run.name]["flow"]:
            e["flow"]["side_by_side"] = data[run.name]["flow"]["side_by_side"]
        data[run.name] = e
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "report"))
    ap.add_argument("--design", choices=sorted(RUN_SETS), default="pool")
    ap.add_argument("--which", nargs="*", type=int, default=None, help="indices into the set")
    ap.add_argument("--rerun-xsim", action="store_true",
                    help="run: the system simulation again although fresh (its timing alone: with --log-suffix _alone)")
    ap.add_argument("--log-suffix", default="", help="run: the run log's name suffix (logs/dut_rtl_<name><sfx>_run.json)")
    ap.add_argument("--record", default=None, metavar="FILE",
                    help="report: also write each run's measure and its flow's steps into FILE (e.g. dut_rtl_l075.json)")
    ap.add_argument("--side-by-side", type=int, default=None, help="report --record: how many flows ran at once")
    a = ap.parse_args(argv)
    runs = RUN_SETS[a.design]
    runs = [runs[i] for i in a.which] if a.which is not None else list(runs)
    if a.what == "run":
        for run in runs:
            r = run_flow(run, rerun_xsim=a.rerun_xsim, log_suffix=a.log_suffix)
            print(run.name, r["ok"], r["seconds"], "s", r["failed"] or "", flush=True)
        return
    ms = report(runs)
    for m in ms:
        print(json.dumps({k: m[k] for k in ("counts", "same_decisions", "notif_rtl_minus_pysim",
                                            "answer_rtl_minus_pysim", "decision_rtl_minus_pysim")}))
        print(json.dumps(m["block"]))
    if a.record:
        record(runs, HERE / a.record, ms, a.side_by_side)


if __name__ == "__main__":     # pragma: no cover
    main()
