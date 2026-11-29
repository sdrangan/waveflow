"""dut_system.py -- the whole DUT at RTL against pysim (``plans/aoa_devices_rtl.md``, Part E).

The design to build (``results.md``): the front end (the capture kernel with its ring windows, header
window and register bank behind one slave adaptor; one 512-bit bank; catch-up; ``R`` = 8, 16 credits),
the controller's device (the controller, two pools' dispatchers and arbiters), two vector units' devices
and two systolic units' -- as stand-ins (``search_standin.py``: the real unit's reads, the golden's
result at its modelled time) -- on one crossbar, with a ``MemWStream`` the testbench writes the
thresholds through once, and a ``MemRStream`` that reads the capture's counters back over the bus after
the run.  The testbench: the samples (a burst a block, paced), the thresholds, the result messages with
their cycles, and the counters read back.  No host thread (``arch.md``, *The testbench*)::

    samp -> [ front end ] --notif/state-- [ controller + pools ] --jobs/results-- srch0 srch1 chk0 chk1
                 ^ the crossbar: wr (thresholds), srch*, chk* (their readers) <- the front end's views
                                                     m_result -> res

Scenarios (:func:`scenario`): ``scripted`` -- 24 blocks of ``Workload(WorkloadConfig(seed=5))`` at
20,000 cycles, every job answered within its block (the result messages the golden's decisions) -- and
``rate`` -- 200 blocks of ``timing_workload(seed=1)`` at 2,083 cycles.  The pysim model the RTL is held
to is ``AoaSystem(front="shared", n_banks=1, catch_up=True, n_search=2, n_check=2, A=16, lanes=16)``
(:func:`model`); the system's own pysim, word for word, is ``compare``'s.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from examples.aoa_detect.capture import MSG_BW, CInt16, capture_kernel, sample_burst
from examples.aoa_detect.schemas import Counters, ResultMsg, Thresholds
from waveflow.hw.arrayutils import write_array

FREQ = 250e6
#: The crossbar at 250 MHz (``bram_window_contention.XBAR_SETTINGS``), as ``AoaSystem``'s.
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
#: The capture <-> controller links and the units' (``AoaSystem``'s).
CTL_LINK_DEPTH = 64
UNIT_LINK_DEPTH = 4
#: The thresholds go in before the first block: the samples start this many cycles in.
SAMPLES_START = 400


@dataclass(frozen=True)
class Scenario:
    name: str
    blocks: list          # (block, re, im)
    block_cycles: int
    table: str            # the stand-ins' table type


@lru_cache(maxsize=None)
def scenario(name: str) -> Scenario:
    from examples.aoa_detect.workload import Workload, WorkloadConfig, timing_workload

    if name == "scripted":
        return Scenario(name, list(Workload(WorkloadConfig(seed=5)).blocks(24)), 20000, "aoa_tab_scripted")
    if name == "rate":
        return Scenario(name, list(Workload(timing_workload(seed=1)).blocks(200)), 2083, "aoa_tab_rate")
    raise ValueError(f"unknown scenario {name!r}")


SCENARIOS = ("scripted", "rate")

#: The designs of the composition's ranking (``plans/aoa_devices_rtl.md``, Part E): ``(ring banks,
#: systolic units, vector units, catch-up)``.  1 is the recommended design; 2 without catch-up; 3 four
#: 128-bit banks behind the one front; 4 a pool of one each (overloaded); 5 four systolic units (room).
DESIGNS = {1: (1, 2, 2, True), 2: (1, 2, 2, False), 3: (4, 2, 2, True), 4: (1, 1, 1, True),
           5: (1, 4, 2, True), 6: (1, 2, 1, True)}
#: The ring's slots by design (8 unless named): 6, the design-space study's point, has 4.
RING_SLOTS = {6: 4}
#: The systolic units by design: the stand-in (``search_standin.py``), unless named ``"real"`` -- the unit
#: on the fed engine (``search_unit.py``: one ``SystolicEngine``, 16 x 16, 512-bit words, ``GRAM``, ``Kmax``
#: 256, and its sequencer), which reads the ring at one 512-bit bank.
SEARCH_UNITS = {6: "real"}


def slots(design: int) -> int:
    return RING_SLOTS.get(design, 8)


def real_unit(design: int) -> bool:
    return SEARCH_UNITS.get(design, "standin") == "real"


def top(name: str, design: int = 1) -> str:
    """The system's top: ``aoa_dut_<scenario>`` for design 1, ``aoa_dut_<scenario>_d<k>`` for the others."""
    return f"aoa_dut_{name}" if design == 1 else f"aoa_dut_{name}_d{design}"


