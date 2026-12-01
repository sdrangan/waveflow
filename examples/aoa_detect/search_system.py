"""search_system.py -- the systolic unit's device in a system for its gates (``plans/aoa_devices_rtl.md``,
Part D, *Then the unit itself*).

As ``check_system.py`` for the vector unit: the DUT is the device (:class:`~examples.aoa_detect.search_unit.
SearchDevice`: the sequencer, its ``SystolicEngine`` and its ``MemRStream``, one HLS top), the ring's
memory (one full-rate BRAM window, ``FullRateMemoryMod``, timed from the platform's records) and a
``MemWStream`` that fills it, the two on AMD's crossbar; the testbench the writer's command and data
drivers, the job driver and the result sink.  The ring at one 512-bit bank.

A scenario is one fill and the jobs after it (:func:`scenario`):

* ``values<g>`` -- the csim gate's jobs (``search_csim.case``) for blocks ``8g .. 8g+7`` (the ring holds
  ``R`` = 8 slots, so the 20 blocks are three fills); ``edges`` -- its two saturating blocks;
* ``late`` -- two slots filled; a job alone (the time gate), then a job whose slot's header the writer
  overwrites during its read, then another of that slot, then one of the other: ``OK``, ``LATE``, ``LATE``,
  ``OK``.

What is checked (:func:`check`): every result, counted first, against ``AoaGolden.search``.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from examples.aoa_detect.check_system import (FILL_CYCLES_PER_WORD, FILL_MARGIN, FREQ, MSG_BW, POOL_ALONE_GAP,
                                              POOL_R, POOL_SCENARIOS, XBAR, _image, pool_blocks, pool_image)
from examples.aoa_detect.ring import RingLayout

#: Per job, a bound on its cycles for the run's length, by the engine's side (a search is about 2,000 at
#: 16 x 16 and 4,600 at 8 x 8).
JOB_BOUND = {16: 4000, 8: 8000}
#: ``late``: the second job starts this long after the first, and the header's overwrite is presented
#: this long after the second job -- its read is ~``chan_words`` long, its header read at its end.
LATE_GAP = 4000
OVERWRITE_AFTER = 100


@dataclass
class Scenario:
    """The fill (``(addr, words)`` runs, bus words), the jobs, the result each must give, the overwrites
    (``(cycle, addr, words)``), the job gaps, the first job's cycle."""

    name: str
    fill: list
    jobs: list
    want: list
    writes: list
    job_gaps: list
    start: int


def _start(fill) -> int:
    return int(FILL_CYCLES_PER_WORD * sum(len(w) for _a, w in fill)) + FILL_MARGIN


#: At C = 12, the channels the jobs read: every bank of 2 and of 4, and an offset within a bank (``ch / NB``)
#: other than 0 at both.
C12_CHANNELS = (11, 5, 4, 6)


