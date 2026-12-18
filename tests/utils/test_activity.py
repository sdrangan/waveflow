"""tests/utils/test_activity.py -- activity lanes from pysim and RTL (``plans/activity_trace.md``).

The rules held here:

* recording changes nothing about a run: every event lands where it did without it;
* a transfer lane is the endpoint's transfer log, and a firing lane is :func:`firing_windows` over the
  kernel's input transfers and the times ``run_iter`` returned -- the rule RTL's
  ``component_firings`` uses, so the two agree by construction;
* a declared timed phase's spans are drawn from its own records, not a second log;
* lanes are named by instance path, unique even when two instances share a name, and a clash is
  refused rather than overwritten;
* the trace round-trips through its file and feeds ``ActivityDiagram``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np
import pytest

from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwModule
from waveflow.hw.interface import StreamIF, StreamIFMaster, StreamIFSlave
from waveflow.hw.timed_phase import TimedPhase
from waveflow.simulation.simulation import Simulation
from waveflow.utils.activity import ActivityTrace, Lane, firing_windows, module_path

SEED = {"compute_time": {"intercept": 3.0, "n": 2.0}}       # compute_time = 3 + 2 n cycles


@dataclass
class _Doubler(FreeRunMod):
    """Read a burst, wait a fixed compute delay (or a declared phase), write it doubled."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    phased: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        self.add_endpoint(self.s_in)
        self.add_endpoint(self.m_out)
        if self.phased:
            self.compute_phase = TimedPhase(
                "compute", spans={"compute_time": (self.s_in.last, self.m_out.first)},
                features=("n",), seed=SEED)
            self.add_timing_phase(self.compute_phase)

    def run_iter(self):
        w = yield from self.s_in.get()
        if self.phased:
            yield self.compute_phase.timeout(n=len(w))
        else:
            yield self.timeout(5.0)
        yield from self.m_out.write(w * 2)


def _run(bursts, record=True, phased=False, parent=None, name="dut"):
    """The doubler between a driver and a sink at 1 Hz (times are cycles)."""
    sim = Simulation()
    if record:
        sim.record_activity()
    dut = _Doubler(name=name, sim=sim, phased=phased)
    if parent is not None:
        top = HwModule(name=parent, sim=sim)
        top.add_comp(dut)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for nm, m, s in (("a", drv, dut.s_in), ("b", dut.m_out, snk)):
        f = StreamIF(name=nm, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)
    out = []

    def driver():
        for b in bursts:
            yield from drv.write(np.asarray(b, dtype=np.uint64))

    def sink():
        for _ in bursts:
            w = yield from snk.get()
            out.append((sim.env.now, list(w)))

    sim.env.process(driver())
    sim.env.process(sink())
    sim.env.process(dut._run_iter_forever())
    sim.env.run(until=500)
    return sim, dut, out


BURSTS = [[1, 2, 3, 4], [5, 6], [7, 8, 9]]


def test_recording_does_not_move_the_run():
    _, _, plain = _run(BURSTS, record=False)
    _, _, recorded = _run(BURSTS, record=True)
    assert recorded == plain


def test_an_unrecorded_run_keeps_nothing_and_says_so():
    sim, dut, _ = _run(BURSTS, record=False)
    assert dut.s_in.xfer_log is None and dut._firing_ends is None
    with pytest.raises(RuntimeError, match="record_activity"):
        ActivityTrace.from_sim(sim)


def test_transfer_lanes_are_the_transfer_logs():
    sim, dut, _ = _run(BURSTS)
    tr = ActivityTrace.from_sim(sim)
    assert tr.source == "pysim" and tr.clock_hz == 1.0
    lane = tr.lane("dut.s_in")
    assert lane.kind == "transfer"
    assert lane.spans == [(f, l) for _i, f, l, _n, _s in dut.s_in.xfer_log]
    assert [d["nwords"] for d in lane.info] == [4, 2, 3]
    # the testbench's own endpoints have lanes too, under their own names
    assert {"drv", "snk", "dut.s_in", "dut.m_out", "dut.firing"} <= set(tr.paths)


def test_the_firing_lane_is_the_shared_rule():
    """Each firing runs from its own first input transfer to the moment run_iter returned.  The
    second and third firings read at the very instant the previous one returned (13, 20): attributed
    by time, as RTL may, those reads would land in the wrong firing -- pysim knows whose they are."""
    sim, dut, _ = _run(BURSTS)
    tr = ActivityTrace.from_sim(sim)
    fl = tr.lane("dut.firing")
    assert fl.kind == "firing"
    ends = [t for t, _ in dut._firing_ends]
    firsts = [rec[1] for rec in dut.s_in.xfer_log]
    assert ends == [13.0, 20.0, 28.0] and firsts == [1.0, 13.0, 20.0]
    assert fl.spans == list(zip(firsts, ends))


def test_firing_windows_matches_the_rtl_rule():
    """Arrivals before a firing's end start it; a firing with none starts a step after the last."""
    assert firing_windows([3, 4, 20], [10, 15, 30]) == [(3.0, 10.0), (11.0, 15.0), (20.0, 30.0)]
    assert firing_windows([], [5]) == [(0.0, 5.0)]
    # per-firing groups (pysim's exact attribution) give what time could not
    assert firing_windows([[1], [10], []], [10, 15, 20]) == [(1.0, 10.0), (10.0, 15.0), (16.0, 20.0)]


def test_a_timed_phase_is_drawn_from_its_own_records():
    sim, dut, _ = _run([[1, 2, 3, 4]], phased=True)
    tr = ActivityTrace.from_sim(sim)
    lane = tr.lane("dut.compute.compute_time")
    (r,) = dut.compute_phase.records
    assert lane.kind == "phase"
    assert lane.spans == [(r.start[3], r.end[3])] == [(4.0, 15.0)]
    assert lane.info[0]["predicted"] == pytest.approx(11.0)
    assert lane.info[0]["features"] == {"n": 4}