def thresholds(golden=None) -> Thresholds:
    """The detector's thresholds, as ``AoaSystem.thresholds``."""
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    g = golden or AoaGolden(GoldenConfig())
    return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))


def model(name: str, design: int = 1):
    """``AoaSystem`` on the scenario, run: the pysim model of the design (its decision times)."""
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.search_standin import A, LANES
    from examples.aoa_detect.system import AoaSystem

    sc = scenario(name)
    nb, ns, nc, cu = DESIGNS[design]
    s = AoaSystem(golden=AoaGolden(GoldenConfig()), n_search=ns, n_check=nc, A=A, lanes=LANES, n_banks=nb,
                  catch_up=cu, front="shared", R=slots(design),
                  engine="fed" if real_unit(design) else "analytic")
    s.run(sc.blocks, block_cycles=sc.block_cycles)
    return s


def dut_system(name: str = "scripted", n_cycles: int | None = None, design: int = 1):
    """The scenario *name*'s whole DUT and testbench (the module docstring) for *design* (:data:`DESIGNS`),
    as ``HwSystem(sim, dut)``."""
    from examples.aoa_detect.controller import controller_device
    from examples.aoa_detect.search_standin import standin_device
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

    sc = scenario(name)
    sim = Simulation()
    clk = Clock(freq=FREQ)
    nb, ns, nc, cu = DESIGNS[design]
    R = slots(design)
    k = capture_kernel(nb, cu, 16, R=R)(name="cap", sim=sim, clk=clk)
    bw, kc = k.bank_bits, k.bank_bits // 64
    front = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=bw, prefix="cap_")
    for v in front.views.values():                    # the windows timed from their records
        if hasattr(v, "b_port"):
            v.calib_dir = PLATFORM
    ctl = controller_device(ns, nc)(name="ctl", sim=sim, clk=clk, platform_dir=PLATFORM)
    if real_unit(design):
        from examples.aoa_detect.search_unit import search_device

        if nb != 1:
            raise ValueError(f"design {design}: the real systolic unit reads one 512-bit bank")
        srch = [search_device(R)(name=f"srch{u}", sim=sim, clk=clk) for u in range(ns)]
    else:
        srch = [standin_device(sc.table, nb)(name=f"srch{u}", sim=sim, clk=clk) for u in range(ns)]
    chk = [check_device(nb, R)(name=f"chk{u}", sim=sim, clk=clk) for u in range(nc)]
    wr = MemWStream(name="wr", sim=sim, mem_dwidth=bw, clk=clk)
    rd = MemRStream(name="rd", sim=sim, mem_dwidth=bw, clk=clk)
    masters = [wr.m_mem, rd.m_mem, *(d.m_mem for d in srch), *(d.m_mem for d in chk)]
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

    link("notif_if", k.m_notif, ctl.s_notif, MSG_BW, CTL_LINK_DEPTH)
    link("state_if", ctl.m_state, k.s_state, MSG_BW, CTL_LINK_DEPTH)
    for u, d in enumerate(srch):
        link(f"ajob{u}_if", getattr(ctl, f"m_ajob{u}"), d.s_job, MSG_BW, UNIT_LINK_DEPTH)
        link(f"ares{u}_if", d.m_res, getattr(ctl, f"s_ares{u}"), MSG_BW, UNIT_LINK_DEPTH)
    for u, d in enumerate(chk):
        link(f"djob{u}_if", getattr(ctl, f"m_djob{u}"), d.s_job, MSG_BW, UNIT_LINK_DEPTH)
        link(f"dres{u}_if", d.m_res, getattr(ctl, f"s_dres{u}"), MSG_BW, UNIT_LINK_DEPTH)
    nw = k.C * k.B
    samp = StreamDriver(name="samp", sim=sim, bitwidth=512, in_bundle="vectors/samp", has_tlast=True,
                        start_gap_cycles=SAMPLES_START, burst_gap_cycles=max(sc.block_cycles - nw, 0),
                        accept_bundle="vectors/samp_acc")
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    res = TimedSink(name="res", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/res", has_tlast=True,
                    queue_size=64)
    if name == "rate":
        # Under contention pysim's front and the AMD crossbar serve concurrent readers in different
        # orders, so two results close together can leave the arbiter the other way round: the same
        # result messages, not always in the same order.  pysim cannot match the order by
        # construction; the example checks the set, and each one's time (test_aoa_dut_xsi.py).
        res.recording_check = "example"
    link("samp_if", samp.stream_ep, k.s_samp, 512)
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    link("res_if", ctl.m_result, res.stream_ep, MSG_BW, 64)
    if n_cycles is None:
        n_cycles = SAMPLES_START + (len(sc.blocks) + 6) * sc.block_cycles
    read_at = int(n_cycles) - 1000                    # the counters, after the last block's end
    rcmd = StreamDriver(name="rcmd", sim=sim, bitwidth=bw, in_bundle="vectors/rcmd", start_gap_cycles=read_at)
    out = TimedSink(name="out", sim=sim, bitwidth=bw, out_bundle="vectors/out", queue_size=64)
    link("rcmd_if", rcmd.stream_ep, rd.s_cmd, bw)
    link("out_if", rd.m_out, out.stream_ep, bw)
    dut = DutTop.of("aoa_dut", sim, comps=[front, ctl, *srch, *chk, wr, rd], ifs=[xbar])
    regs = front.layout["regs"]
    bpw = bw // 8
    ncfg = Thresholds.nwords_per_inst(bw)
    wcmds = [MWCmd(addr=regs.base // bpw, len=ncfg), MWCmd(addr=regs.commit_addr // bpw, len=1)]
    wdata = [np.asarray(thresholds().serialize(word_bw=bw), dtype=np.uint64).reshape(ncfg, -1),
             np.ones((1, kc), dtype=np.uint64)]

    def rows(msg, w):
        return np.asarray(msg.serialize(word_bw=w), dtype=np.uint64).reshape(-1, max(1, w // 64))

    def inputs(root) -> None:
        v = Path(root) / "vectors"
        write_burst_bundle([np.asarray(write_array(sample_burst(re, im), elem_type=CInt16, word_bw=512),
                                       dtype=np.uint64).reshape(-1, 8) for _n, re, im in sc.blocks],
                           v / "samp", word_chunks=8)
        write_burst_bundle([rows(c, bw) for c in wcmds], v / "wcmd", word_chunks=kc)
        write_burst_bundle(wdata, v / "wdat", word_chunks=kc)
        nstat = Counters.nwords_per_inst(bw)
        write_burst_bundle([rows(MRCmd(addr=regs.status_addr // bpw, len=nstat), bw)], v / "rcmd",
                           word_chunks=kc)

    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs,
                    fresh=lambda: dut_system(name, n_cycles, design))
    sysm.clk, sysm.sc, sysm.kernel, sysm.front, sysm.ctl = clk, sc, k, front, ctl
    sysm.design = design
    sysm.srch, sysm.chk, sysm.res, sysm.samp, sysm.out = srch, chk, res, samp, out
    return sysm


def results_of(words: list) -> list:
    """The result messages of a recording (a word each), through their schema."""
    return [ResultMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
            for w in words]


def counters_of(bursts: list, bw: int = 512) -> dict:
    """The capture's counters, read back (the reader's one burst at the bus width *bw*), through their
    schema."""
    w = np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, bw // 64) for b in bursts])
    c = Counters().deserialize(w, word_bw=bw)
    return {"blocks": int(c.blocks), "notified": int(c.notified), "dropped": int(c.dropped)}


def decision_times(msgs, res_cycles, samp_acc, sysm) -> dict:
    """Each result message's decision time at RTL, by ``(block, channel, kind)``: its arrival cycle
    less its block's (the block's last sample word accepted)."""
    nw = sysm.kernel.C * sysm.kernel.B
    last = np.asarray(samp_acc, dtype=np.int64).reshape(-1, nw)[:, -1]
    return {(int(m.block), int(m.channel), int(m.kind)): int(c) - int(last[int(m.block)])
            for m, c in zip(msgs, res_cycles)}


def decisions(msgs) -> list[tuple]:
    """``(block, channel, "arrival" | "departure", ell)`` per result message (``AoaSystem.decisions``)."""
    from examples.aoa_detect.schemas import Kind

    return [(int(m.block), int(m.channel), "arrival" if int(m.kind) == Kind.ARRIVAL else "departure",
             int(m.ell)) for m in msgs]


__all__ = ["DESIGNS", "FREQ", "RING_SLOTS", "SCENARIOS", "SEARCH_UNITS", "top", "Scenario", "counters_of",
           "decision_times", "decisions", "dut_system", "model", "real_unit", "results_of", "scenario", "slots",
           "thresholds"]