def _scenario_c12(name: str, lay: RingLayout) -> Scenario:
    """``late12`` / ``values12``: C = 12's (the ring in ``lay``'s banks), on two blocks of ``dse.oracle``'s
    gated site (seed 11).  ``late12`` as ``late`` on :data:`C12_CHANNELS`; ``values12`` a job on each of
    the 12 channels of both slots, against ``AoaGolden.search``."""
    from examples.aoa_detect.dse.oracle import WORKLOADS
    from examples.aoa_detect.golden import AoaGolden
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, Kind, ReadStatus
    from examples.aoa_detect.workload import Workload, timing_workload

    gold = AoaGolden()
    (n0, re0, im0), (n1, re1, im1) = list(Workload(timing_workload(seed=11, **WORKLOADS["siteg"])).blocks(2))
    fill = _image(lay, {0: (n0, re0, im0), 1: (n1, re1, im1)})

    def ok(tx, re, im):
        p = gold.search(re, im)
        ell = int(np.argmax(p / gold.p_scale))
        return ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx, status=ReadStatus.OK, ell=ell, p=int(p[ell]))

    start = _start(fill)
    if name == "values12":
        jobs, want = [], []
        for slot, (n, re, im) in ((0, (n0, re0, im0)), (1, (n1, re1, im1))):
            for ch in range(lay.C):
                tx = len(jobs) + 1
                jobs.append(ArrivalJob(tx_id=tx, channel=ch, slot=slot, block=n))
                want.append(ok(tx, re[ch], im[ch]))
        return Scenario(name, fill, jobs, want, [], [0] * (len(jobs) - 1), start)
    a, b, c_, d = C12_CHANNELS
    jobs = [ArrivalJob(tx_id=1, channel=a, slot=1, block=n1),       # alone: the time
            ArrivalJob(tx_id=2, channel=b, slot=0, block=n0),       # overwritten mid-read
            ArrivalJob(tx_id=3, channel=c_, slot=0, block=n0),      # the slot, after
            ArrivalJob(tx_id=4, channel=d, slot=1, block=n1)]       # the other slot
    late = [ArrivalResult(kind=Kind.ARRIVAL, tx_id=t, status=ReadStatus.LATE, ell=0, p=0) for t in (2, 3)]
    want = [ok(1, re1[a], im1[a]), *late, ok(4, re1[d], im1[d])]
    _b, hdr = lay.bus_map()
    new = np.asarray(lay.header_word(n0 + lay.R), dtype=np.uint64).reshape(1, -1)
    # the overwrite after the second job's block read began: its read is chan_words long at this width
    when = start + LATE_GAP + OVERWRITE_AFTER * max(1, lay.chan_words // 256)
    return Scenario(name, fill, jobs, want, [(when, hdr // lay.word_bytes, new)], [LATE_GAP - 1, 200, 200],
                    start)


def _scenario_pool(name: str, lay) -> Scenario:
    """The search unit's pool scenarios (``check_system.POOL_SCENARIOS``): the same jobs as the check
    unit's, against ``AoaGolden.search``; never LATE."""
    from examples.aoa_detect.golden import AoaGolden
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, Kind, ReadStatus

    gold = AoaGolden()
    blocks = pool_blocks(lay)
    fill = pool_image(lay, blocks[2])
    if name == "values12p":
        pairs = [(k, ch) for k in (0, 1) for ch in range(lay.C)]
    else:
        pairs = [(i % 2, ch) for i, ch in enumerate(C12_CHANNELS)]
    jobs, want = [], []
    for k, ch in pairs:
        n, re, im = blocks[k]
        tx = len(jobs) + 1
        jobs.append(ArrivalJob(tx_id=tx, channel=ch, slot=ch + k * lay.C, block=n))
        p = gold.search(re[ch], im[ch])
        ell = int(np.argmax(p / gold.p_scale))
        want.append(ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx, status=ReadStatus.OK, ell=ell, p=int(p[ell])))
    gap = 0 if name == "values12p" else POOL_ALONE_GAP
    return Scenario(name, fill, jobs, want, [], [gap] * (len(jobs) - 1), _start(fill))


def scenario(name: str, lay: RingLayout | None = None) -> Scenario:
    from examples.aoa_detect.search_csim import case
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, Kind, ReadStatus
    from examples.aoa_detect.workload import Workload, WorkloadConfig
    from examples.aoa_detect.golden import AoaGolden

    if name in ("late12", "values12"):
        return _scenario_c12(name, lay)
    lay = RingLayout(n_banks=1)
    c = case()
    if name.startswith("values") or name == "edges":
        if name == "edges":   # the two saturating blocks (slots 0 and 1 of a fill of their own)
            sel = [i for i, j in enumerate(c.jobs) if int(j.block) >= 1000]
        else:
            g = int(name[len("values"):])
            first = lay.R * g
            sel = [i for i, j in enumerate(c.jobs)
                   if first <= int(j.block) < first + lay.R and c.header_blocks[i] == int(j.block)]
        if not sel:
            raise ValueError(f"{name}: no jobs")
        slots: dict = {}
        for i in sel:
            j, (re, im) = c.jobs[i], c.blocks[i]
            n = int(j.block)
            slots.setdefault(n, {})[int(j.channel)] = (re, im)
        image = {}
        for n, chans in slots.items():
            re = np.zeros((lay.C, lay.B, lay.n_rx), np.int64)
            im = np.zeros_like(re)
            for ch, (r, i_) in chans.items():
                re[ch], im[ch] = r, i_
            image[n % lay.R] = (n, re, im)
        fill = _image(lay, image)
        return Scenario(name, fill, [c.jobs[i] for i in sel], [c.want[i] for i in sel], [],
                        [0] * (len(sel) - 1), _start(fill))
    if name == "late":
        gold = AoaGolden()
        (n0, re0, im0), (n1, re1, im1) = list(Workload(WorkloadConfig(seed=11)).blocks(2))
        fill = _image(lay, {0: (n0, re0, im0), 1: (n1, re1, im1)})

        def ok(tx, re, im):
            p = gold.search(re, im)
            ell = int(np.argmax(p / gold.p_scale))
            return ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx, status=ReadStatus.OK, ell=ell, p=int(p[ell]))

        def late(tx):
            return ArrivalResult(kind=Kind.ARRIVAL, tx_id=tx, status=ReadStatus.LATE, ell=0, p=0)

        jobs = [ArrivalJob(tx_id=1, channel=3, slot=1, block=n1),       # alone: the time
                ArrivalJob(tx_id=2, channel=1, slot=0, block=n0),       # overwritten mid-read
                ArrivalJob(tx_id=3, channel=0, slot=0, block=n0),       # the slot, after
                ArrivalJob(tx_id=4, channel=2, slot=1, block=n1)]       # the other slot
        want = [ok(1, re1[3], im1[3]), late(2), late(3), ok(4, re1[2], im1[2])]
        start = _start(fill)
        _b, hdr = lay.bus_map()
        new = np.asarray(lay.header_word(n0 + lay.R), dtype=np.uint64).reshape(1, -1)
        when = start + LATE_GAP + OVERWRITE_AFTER
        return Scenario(name, fill, jobs, want, [(when, hdr // lay.word_bytes, new)],
                        [LATE_GAP - 1, 200, 200], start)
    raise ValueError(f"unknown scenario {name!r}")


def check(results: np.ndarray, sc: Scenario, where: str = "") -> None:
    """The result words against the scenario's: the count, then every field of every result."""
    from examples.aoa_detect.schemas import ArrivalResult

    if len(results) != len(sc.jobs):
        raise AssertionError(f"{where}{len(results)} results for {len(sc.jobs)} jobs")
    for i, (row, want) in enumerate(zip(results, sc.want)):
        r = ArrivalResult().deserialize(np.asarray(row, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
        got = (int(r.kind), int(r.tx_id), int(r.status), int(r.ell), int(r.p))
        exp = (int(want.kind), int(want.tx_id), int(want.status), int(want.ell), int(want.p))
        if got != exp:
            raise AssertionError(f"{where}result {i}: {got}, the golden's {exp}")


def _opt_suffix(opts) -> str:
    """``_o<OPT>``, the engine's scaling options' bits, or nothing."""
    from waveflow.linalg.systolic_engine import CORE_OPTIONS

    bits = sum(CORE_OPTIONS[o] for o in set(opts))
    return f"_o{bits}" if bits else ""


def search_system(name: str = "late", engine_pysim: str = "tasks", A: int = 16, opts=(), n_banks: int = 1,
                  C: int = 8):
    """The scenario *name*'s system (the module docstring), as ``HwSystem(sim, dut)``; at ``C = 12`` the ring
    in *n_banks* banks (``late12``, ``values12``)."""
    from waveflow.calib.fixtures.bram_window_contention import TimedSink
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.hw.mem_stream import MemWStream, MWCmd
    from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
    from waveflow.hw.memory import AddrUnit, FullRateMemoryMod
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver
    from waveflow.utils.burst_io import write_burst_bundle

    from examples.aoa_detect.search_unit import search_device
    from examples.aoa_detect.units import PLATFORM

    pool = name in POOL_SCENARIOS                 # the buffer pool's unit (C = 12)
    if pool:
        from examples.aoa_detect.ring import PoolLayout

        lay = PoolLayout(C=12, n_banks=int(n_banks), R=POOL_R, wpc=2)
        sc = _scenario_pool(name, lay)
    else:
        lay = RingLayout(n_banks=1) if int(C) == 8 else RingLayout(C=int(C), n_banks=int(n_banks), R=8, wpc=2)
        sc = scenario(name, lay)
    bw, kc, wb = lay.bank_bits, lay.bank_bits // 64, lay.word_bytes
    sim = Simulation()
    clk = Clock(freq=FREQ)
    dev = search_device(POOL_R if pool else 8, A, opts, n_banks, C, "pool" if pool else "ring")(
        name="srch", sim=sim, clk=clk, layout=lay, engine_pysim=engine_pysim)
    _b, hdr = lay.bus_map()
    span = 1 << (hdr + lay.header_bytes - 1).bit_length()
    ring = FullRateMemoryMod(name="ring", sim=sim, word_size=bw, inline=False, nwords_tot=span // wb,
                             clk=clk, addr_unit=AddrUnit.byte, calib_dir=PLATFORM)
    ring.window_timing = True
    ring.alloc(span // wb)
    wr = MemWStream(name="wr", sim=sim, mem_dwidth=bw, clk=clk)
    writers = [wr] + ([MemWStream(name="ow", sim=sim, mem_dwidth=bw, clk=clk)] if sc.writes else [])
    xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=1 + len(writers),
                           nports_slave=1, bitwidth=bw, **XBAR)
    xbar.bind("master_0", dev.m_mem)
    for i, w in enumerate(writers):
        xbar.bind(f"master_{i + 1}", w.m_mem)
    xbar.bind("slave_0", ring.s_mm)
    assign_address_ranges([ring.s_mm], [(0, span)])

    def link(nm, master, slave, bits):
        i = StreamIF(name=nm, sim=sim, clk=clk, bitwidth=bits)
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)

    cmds = [MWCmd(addr=a, len=len(w)) for a, w in sc.fill]
    data = [w for _a, w in sc.fill]
    wcmd = StreamDriver(name="wcmd", sim=sim, bitwidth=bw, in_bundle="vectors/wcmd")
    wdat = StreamDriver(name="wdat", sim=sim, bitwidth=bw, in_bundle="vectors/wdat")
    link("wcmd_if", wcmd.stream_ep, wr.s_cmd, bw)
    link("wdat_if", wdat.stream_ep, wr.s_in, bw)
    if sc.writes:
        (when, _a, _w), = sc.writes
        owcmd = StreamDriver(name="owcmd", sim=sim, bitwidth=bw, in_bundle="vectors/owcmd",
                             start_gap_cycles=int(when))
        owdat = StreamDriver(name="owdat", sim=sim, bitwidth=bw, in_bundle="vectors/owdat")
        link("owcmd_if", owcmd.stream_ep, writers[1].s_cmd, bw)
        link("owdat_if", owdat.stream_ep, writers[1].s_in, bw)
    job = StreamDriver(name="job", sim=sim, bitwidth=MSG_BW, in_bundle="vectors/job", has_tlast=True,
                       start_gap_cycles=sc.start, burst_gaps=list(sc.job_gaps),
                       accept_bundle="vectors/job_acc")
    res = TimedSink(name="res", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/res", has_tlast=True,
                    queue_size=64)
    link("job_if", job.stream_ep, dev.s_job, MSG_BW)
    link("res_if", dev.m_res, res.stream_ep, MSG_BW)
    dut = DutTop.of("srch1b" + ("" if A == 16 else f"_a{A}") + _opt_suffix(opts) + ("_pool" if pool else ""), sim,
                    comps=[dev, *writers, ring], ifs=[xbar])

    def inputs(root) -> None:
        v = Path(root) / "vectors"
        write_burst_bundle([np.asarray(c.serialize(word_bw=bw), dtype=np.uint64).reshape(-1, kc)
                            for c in cmds], v / "wcmd", word_chunks=kc)
        write_burst_bundle([np.asarray(w, dtype=np.uint64).reshape(-1, kc) for w in data], v / "wdat",
                           word_chunks=kc)
        write_burst_bundle([np.asarray(j.serialize(word_bw=MSG_BW), dtype=np.uint64).reshape(-1, 2)
                            for j in sc.jobs], v / "job", word_chunks=2)
        if sc.writes:
            write_burst_bundle([np.asarray(MWCmd(addr=a, len=len(w)).serialize(word_bw=bw),
                                           dtype=np.uint64).reshape(-1, kc) for _t, a, w in sc.writes],
                               v / "owcmd", word_chunks=kc)
            write_burst_bundle([np.asarray(w, dtype=np.uint64).reshape(-1, kc) for _t, _a, w in sc.writes],
                               v / "owdat", word_chunks=kc)

    def words(sink):
        return (np.concatenate([np.asarray(w, dtype=np.uint64).reshape(-1, 2) for w in sink.words])
                if sink.words else np.zeros((0, 2), dtype=np.uint64))

    def check_run(sysm):
        check(words(res), sc, where="pysim: ")
        return sysm

    n_cycles = sc.start + len(sc.jobs) * JOB_BOUND[A] + sum(sc.job_gaps) + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=check_run,
                    fresh=lambda: search_system(name, engine_pysim, A, opts, n_banks, C))
    sysm.clk, sysm.data_width, sysm.sc, sysm.layout = clk, bw, sc, lay
    sysm.device, sysm.ring, sysm.writers, sysm.job, sysm.res = dev, ring, writers, job, res
    return sysm


def pysim_job_cycles(sysm) -> list[tuple[int, int]]:
    """Per job in pysim (*sysm* run): ``(taken, its result's arrival)`` in cycles."""
    period = 1.0 / FREQ
    log, arr = sysm.device.log, sysm.res.arrivals
    if len(log) != len(arr) or len(arr) != len(sysm.sc.jobs):
        raise RuntimeError(f"pysim: {len(log)} jobs logged, {len(arr)} results, {len(sysm.sc.jobs)} jobs")
    return [(round(t0 / period), round(t / period)) for (_tx, t0, _tr, _te), (t, _w) in zip(log, arr)]


def rtl_job_cycles(work, sysm) -> list[tuple[int, int]]:
    """Per job at RTL: ``(the cycle its word was accepted, its result's cycle)``."""
    run = Path(work) / "xsi_run" / "vectors"
    acc = np.fromfile(run / "job_acc" / "cycles.bin", dtype=np.uint64).astype(int)
    res = np.fromfile(run / "res" / "cycles.bin", dtype=np.uint64).astype(int)
    if len(acc) != len(sysm.sc.jobs) or len(res) != len(sysm.sc.jobs):
        raise RuntimeError(f"RTL: {len(acc)} jobs accepted, {len(res)} results, {len(sysm.sc.jobs)} jobs")
    return list(zip(acc.tolist(), res.tolist()))
