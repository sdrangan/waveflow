"""check_system.py -- the vector unit's device in a system for its gates (``plans/aoa_devices_rtl.md``,
Part B).

The DUT: the device (:func:`~examples.aoa_detect.units.check_device`: the unit and its ``MemRStream``,
one HLS top), the ring's memory (one full-rate BRAM window, ``FullRateMemoryMod``, timed from the
platform's records, spanning the front end's views -- the banks at ``b * bank_bytes``, the header
memory at ``n_banks * bank_bytes``, as ``RingLayout.bus_map`` and the front end's ``layout_of`` place
them) and a ``MemWStream`` that fills it, the two on AMD's crossbar.  The testbench: the writer's
command and data drivers, the job driver, the result sink::

    wcmd, wdat -> wr (MemWStream) --+
                                     +--> the crossbar --> ring (the memory)
    job -> s_job [ the device ] ----+
          m_res -> res

A scenario is one fill and the jobs after it (:func:`scenario`):

* ``values<g>`` -- the csim gate's jobs (``check_csim.case``) for blocks ``8g .. 8g+7``: the ring holds
  ``R`` = 8 slots, so the 20 blocks are three fills, one run each;
* ``late`` -- two slots filled; a job alone (the time gate), then a job whose slot's header the writer
  overwrites during its read (the capture beginning block ``n + R``), then another of that slot, then
  one of the other: ``OK``, ``LATE``, ``LATE``, ``OK``.

What is checked (:func:`check`): every result, counted first, against the golden's.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from examples.aoa_detect.ring import RingLayout

#: The clock (``xczu48dr`` at 4 ns).
FREQ = 250e6
#: The pysim crossbar at 250 MHz (``bram_window_contention.XBAR_SETTINGS``, measured at 128 bits).
XBAR = {"latency_init": 2.0, "latency_travel": 2.0, "latency_read_return": 1.0}
MSG_BW = 128
#: Cycles from the run's start to the first job, per word filled, and this much more: pysim's writes
#: over the crossbar into the window take ~2 cycles a word at 512 bits (4,098 words by cycle ~8,170),
#: the RTL's ~1.2 (by ~4,930, xsim 2025.1) -- the margin covers the slower.
FILL_CYCLES_PER_WORD = 2.5
FILL_MARGIN = 2000
#: Per job, a bound on its cycles (a read alone is about ``chan_words + 50``) for the run's length.
JOB_BOUND = {1: 400, 4: 1400}
#: ``late``: the second job starts this long after the first, and the header's overwrite is presented
#: this long after the second job -- its read is ~``chan_words`` long, its header read at its end.
LATE_GAP = 1500
OVERWRITE_AFTER = 100


@dataclass
class Scenario:
    """The fill (``(addr, words)`` runs of the ring's image, bus words), the jobs, what each must give,
    the overwrites (``(cycle, addr, words)``: a second writer's, its command presented at that cycle of
    the run), the job gaps, the first job's cycle."""

    name: str
    fill: list
    jobs: list
    want: list                  # (status, pb) per job
    writes: list
    job_gaps: list
    start: int


def _image(lay: RingLayout, slots: dict) -> list[tuple[int, np.ndarray]]:
    """The fill of *slots* (``slot -> (block, re, im)``, ``re`` / ``im`` of ``(C, B, n_rx)``): the
    banks' runs, then the header memory's, as ``(bus word, words)``."""
    kc = lay.bank_bits // 64
    bases, hdr = lay.bus_map()
    wb = lay.word_bytes
    n = max(slots) + 1
    runs = []
    for b in range(lay.n_banks):
        img = np.zeros((n * lay.slot_words, kc), dtype=np.uint64)
        for s, (_blk, re, im) in slots.items():
            for j in range(lay.C):
                if lay.bank_of(j) != b:
                    continue
                a = lay.chan_addr(s, j)
                img[a:a + lay.chan_words] = np.asarray(lay.block_words(re[j], im[j]),
                                                       dtype=np.uint64).reshape(-1, kc)
        runs.append((bases[b] // wb, img))
    h = np.zeros((n, kc), dtype=np.uint64)
    for s, (blk, _re, _im) in slots.items():
        h[lay.header_addr(s)] = np.asarray(lay.header_word(blk), dtype=np.uint64).reshape(-1)
    runs.append((hdr // wb, h))
    return runs


#: At C = 12, the channels the jobs read: every bank of 2 and of 4, an offset within a bank other than 0.
C12_CHANNELS = (11, 5, 4, 6)


def _scenario_c12(name: str, lay: RingLayout) -> Scenario:
    """``late12`` / ``values12``: C = 12's (the ring in ``lay``'s banks), on two blocks of ``dse.oracle``'s
    gated site (seed 11).  ``late12`` as ``late`` on :data:`C12_CHANNELS`; ``values12`` a job on each of
    the 12 channels of both slots (a direction each), against ``AoaGolden.depart_stat``."""
    from examples.aoa_detect.dse.oracle import WORKLOADS
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.schemas import DepartureJob, ReadStatus
    from examples.aoa_detect.workload import Workload, timing_workload

    g = AoaGolden(GoldenConfig())
    (n0, re0, im0), (n1, re1, im1) = list(Workload(timing_workload(seed=11, **WORKLOADS["siteg"])).blocks(2))
    fill = _image(lay, {0: (n0, re0, im0), 1: (n1, re1, im1)})
    start = _start(fill)
    if name == "values12":
        jobs, want = [], []
        for slot, (n, re, im) in ((0, (n0, re0, im0)), (1, (n1, re1, im1))):
            for ch in range(lay.C):
                tx, ell = len(jobs) + 1, (37 * len(jobs) + 5) % g.cfg.L
                jobs.append(DepartureJob(tx_id=tx, channel=ch, slot=slot, block=n, ell=ell))
                want.append((ReadStatus.OK, int(g.depart_stat(re[ch], im[ch], ell))))
        return Scenario(name, fill, jobs, want, [], [0] * (len(jobs) - 1), start)
    a, b, c_, d = C12_CHANNELS
    jobs = [DepartureJob(tx_id=1, channel=a, slot=1, block=n1, ell=7),       # alone: the time
            DepartureJob(tx_id=2, channel=b, slot=0, block=n0, ell=3),       # overwritten mid-read
            DepartureJob(tx_id=3, channel=c_, slot=0, block=n0, ell=5),      # the slot, after
            DepartureJob(tx_id=4, channel=d, slot=1, block=n1, ell=9)]       # the other slot
    want = [(ReadStatus.OK, int(g.depart_stat(re1[a], im1[a], 7))), (ReadStatus.LATE, 0),
            (ReadStatus.LATE, 0), (ReadStatus.OK, int(g.depart_stat(re1[d], im1[d], 9)))]
    _b, hdr = lay.bus_map()
    new = np.asarray(lay.header_word(n0 + lay.R), dtype=np.uint64).reshape(1, -1)
    when = start + LATE_GAP + OVERWRITE_AFTER * max(1, lay.chan_words // 256)
    return Scenario(name, fill, jobs, want, [(when, hdr // lay.word_bytes, new)], [LATE_GAP - 1, 200, 200],
                    start)


#: The buffer pool's scenarios (``plans/aoa_buffer_pool.md``, *At RTL: the pool's whole DUT*): the units on
#: ``PoolLayout(C=12, R=POOL_R)``, reading each job's block by buffer and no header.  ``alone12p``: a job on
#: each of :data:`C12_CHANNELS`, each alone (its time to the ring's ``late12`` first job's); ``values12p``: a
#: job on each of the 12 channels in both its buffers, back to back.
POOL_SCENARIOS = ("alone12p", "values12p")
POOL_R = 2
#: ``alone12p``'s gap between jobs, cycles: longer than any job, so each runs alone.
POOL_ALONE_GAP = 10_000


def pool_blocks(lay):
    """Two blocks of ``dse.oracle``'s gated site (seed 11, as ``late12``): ``((n0, re0, im0), (n1, re1, im1),
    bufs)``, channel ``j``'s first block in its own buffer ``j`` and its second in ``C + j`` (the same bank:
    ``C`` is a multiple of the banks) -- ``bufs`` ``{buffer: (channel, re, im)}``."""
    from examples.aoa_detect.dse.oracle import WORKLOADS
    from examples.aoa_detect.workload import Workload, timing_workload

    (n0, re0, im0), (n1, re1, im1) = list(Workload(timing_workload(seed=11, **WORKLOADS["siteg"])).blocks(2))
    bufs = {}
    for j in range(lay.C):
        bufs[j] = (j, re0[j], im0[j])
        bufs[lay.C + j] = (j, re1[j], im1[j])
    return (n0, re0, im0), (n1, re1, im1), bufs


def pool_image(lay, bufs: dict) -> list[tuple[int, np.ndarray]]:
    """The fill of the pool's buffers *bufs* (``{buffer: (channel, re, im)}``, ``re`` / ``im`` of ``(B, n_rx)``):
    each bank's run from its first buffer to its last used, as ``(bus word, words)``.  No header."""
    kc = lay.bank_bits // 64
    bases, _hdr = lay.bus_map()
    wb = lay.word_bytes
    runs = []
    for b in range(lay.n_banks):
        mine = {g: v for g, v in bufs.items() if g % lay.n_banks == b}
        if not mine:
            continue
        img = np.zeros(((max(mine) // lay.n_banks + 1) * lay.chan_words, kc), dtype=np.uint64)
        for g, (ch, re, im) in mine.items():
            a = lay.chan_addr(g, ch)
            img[a:a + lay.chan_words] = np.asarray(lay.block_words(re, im), dtype=np.uint64).reshape(-1, kc)
        runs.append((bases[b] // wb, img))
    return runs


def _scenario_pool(name: str, lay) -> Scenario:
    """The check unit's pool scenarios (:data:`POOL_SCENARIOS`), against ``AoaGolden.depart_stat``."""
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.schemas import DepartureJob, ReadStatus

    g = AoaGolden(GoldenConfig())
    blocks = pool_blocks(lay)
    fill = pool_image(lay, blocks[2])
    if name == "values12p":
        pairs = [(k, ch) for k in (0, 1) for ch in range(lay.C)]
    else:
        pairs = [(i % 2, ch) for i, ch in enumerate(C12_CHANNELS)]
    jobs, want = [], []
    for k, ch in pairs:
        n, re, im = blocks[k]
        tx, ell = len(jobs) + 1, (37 * len(jobs) + 5) % g.cfg.L
        jobs.append(DepartureJob(tx_id=tx, channel=ch, slot=ch + k * lay.C, block=n, ell=ell))
        want.append((ReadStatus.OK, int(g.depart_stat(re[ch], im[ch], ell))))
    gap = 0 if name == "values12p" else POOL_ALONE_GAP
    return Scenario(name, fill, jobs, want, [], [gap] * (len(jobs) - 1), _start(fill))


def scenario(name: str, n_banks: int = 1, C: int = 8) -> Scenario:
    from examples.aoa_detect.check_csim import case
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig
    from examples.aoa_detect.schemas import DepartureJob, ReadStatus
    from examples.aoa_detect.workload import Workload, WorkloadConfig

    if name in ("late12", "values12"):
        return _scenario_c12(name, RingLayout(C=int(C), n_banks=n_banks, R=8, wpc=2))
    lay = RingLayout(n_banks=n_banks)
    nwords = lambda runs: sum(len(w) for _a, w in runs)          # noqa: E731
    if name.startswith("values"):
        g = int(name[len("values"):])
        blocks = {n: (re, im) for n, re, im in Workload(WorkloadConfig(seed=11)).blocks(20)}
        first = lay.R * g
        mine = [n for n in blocks if first <= n < first + lay.R]
        if not mine:
            raise ValueError(f"{name}: no blocks")
        fill = _image(lay, {n % lay.R: (n, *blocks[n]) for n in mine})
        c = case(n_banks)
        sel = [i for i, j in enumerate(c.jobs) if int(j.block) in mine and c.header_blocks[i] == int(j.block)]
        return Scenario(name, fill, [c.jobs[i] for i in sel], [c.want[i] for i in sel], [],
                        [0] * (len(sel) - 1), _start(fill))
    if name == "late":
        g = AoaGolden(GoldenConfig())
        (n0, re0, im0), (n1, re1, im1) = list(Workload(WorkloadConfig(seed=11)).blocks(2))
        fill = _image(lay, {0: (n0, re0, im0), 1: (n1, re1, im1)})
        jobs = [DepartureJob(tx_id=1, channel=3, slot=1, block=n1, ell=7),       # alone: the time
                DepartureJob(tx_id=2, channel=1, slot=0, block=n0, ell=3),       # overwritten mid-read
                DepartureJob(tx_id=3, channel=0, slot=0, block=n0, ell=5),       # the slot, after
                DepartureJob(tx_id=4, channel=2, slot=1, block=n1, ell=9)]       # the other slot
        want = [(ReadStatus.OK, int(g.depart_stat(re1[3], im1[3], 7))), (ReadStatus.LATE, 0),
                (ReadStatus.LATE, 0), (ReadStatus.OK, int(g.depart_stat(re1[2], im1[2], 9)))]
        start = _start(fill)
        _b, hdr = lay.bus_map()
        new = np.asarray(lay.header_word(n0 + lay.R), dtype=np.uint64).reshape(1, -1)
        # the overwrite: its own writer's command, OVERWRITE_AFTER into the second job's read (each
        # job is taken the cycle it is presented, the unit idle: its first at `start`, its second
        # LATE_GAP later) -- timed from the run's start, as RTL's and pysim's drivers both count it
        when = start + LATE_GAP + OVERWRITE_AFTER
        return Scenario(name, fill, jobs, want, [(when, hdr // lay.word_bytes, new)],
                        [LATE_GAP - 1, 200, 200], start)
    raise ValueError(f"unknown scenario {name!r}")


def _start(fill) -> int:
    return int(FILL_CYCLES_PER_WORD * sum(len(w) for _a, w in fill)) + FILL_MARGIN


def check(results: np.ndarray, sc: Scenario, where: str = "") -> None:
    """The result words against the scenario's: the count, then every field of every result."""
    from examples.aoa_detect.schemas import DepartureResult, Kind

    if len(results) != len(sc.jobs):
        raise AssertionError(f"{where}{len(results)} results for {len(sc.jobs)} jobs")
    for i, (row, jb, (st, pb)) in enumerate(zip(results, sc.jobs, sc.want)):
        r = DepartureResult().deserialize(np.asarray(row, dtype=np.uint64).reshape(1, -1), word_bw=128)
        got = (int(r.kind), int(r.tx_id), int(r.status), int(r.pb))
        want = (int(Kind.DEPARTURE), int(jb.tx_id), int(st), int(pb))
        if got != want:
            raise AssertionError(f"{where}result {i}: {got}, the golden's {want}")


def check_system(name: str = "values0", n_banks: int = 1, C: int = 8):
    """The scenario *name*'s system (the module docstring), as ``HwSystem(sim, dut)``; at ``C = 12`` the
    ring in *n_banks* banks, two words a cycle (``late12``, ``values12``)."""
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

    from examples.aoa_detect.units import PLATFORM, check_device

    pool = name in POOL_SCENARIOS                 # the buffer pool's unit (C = 12)
    if pool:
        from examples.aoa_detect.ring import PoolLayout

        lay = PoolLayout(C=12, n_banks=n_banks, R=POOL_R, wpc=2)
        sc = _scenario_pool(name, lay)
    else:
        sc = scenario(name, n_banks, C)
        lay = RingLayout(n_banks=n_banks) if int(C) == 8 else RingLayout(C=int(C), n_banks=n_banks, R=8, wpc=2)
    bw, kc, wb = lay.bank_bits, lay.bank_bits // 64, lay.word_bytes
    sim = Simulation()
    clk = Clock(freq=FREQ)
    if pool:
        dev = check_device(n_banks, POOL_R, 12, "pool")(name="chk", sim=sim, clk=clk)
    else:
        dev = check_device(n_banks, C=C)(name="chk", sim=sim, clk=clk)
    _b, hdr = lay.bus_map()
    span = 1 << (hdr + lay.header_bytes - 1).bit_length()          # the front end's span
    ring = FullRateMemoryMod(name="ring", sim=sim, word_size=bw, inline=False, nwords_tot=span // wb,
                             clk=clk, addr_unit=AddrUnit.byte, calib_dir=PLATFORM)
    ring.window_timing = True          # its RTL slot is the full-rate window: that window's record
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

    def link(nm, master, slave, bits, depth=None):
        i = StreamIF(name=nm, sim=sim, clk=clk, bitwidth=bits, **({} if depth is None else {"depth": depth}))
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)

    # The fill's writer: its runs back to back.  The overwrite's: one command at its cycle of the run
    # (a start gap counts from the run's start in both backends; a gap between bursts would count from
    # each command's taking, which an RTL port does early -- the first form of this gate overwrote
    # the header before the jobs began).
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
    dut = DutTop.of(("chk" if int(C) == 8 else f"chk_c{int(C)}_") + f"{n_banks}b" + ("_pool" if pool else ""), sim,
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

    bound = JOB_BOUND[n_banks] if int(C) == 8 else lay.chan_words + 400       # a read and its compute
    n_cycles = sc.start + len(sc.jobs) * bound + sum(sc.job_gaps) + 3000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=check_run,
                    fresh=lambda: check_system(name, n_banks, C))
    sysm.clk, sysm.data_width, sysm.sc, sysm.layout = clk, bw, sc, lay
    sysm.device, sysm.ring, sysm.writers, sysm.job, sysm.res = dev, ring, writers, job, res
    return sysm


def pysim_job_cycles(sysm) -> list[tuple[int, int]]:
    """Per job in pysim (*sysm* run): ``(taken, its result's arrival)`` in cycles -- the unit's log and
    the result sink's arrivals."""
    period = 1.0 / FREQ
    log = sysm.device.log
    arr = sysm.res.arrivals
    if len(log) != len(arr) or len(arr) != len(sysm.sc.jobs):
        raise RuntimeError(f"pysim: {len(log)} jobs logged, {len(arr)} results, {len(sysm.sc.jobs)} jobs")
    return [(round(t0 / period), round(t / period)) for (_tx, t0, _tr, _te), (t, _w) in zip(log, arr)]


def rtl_job_cycles(work, sysm) -> list[tuple[int, int]]:
    """Per job at RTL: ``(the cycle its word was accepted, its result's cycle)`` -- the job driver's
    accept bundle and the result sink's (``xsi_run/vectors``)."""
    run = Path(work) / "xsi_run" / "vectors"
    acc = np.fromfile(run / "job_acc" / "cycles.bin", dtype=np.uint64).astype(int)
    res = np.fromfile(run / "res" / "cycles.bin", dtype=np.uint64).astype(int)
    if len(acc) != len(sysm.sc.jobs) or len(res) != len(sysm.sc.jobs):
        raise RuntimeError(f"RTL: {len(acc)} jobs accepted, {len(res)} results, {len(sysm.sc.jobs)} jobs")
    return list(zip(acc.tolist(), res.tolist()))


__all__ = ["FREQ", "POOL_R", "POOL_SCENARIOS", "Scenario", "check", "check_system", "pool_blocks", "pool_image",
           "pysim_job_cycles", "rtl_job_cycles", "scenario"]