def test_paths_follow_the_hierarchy():
    sim, dut, _ = _run(BURSTS, parent="top")
    assert module_path(dut) == "top.dut"
    tr = ActivityTrace.from_sim(sim)
    assert "top.dut.s_in" in tr.paths and "top.dut.firing" in tr.paths
    assert tr.lane("dut.s_in") is tr.lanes["top.dut.s_in"]        # a unique suffix finds it


def test_two_instances_with_one_name_under_one_parent_are_refused():
    sim = Simulation()
    sim.record_activity()
    top = HwModule(name="top", sim=sim)
    for _ in range(2):
        top.sub_comps.pop("k", None)       # add_comp keys by name: keep both as children of top
        k = _Doubler(name="k", sim=sim)
        k.parent = top
    with pytest.raises(ValueError, match="share a path"):
        ActivityTrace.from_sim(sim)


def test_two_instances_under_different_parents_are_apart():
    sim = Simulation()
    sim.record_activity()
    for p in ("left", "right"):
        top = HwModule(name=p, sim=sim)
        top.add_comp(_Doubler(name="k", sim=sim))
    tr = ActivityTrace.from_sim(sim)
    assert {"left.k.firing", "right.k.firing"} <= set(tr.paths)
    with pytest.raises(KeyError, match="ambiguous"):
        tr.lane("k.firing")


def test_file_round_trip_and_shift(tmp_path):
    sim, _, _ = _run(BURSTS, phased=False)
    tr = ActivityTrace.from_sim(sim)
    back = ActivityTrace.load(tr.save(tmp_path / "run.activity.json"))
    assert back.to_dict() == tr.to_dict()
    moved = back.shifted(10)
    assert moved.lane("dut.s_in").spans[0][0] == back.lane("dut.s_in").spans[0][0] + 10


def test_lanes_feed_the_activity_diagram():
    import matplotlib
    matplotlib.use("Agg")
    from waveflow.utils.timing import ActivityDiagram

    sim, _, _ = _run(BURSTS)
    tr = ActivityTrace.from_sim(sim)
    lanes = tr.lanes_for([("in", "dut.s_in", "#4C78A8"), ("fires", "dut.firing", "#E45756")])
    assert lanes[0][0] == "in" and list(lanes[0][1][:4]) == [1, 2, 3, 4]
    fig, _ax, _ax2 = ActivityDiagram(lanes).plot(mode="band", trange=(0, 40))
    assert fig is not None


def test_rtl_lanes_from_a_bound_trace():
    """The RTL reader: a transfer lane is the handshake cycles in runs, a firing lane is
    component_firings -- named with the pysim paths so the two traces line up."""
    from waveflow.utils.trace import Firing

    class FakeTrace:
        manifest: ClassVar[dict] = {"channels": [{"id": "c", "write": {"write": "w", "full_n": "f"},
                                  "read": {"empty_n": "e", "read": "r"}}]}

        def port(self, pid):
            return {"signals": {"TVALID": "v", "TREADY": "rd"}}

        def _handshakes(self, a, b):
            return np.array([5, 6, 7, 12, 13]) if a == "v" else np.array([9])

        def component_firings(self, inst):
            assert inst == "dut_task_U0"
            return (Firing(0, 5, 11), Firing(1, 12, 20))

    tr = ActivityTrace.from_bound_trace(
        FakeTrace(), transfers={"dut.s_in": ("port", "s_in", "TVALID", "TREADY"),
                                "dut.c": ("chan", "c", "read")},
        firings={"dut.firing": "dut_task_U0"})
    assert tr.lane("dut.s_in").spans == [(5.0, 7.0), (12.0, 13.0)]
    assert tr.lane("dut.c").spans == [(9.0, 9.0)]
    assert tr.lane("dut.firing").spans == [(5.0, 11.0), (12.0, 20.0)]
    assert all(ln.source == "rtl" for ln in tr.lanes.values())


def test_a_lane_checks_its_kind():
    with pytest.raises(ValueError, match="kind"):
        Lane("x", "busy", "pysim")


def test_pysim_beside_a_real_rtl_waveform(tmp_path):
    """poly's committed cosim waveform read into the lanes its pysim run recorded: the stream ports'
    messages framed as pysim logged them, each with its real beats, and the declared phases timed by
    the RTL -- the durations calibration measures (tests/calib/test_phases.py)."""
    pytest.importorskip("vcdvcd")
    from examples.snippets.timing.activity_overlay import poly_traces

    py, rtl = poly_traces(tmp_path)
    for path in ("poly_accel.s_in", "poly_accel.m_out"):
        p, r = py.lane(path), rtl.lane(path)
        assert [i["nwords"] for i in r.info] == [i["nwords"] for i in p.info]
        assert len(r.beats) == sum(i["nwords"] for i in r.info)
    assert rtl.lane("poly_accel.s_in").beats[0] == py.lane("poly_accel.s_in").spans[0][0]   # aligned
    dur = {s: [i["actual"] for i in rtl.lane(f"poly_accel.{s}").info]
           for s in ("hdr.resp_time", "samples.latency", "samples.fill_time")}
    assert dur == {"hdr.resp_time": [4.0, 4.0], "samples.latency": [34.0, 34.0],
                   "samples.fill_time": [7.0, 5.0]}
    # the second header: two words taken at once, the rest held until the kernel asks -- a stall
    # pysim's sequential read does not have
    s_in = rtl.lane("poly_accel.s_in")
    first, last = s_in.spans[2]
    assert last - first + 1 > s_in.info[2]["nwords"]
