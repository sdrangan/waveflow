"""system.py -- the DUT in pysim: the capture, the ring, the controller and the two pools on the crossbar
(``docs/examples/aoa_detect/arch.md``, *The DUT and its devices*; ``timing.md``, steps 3 and 4).

:class:`AoaSystem` wires:

* the **capture and power detector** (:class:`~examples.aoa_detect.capture.CaptureKernel`), its ring
  ports on the ring's windows' port B (:func:`~examples.aoa_detect.ring.ring_memories`);
* the **controller** (:class:`~examples.aoa_detect.controller.Controller`);
* two **pools**: ``n_search`` systolic units and ``n_check`` vector units, each unit with its
  ``MemRStream`` on the crossbar.  A pool of two or more has a ``StreamDispatch`` (first free) in front
  and a ``StreamArbiter`` (round robin) behind, the arbiter's ``m_sel`` the dispatcher's credit, both
  timed from the platform's records at 128 bits; a pool of one is wired straight;
* the **crossbar** at its measured settings, the windows timed from their records.

The testbench around it: a sample source pacing the blocks, the thresholds written once, and a sink
for the result messages with the cycle each arrived.

**The decision time** of a result is from its block's arrival (the block's last sample word in) to the
result message's arrival at the sink, in cycles.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from examples.aoa_detect.capture import MSG_BW, CaptureKernel, CInt16, sample_burst
from examples.aoa_detect.controller import Controller
from examples.aoa_detect.golden import AoaGolden
from examples.aoa_detect.ring import ring_memories
from examples.aoa_detect.schemas import Kind, ResultMsg, Thresholds
from examples.aoa_detect.units import PLATFORM, CheckUnit, SearchUnit
from waveflow.hw.clock import Clock
from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave

#: The block period at f_s = 30.72 MHz and B = 256, in cycles at 250 MHz (2,083.3).
BLOCK_CYCLES = 250e6 * 256 / 30.72e6


@dataclass
class AoaSystem:
    golden: AoaGolden = field(default_factory=AoaGolden)
    n_search: int = 2
    n_check: int = 1
    A: int = 8                      # the systolic array's side
    lanes: int | None = None        # its output lanes (None: A)
    engine: str = "analytic"        # the systolic unit's compute: "analytic" or "as_built" (units.py)
    n_banks: int = 4
    #: Sample words a cycle into the capture and the ring: 1 (``C = 8``, 98% of the line) or 2 (``C =
    #: 12``, three sectors of four channels: 1.5 words a cycle at line rate, ``plans/aoa_sionna_workload.md``).
    wpc: int = 1
    R: int = 8
    n_cred: int = 16
    catch_up: bool = False          # the capture's catch-up notifications
    #: ``"ring"`` or ``"pool"`` (``capture._CaptureStage.store``): the pool holds a notified block's
    #: buffer until its answer, and its credits are its free buffers (``ring.PoolLayout.held``).
    store: str = "ring"
    #: The pool's catch-up: blocks a pending channel may hold (``capture._CaptureStage.pool_holds``).
    pool_holds: int = 1
    #: The ring on the bus: ``"shared"``, every window a view of one slave adaptor (the device the
    #: RTL builds: one front, readers of different banks take turns); ``"per_bank"``, each window its
    #: own crossbar port (a device shape the generator does not build yet).
    front: str = "per_bank"
    #: Overrides of the blocks' cycle models, for a study's truth oracle (``dse/truth.py``): keys
    #: ``search_scale``, ``check_scale``, ``msg_cycles``, ``end_cycles``, ``xbar`` (a dict of
    #: ``XBAR_SETTINGS``' keys).  Empty: every block as modelled.
    perturb: dict = field(default_factory=dict)
    calib: object = PLATFORM        # None: untimed memories and stream blocks

    def __post_init__(self) -> None:
        from waveflow.calib.fixtures.bram_window_contention import XBAR_SETTINGS
        from waveflow.hw.bram import BramIF
        from waveflow.hw.interface import StreamIF
        from waveflow.hw.mem_stream import MemRStream
        from waveflow.hw.memif import AXIMMCrossBarIF, assign_address_ranges
        from waveflow.simulation.simulation import Simulation
        from waveflow.streams.arbiter import StreamArbiter
        from waveflow.streams.dispatch import StreamDispatch

        c = self.golden.cfg
        self.sim = sim = Simulation()
        self.clk = clk = Clock(freq=250e6)
        self.cap = cap = CaptureKernel(name="cap", sim=sim, C=c.C, n_rx=c.n_rx, B=c.B, R=self.R,
                                       n_banks=self.n_banks, wpc=self.wpc, n_cred=self.n_cred, clk=clk,
                                       n_sect=c.n_sect, gate_shift=c.gate_shift,
                                       catch_up=self.catch_up, store=self.store, pool_holds=self.pool_holds,
                                       **({"end_cycles": self.perturb["end_cycles"]}
                                          if "end_cycles" in self.perturb else {}))
        lay = cap.layout
        dw = lay.bank_bits
        n_out = lay.held if self.store == "pool" else self.n_cred     # notifications outstanding at most
        self.ctl = ctl = Controller(name="ctl", sim=sim, C=c.C, n_cred=n_out, golden=self.golden,
                                    clk=clk, **({"msg_cycles": self.perturb["msg_cycles"]}
                                                if "msg_cycles" in self.perturb else {}))

        def link(name, m, s, bw=MSG_BW, depth=None, tlast=True):
            i = StreamIF(name=name, sim=sim, bitwidth=bw, clk=clk, depth=depth or max(64, n_out),
                         has_tlast=tlast)
            i.bind("master", m)
            i.bind("slave", s)

        # the ring: port B the capture's
        self.banks, self.hdr = ring_memories(sim, lay, clk, calib_dir=self.calib)
        if cap.ring_hdr is None:          # the pool writes no header and no unit reads one
            self.hdr = None
        hdr_eps = [] if self.hdr is None else [(cap.ring_hdr, self.hdr)]
        for b, (ep, mem) in enumerate([*zip(cap.ring, self.banks), *hdr_eps]):
            bi = BramIF(name=f"bi{b}", sim=sim, clk=clk)
            bi.bind(ep_name="master", endpoint=ep)
            bi.bind(ep_name="slave", endpoint=mem.b_port)
        mems = [*self.banks] + ([] if self.hdr is None else [self.hdr])
        if self.front == "shared":
            from waveflow.hw.mm_adaptor import MemSlaveAdaptor

            self.ring_mm = MemSlaveAdaptor(name="ring_mm", sim=sim, views=mems, mem_dwidth=dw)
            slaves = [self.ring_mm.s_mem]
            bank_bases = [self.ring_mm.offset_of(b) for b in self.banks]
            hdr_base = 0 if self.hdr is None else self.ring_mm.offset_of(self.hdr)
            ranges = [(0, self.ring_mm.span())]
        elif self.front == "per_bank":
            slaves = [m.s_mem for m in mems]
            bank_bases, hdr_base = lay.bus_map()
            ranges = [*((b, lay.bank_bytes) for b in bank_bases)]
            if self.hdr is not None:
                ranges.append((hdr_base, lay.header_bytes))
        else:
            raise ValueError(f"front must be 'shared' or 'per_bank', got {self.front!r}")

        # the capture <-> the controller
        link("l_notif", cap.m_notif, ctl.s_notif)
        link("l_state", ctl.m_state, cap.s_state)

        # the pools
        n_units = self.n_search + self.n_check
        xs = {**XBAR_SETTINGS, **self.perturb.get("xbar", {})}
        self.xbar = AXIMMCrossBarIF(name="xbar", sim=sim, clk=clk, nports_master=n_units,
                                    nports_slave=len(slaves), bitwidth=dw,
                                    latency_init=xs["xbar_latency"],
                                    latency_travel=xs["xbar_travel"],
                                    latency_read_return=xs["xbar_return"])
        self.units: dict[str, list] = {"search": [], "check": []}
        self.pool_blocks = []
        port = 0
        for kind, n, cls, m_job, s_res in (("search", self.n_search, SearchUnit, ctl.m_ajob, ctl.s_ares),
                                           ("check", self.n_check, CheckUnit, ctl.m_djob, ctl.s_dres)):
            if n < 1:
                raise ValueError(f"a pool needs a unit: n_{kind} = {n}")
            kw = ({"A": self.A, "lanes": self.lanes, "engine": self.engine} if kind == "search"
                  else {})
            us = []
            for u in range(n):
                k = cls(name=f"{kind}{u}", sim=sim, layout=lay, bank_bases=tuple(bank_bases),
                        hdr_base=hdr_base, golden=self.golden, clk=clk,
                        compute_scale=self.perturb.get(f"{kind}_scale", 1.0), **kw)
                rd = MemRStream(name=f"rd_{kind}{u}", sim=sim, mem_dwidth=dw, clk=clk)
                link(f"l_rcmd_{kind}{u}", k.m_rcmd, rd.s_cmd, dw, tlast=False)
                link(f"l_data_{kind}{u}", rd.m_out, k.s_data, dw, depth=lay.chan_words, tlast=False)
                self.xbar.bind(f"master_{port}", rd.m_mem)
                port += 1
                us.append(k)
            self.units[kind] = us
            if n == 1:
                link(f"l_job_{kind}", m_job, us[0].s_job)
                link(f"l_res_{kind}", us[0].m_res, s_res)
                continue
            pdir = self.calib
            dsp = StreamDispatch(name=f"dsp_{kind}", sim=sim, n_out=n, bitwidth=MSG_BW, frame_bursts=1,
                                 credits=1, policy="first_free", clk=clk, platform_dir=pdir)
            arb = StreamArbiter(name=f"arb_{kind}", sim=sim, n_in=n, bitwidth=MSG_BW, frame_bursts=1,
                                policy="round_robin", clk=clk, platform_dir=pdir)
            link(f"l_job_{kind}", m_job, dsp.s_in)
            for u, k in enumerate(us):
                link(f"l_job_{kind}{u}", dsp.m_out[u], k.s_job, depth=4)
                link(f"l_res_{kind}{u}", k.m_res, arb.s_in[u], depth=4)
            link(f"l_res_{kind}", arb.m_out, s_res)
            link(f"l_free_{kind}", arb.m_sel, dsp.s_free)
            self.pool_blocks += [dsp, arb]
        for i, sl in enumerate(slaves):
            self.xbar.bind(f"slave_{i}", sl)
        assign_address_ranges(slaves, ranges)

        # the testbench's ends
        self.src = FramedStreamIFMaster(name="src", sim=sim, bitwidth=32 * c.n_rx * self.wpc)
        self.cfg = FramedStreamIFMaster(name="cfg", sim=sim, bitwidth=cap.bank_bits)
        self.res = FramedStreamIFSlave(name="res", sim=sim, bitwidth=MSG_BW)
        self.cnt = FramedStreamIFSlave(name="cnt", sim=sim, bitwidth=cap.bank_bits)
        link("l_samp", self.src, cap.s_samp, 32 * c.n_rx * self.wpc, depth=c.C * c.B // self.wpc)
        link("l_cfg", self.cfg, cap.s_cfg, bw=cap.bank_bits)
        link("l_res", ctl.m_result, self.res)
        link("l_cnt", cap.m_count, self.cnt, bw=cap.bank_bits)
        self.block_in: dict[int, float] = {}         # block -> cycle its last word was in
        self.results: list[tuple[ResultMsg, float]] = []

    def thresholds(self) -> Thresholds:
        g = self.golden
        return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))

    def run(self, blocks, block_cycles: float = BLOCK_CYCLES, tail_blocks: int = 6):
        """Play *blocks* (``(block, re, im)``) at one every *block_cycles*, then run *tail_blocks* more
        periods for the last jobs.  Returns ``self``."""
        sim, clk = self.sim, self.clk
        if not hasattr(blocks, "__len__"):          # a sequence is read a block at a time (dse.oracle.Blocks)
            blocks = list(blocks)

        def source():
            yield from self.cfg.write(self.thresholds())
            for i, (n, re, im) in enumerate(blocks):
                t0 = i * block_cycles * clk.period
                if t0 > sim.env.now:
                    yield sim.env.timeout(t0 - sim.env.now)
                yield from self.src.write_array(CInt16, re.size, sample_burst(re, im))
                self.block_in[int(n)] = sim.env.now * clk.freq

        def results():
            while True:
                m = yield from self.res.get_schema(ResultMsg)
                self.results.append((m, sim.env.now * clk.freq))

        def counters():
            while True:
                yield from self.cnt.get()

        for p in (source, results, counters):
            sim.env.process(p())
        sim.run_sim(until=(len(blocks) + tail_blocks) * block_cycles * clk.period)
        return self

    # -- what came out -------------------------------------------------------------------------------
    def decisions(self) -> list[tuple[int, int, str, int]]:
        """``(block, channel, "arrival" | "departure", ell)`` per result message, in arrival order."""
        return [(int(m.block), int(m.channel), "arrival" if m.kind == Kind.ARRIVAL else "departure",
                 int(m.ell)) for m, _ in self.results]

    def decision_times(self) -> np.ndarray:
        """Cycles from each result's block arrival to the result message."""
        return np.array([t - self.block_in[int(m.block)] for m, t in self.results])


__all__ = ["BLOCK_CYCLES", "AoaSystem"]
