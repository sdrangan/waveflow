"""tests/hw/test_timed_phase.py — declared timed phases (``plans/pipelined_ops.md`` Stage 3).

A module declares a phase -- spans between its own endpoints' events, the features, a model -- and its
body waits it with ``yield phase.timeout(**features)``.  These tests hold the declared layer's rules:

* the span is measured from its start event, and the next transfer on its end endpoint closes the
  record, with the actual duration beside the predicted one;
* a sequential body's read of a burst that sat in the buffer costs its beats (decision 6 of the
  Stage 1 record) -- only on an endpoint that starts a declared span;
* the body must do what the declaration says, the features must be the declared ones, and an event
  must be on the module's own endpoint -- each refused loudly;
* an endpoint no phase names logs nothing;
* the model predicts with no simulator, from its seed or from the store.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pytest

from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import StreamIF, StreamIFMaster, StreamIFSlave
from waveflow.hw.timed_phase import TimedPhase, TimingEvent
from waveflow.simulation.simulation import Simulation

SEED = {"compute_time": {"intercept": 3.0, "n": 2.0}}       # compute_time = 3 + 2 n cycles


@dataclass
class _Doubler(FreeRunMod):
    """Pattern 1: read a burst, compute, wait the declared span, write the result."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    early: bool = False            # misuse: wait the phase before reading
    wrong_feature: bool = False    # misuse: a feature the phase does not declare

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        self.s_aux = StreamIFSlave(name=f"{self.name}_s_aux", sim=self.sim, bitwidth=64)
        for ep in (self.s_in, self.m_out, self.s_aux):
            self.add_endpoint(ep)
        self.compute_phase = TimedPhase(
            "compute", spans={"compute_time": (self.s_in.last, self.m_out.first)},
            features=("n",), seed=SEED)
        self.add_timing_phase(self.compute_phase)

    def run_iter(self):
        if self.early:
            yield self.compute_phase.timeout(n=1)
        w = yield from self.s_in.get()
        if self.wrong_feature:
            yield self.compute_phase.timeout(m=len(w))
        yield self.compute_phase.timeout(n=len(w))
        yield from self.m_out.write(w * 2)


def _harness(bursts, depth=16, **kw):
    """The doubler between a driver and a sink at 1 Hz (times are cycles).  Returns the module and
    ``[(delivery time, words)]`` of what came out."""
    sim = Simulation()
    env = sim.env
    dut = _Doubler(name="dut", sim=sim, **kw)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for name, m, s in (("a", drv, dut.s_in), ("b", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=depth)
        f.bind("master", m)
        f.bind("slave", s)
    out = []

    def driver():
        for b in bursts:
            yield from drv.write(np.asarray(b, dtype=np.uint64))

    def sink():
        for _ in bursts:
            w = yield from snk.get()
            out.append((env.now, list(w)))

    env.process(driver())
    env.process(sink())
    env.process(dut._run_iter_forever())
    env.run(until=500)
    return dut, out


class TestPattern1:
    def test_the_span_is_waited_and_recorded(self):
        """4 words land at 4 (s_in.last); compute_time = 3 + 2*4 = 11; the result's first beat at 15
        (m_out.first: the write starts a cycle before, at 14), delivered at 18."""
        dut, out = _harness([[1, 2, 3, 4]])
        assert out == [(18.0, [2, 4, 6, 8])]
        (r,) = dut.compute_phase.records
        assert r.start == ("dut_s_in", 0, "last", 4.0)
        assert r.end == ("dut_m_out", 0, "first", 15.0)
        assert r.predicted == pytest.approx(11.0) and r.actual == pytest.approx(11.0)
        assert r.features == {"n": 4} and not r.stalled

    def test_a_buffered_burst_costs_its_beats(self):
        """The second burst is delivered at 8 and sits in the buffer while the module works; asked
        at 18, it is read at a word a cycle -- its last beat at 21, not 18 -- so its span starts at 21.
        (Decision 6: the declaration says this body is sequential.)"""
        dut, out = _harness([[1, 2, 3, 4], [5, 6, 7, 8]])
        r0, r1 = dut.compute_phase.records
        assert r1.start == ("dut_s_in", 1, "last", 21.0)
        assert r1.end[3] == pytest.approx(21.0 + 11.0)
        assert [t for t, _w in out] == [18.0, 35.0]

    def test_the_transfer_logs(self):
        dut, _ = _harness([[1, 2, 3, 4]])
        assert dut.s_in.xfer_log == [(0, 1.0, 4.0, 4, False)]
        assert dut.m_out.xfer_log == [(0, 15.0, 18.0, 4, False)]

    def test_an_undeclared_endpoint_logs_nothing(self):
        dut, _ = _harness([[1, 2]])
        assert dut.s_aux.xfer_log is None and not dut.s_aux._charge_beats


class TestRefusals:
    def test_timeout_before_the_start_transfer_raises(self):
        with pytest.raises(RuntimeError, match="no transfer since this phase last ran"):
            _harness([[1, 2]], early=True)

    def test_an_undeclared_feature_raises(self):
        with pytest.raises(TypeError, match=r"declares features \['n'\]"):
            _harness([[1, 2]], wrong_feature=True)

    def test_an_event_on_another_modules_endpoint_raises(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        b = _Doubler(name="b", sim=sim)
        ph = TimedPhase("x", spans={"t": (a.s_in.last, b.m_out.first)})
        with pytest.raises(ValueError, match="not the module's own"):
            a.add_timing_phase(ph)

    def test_a_duplicate_name_raises_and_registration_returns_none(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        ph = TimedPhase("other", spans={"t": (a.s_aux.last, a.m_out.first)})
        assert a.add_timing_phase(ph) is None
        with pytest.raises(ValueError, match="already has a timed phase"):
            a.add_timing_phase(TimedPhase("other", spans={"t": (a.s_aux.last, a.m_out.first)}))

    def test_a_span_is_a_pair_of_events(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        with pytest.raises(TypeError, match="a span is"):
            TimedPhase("x", spans={"t": (a.s_in, a.m_out)})
        with pytest.raises(ValueError, match="'first' or 'last'"):
            TimingEvent(a.s_in, "middle")


class TestTheModel:
    def test_predicts_with_no_simulator(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        assert a.compute_phase.predict(n=4) == {"compute_time": pytest.approx(11.0)}

    def test_endpoint_events_are_cached(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        assert a.s_in.first is a.s_in.first and a.s_in.last is not a.s_in.first

    def test_fitted_parameters_come_from_the_store(self, tmp_path):
        """A phase pointed at a calibration directory predicts from what is filed there, not its seed."""
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        (tmp_path / "compute_time.json").write_text(json.dumps({"n": 1.0, "intercept": 40.0}),
                                                    encoding="utf-8")
        ph = TimedPhase("stored", spans={"compute_time": (a.s_aux.last, a.m_out.first)},
                        features=("n",), seed=SEED, calib_dir=tmp_path)
        assert ph.predict(n=4) == {"compute_time": pytest.approx(44.0)}


# ---------------------------------------------------------------------------------------------------
# Pattern 2: the pipelined phase (Stage 4)
# ---------------------------------------------------------------------------------------------------

PIPE_SEED = {"latency": {"intercept": 5.0, "nwords": 0.0}, "fill_time": {"intercept": 0.0, "nwords": 1.0}}


@dataclass
class _PipeDoubler(FreeRunMod):
    """Pattern 2: read a burst while writing its results -- latency 5, then a word a cycle."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    swap: bool = False             # misuse: call pipeline with the endpoints the wrong way round

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        self.s_b = StreamIFSlave(name=f"{self.name}_s_b", sim=self.sim, bitwidth=64)
        for ep in (self.s_in, self.m_out, self.s_b):
            self.add_endpoint(ep)
        self.phase = TimedPhase(
            "loop", spans={"latency": (self.s_in.first, self.m_out.first),
                           "fill_time": (self.m_out.first, self.m_out.last)},
            features=("nwords",), seed=PIPE_SEED)
        self.add_timing_phase(self.phase)
        self.results = []

    def run_iter(self):
        load = self.s_b.get(nwords_max=8) if self.swap else self.s_in.get(nwords_max=8)
        r = yield from self.phase.pipeline(lambda w: w * 2, load=load, store=self.m_out.write(),
                                           nwords=8)
        self.results.append(r)


def _pipe_harness(bursts, **kw):
    sim = Simulation()
    env = sim.env
    dut = _PipeDoubler(name="dut", sim=sim, **kw)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for name, m, s in (("a", drv, dut.s_in), ("b", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)
    out = []

    def driver():
        for b in bursts:
            yield from drv.write(np.asarray(b, dtype=np.uint64))

    def sink():
        for _ in bursts:
            w = yield from snk.get()
            out.append((env.now, list(w)))

    env.process(driver())
    env.process(sink())
    env.process(dut._run_iter_forever())
    env.run(until=500)
    return dut, out


class TestPattern2:
    def test_the_results_start_a_latency_after_the_first_word(self):
        """8 words begun at 0: first word 1; results begin at 1 + 5 = 6 and are delivered at 14 --
        while the input is still arriving (delivered at 8): overlap, not a sequence."""
        dut, out = _pipe_harness([list(range(8))])
        assert out == [(14.0, [2 * k for k in range(8)])]
        lat, fill = dut.phase.records
        assert (lat.span, lat.start[3], lat.end[3], lat.actual) == ("latency", 1.0, 6.0, 5.0)
        assert (fill.span, fill.start[3], fill.end[3], fill.actual) == ("fill_time", 6.0, 14.0, 8.0)
        assert dut.s_in.xfer_log == [(0, 1.0, 8.0, 8, False)]

    def test_a_buffered_burst_is_read_a_word_a_cycle(self):
        """The second burst (begun 8, delivered 16) is asked at 14: read 14 .. 21, results 19 .. 27."""
        dut, out = _pipe_harness([list(range(8)), list(range(8, 16))])
        assert [t for t, _w in out] == [14.0, 27.0]
        assert dut.s_in.xfer_log[1][1:3] == (14.0, 21.0)

    def test_a_call_that_does_not_match_the_declaration_raises(self):
        with pytest.raises(RuntimeError, match="does not match its declared spans"):
            _pipe_harness([list(range(8))], swap=True)

    def test_pipeline_needs_the_two_pipeline_spans(self):
        sim = Simulation()
        a = _Doubler(name="a", sim=sim)
        with pytest.raises(RuntimeError, match="needs two spans"):
            gen = a.compute_phase.pipeline(lambda w: w, load=a.s_in.get(),
                                           store=a.m_out.write(), n=1)
            next(gen)


@dataclass
class _CmdDoubler(FreeRunMod):
    """Pattern 2 with a lead: a one-word command read first, then the burst; the results start when the
    data's latency (5) and the command's lead (10 after its last word) both allow."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_cmd = StreamIFSlave(name=f"{self.name}_s_cmd", sim=self.sim, bitwidth=64)
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_cmd, self.s_in, self.m_out):
            self.add_endpoint(ep)
        self.phase = TimedPhase(
            "loop", spans={"latency": (self.s_in.first, self.m_out.first),
                           "start": (self.s_cmd.last, self.m_out.first),
                           "fill_time": (self.m_out.first, self.m_out.last)},
            seed={"latency": {"intercept": 5.0}, "start": {"intercept": 10.0},
                  "fill_time": {"intercept": 7.0}})
        self.add_timing_phase(self.phase)

    def run_iter(self):
        yield from self.s_cmd.get()
        yield from self.phase.pipeline(lambda w: w * 2, load=self.s_in.get(nwords_max=8),
                                       store=self.m_out.write())


def _cmd_harness(data_at: float):
    sim = Simulation()
    env = sim.env
    dut = _CmdDoubler(name="dut", sim=sim)
    drv_c = StreamIFMaster(name="drv_c", sim=sim, bitwidth=64)
    drv_d = StreamIFMaster(name="drv_d", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for name, m, sl in (("c", drv_c, dut.s_cmd), ("d", drv_d, dut.s_in), ("o", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", sl)

    def cmd():
        yield from drv_c.write(np.asarray([1], dtype=np.uint64))

    def data():
        yield env.timeout(data_at)
        yield from drv_d.write(np.asarray(range(8), dtype=np.uint64))

    def sink():
        yield from snk.get()

    for g in (cmd(), data(), sink()):
        env.process(g)
    env.process(dut._run_iter_forever())
    env.run(until=200)
    return dut


class TestPipelineLeads:
    """A lead (another endpoint's event to the store's first) holds the store back as a lower bound;
    each record is marked stalled where the other bound held the store, and the lead and the latency
    are both lower bounds of the phase."""

    def test_early_data_waits_for_the_command(self):
        dut = _cmd_harness(data_at=0.0)
        recs = {r.span: r for r in dut.phase.records}
        cmd_last = dut.s_cmd.xfer_log[0][2]
        assert recs["start"].end[3] == cmd_last + 10.0 and not recs["start"].stalled
        assert recs["latency"].stalled                   # the command held it, not the data
        assert dut.phase.lower_bounds == {"latency", "start"}

    def test_late_data_waits_for_its_latency(self):
        dut = _cmd_harness(data_at=40.0)
        recs = {r.span: r for r in dut.phase.records}
        assert recs["latency"].actual == 5.0 and not recs["latency"].stalled
        assert recs["start"].stalled


class TestPipelineResult:
    def test_the_result_carries_y_and_both_transfers(self):
        dut, _ = _pipe_harness([list(range(8))])
        (r,) = dut.results
        assert list(r.y) == [2 * k for k in range(8)]
        assert r.load.nwords == 8 and r.load.first == 1.0 and r.load.last == 8.0
        assert r.store.first == 6.0 and r.store.last == 14.0

    def test_a_burst_that_ends_early_is_marked_short(self):
        """5 words where 8 were requested (TLAST came early): the body sees it on r.load, and both
        records are marked short -- a legitimate run, not a sample of the law nwords=8 states."""
        dut, out = _pipe_harness([list(range(5))])
        (r,) = dut.results
        assert r.load.nwords == 5 and list(r.y) == [0, 2, 4, 6, 8]
        assert all(rec.short for rec in dut.phase.records)
        # Its fill is its own 5 words, a word a cycle after the first at 6 -- not the fill fitted for
        # the 8 asked for (14, as a full burst ends): the RTL's loop exits at the TLAST.
        assert r.store.first == 6.0 and r.store.last == 10.0

    def test_a_full_burst_is_not_short(self):
        dut, _ = _pipe_harness([list(range(8))])
        assert not any(rec.short for rec in dut.phase.records)


# ---------------------------------------------------------------------------
# One vocabulary: get_* runs now under yield from, or is a pipeline's load; write_* given no data is its store
# ---------------------------------------------------------------------------

from waveflow.hw.dataschema import FloatField, IntField  # noqa: E402

Float32 = FloatField.specialize(bitwidth=32)
Int32 = IntField.specialize(bitwidth=32)


@dataclass
class _ElemMult(FreeRunMod):
    """Pattern 2 with two loads: a free-running element stage, a word of each input to a word out --
    latency 5 from each input's first word, then a word a cycle."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    overlap: int = 0

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_a = StreamIFSlave(name=f"{self.name}_s_a", sim=self.sim, bitwidth=64)
        self.s_b = StreamIFSlave(name=f"{self.name}_s_b", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_a, self.s_b, self.m_out):
            self.add_endpoint(ep)
        self.phase = TimedPhase(
            "elem", spans={"lat_a": (self.s_a.first, self.m_out.first),
                           "lat_b": (self.s_b.first, self.m_out.first),
                           "fill": (self.m_out.first, self.m_out.last)},
            seed={"lat_a": {"intercept": 5.0}, "lat_b": {"intercept": 5.0}, "fill": {"intercept": 7.0}})
        self.add_timing_phase(self.phase)

    def run_iter(self):
        yield from self.phase.pipeline(lambda a, b: a * b, load=(self.s_a.get(nwords_max=8),
                                                                 self.s_b.get(nwords_max=8)),
                                       store=self.m_out.write(), overlap=self.overlap)


def _elem_run(frames: int, overlap: int, b_at: float = 0.0):
    """*frames* bursts of 8 on each input (``b`` from *b_at*); the module and ``[(delivery, words)]``."""
    sim = Simulation()
    env = sim.env
    dut = _ElemMult(name="dut", sim=sim, overlap=overlap)
    da = StreamIFMaster(name="da", sim=sim, bitwidth=64)
    db = StreamIFMaster(name="db", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for name, m, s in (("a", da, dut.s_a), ("b", db, dut.s_b), ("o", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)
    out = []

    def drv(ep, delay):
        if delay:
            yield env.timeout(delay)
        for k in range(frames):
            yield from ep.write(np.arange(8, dtype=np.uint64) + k)

    def sink():
        for _ in range(frames):
            w = yield from snk.get()
            out.append((env.now, [int(x) for x in w]))

    env.process(drv(da, 0))
    env.process(drv(db, b_at))
    env.process(sink())
    env.process(dut._run_iter_forever())
    env.run(until=500)
    return dut, out


class TestSeveralLoads:
    """``pipeline(load=(a, b), overlap=k)``: an element stage on aligned inputs, free-running."""

    def test_the_compute_takes_a_word_of_each_input(self):
        _dut, out = _elem_run(1, 0)
        assert out[0][1] == [k * k for k in range(8)]

    def test_sequential_firings_pay_the_latency_every_frame(self):
        """overlap=0: the next frame is read only once this one's store is done -- a gap a frame."""
        dut, out = _elem_run(3, 0)
        assert [t for t, _w in out] == [13.0, 25.0, 37.0]

    def test_overlapped_firings_stream_the_frames_back_to_back(self):
        """overlap=2: the next frame is read while this one's store leaves -- the latency is paid once
        (first word at 1, the first result at 6, then a frame every 8 cycles)."""
        dut, out = _elem_run(3, 2)
        assert [t for t, _w in out] == [13.0, 21.0, 29.0]
        assert [x[1] for x in dut.m_out.xfer_log] == [6.0, 14.0, 22.0]
        recs = [(r.span, r.start[3], r.end[3], r.actual) for r in dut.phase.records[:3]]
        assert recs == [("lat_a", 1.0, 6.0, 5.0), ("lat_b", 1.0, 6.0, 5.0), ("fill", 6.0, 13.0, 7.0)]

    def test_the_later_input_sets_the_start(self):
        """``b`` 4 cycles late: the store starts its latency after b's first word; a's span is the
        longer, and both are lower bounds (they share their end event)."""
        dut, out = _elem_run(1, 2, b_at=4.0)
        assert [t for t, _w in out] == [17.0]
        lat = {r.span: (r.start[3], r.actual) for r in dut.phase.records if r.span != "fill"}
        assert lat == {"lat_a": (1.0, 9.0), "lat_b": (5.0, 5.0)}
        assert dut.phase.lower_bounds == {"lat_a", "lat_b"}

    def test_a_load_with_no_latency_span_is_refused(self):
        sim = Simulation()
        a = _PipeDoubler(name="a", sim=sim)
        gen = a.phase.pipeline(lambda x, y: x, load=(a.s_in.get(), a.s_b.get()),
                               store=a.m_out.write(), nwords=8)
        with pytest.raises(RuntimeError, match=r"needs one span \(a_s_b.first"):
            next(gen)


def _f32_words(x, word_bw):
    from waveflow.hw.arrayutils import write_array

    return np.asarray(write_array(np.asarray(x, np.float32), elem_type=Float32, word_bw=word_bw),
                      dtype=np.uint64)


class TestDeferredTransfers:
    def test_a_deferred_get_array_decodes_as_get_array_and_a_short_burst_gives_what_arrived(self):
        """Full: the n elements get_array returns.  Short (TLAST early): every element whose words
        arrived -- at two Float32 a 64-bit word, both lanes of the last word."""
        s = StreamIFSlave(name="s", sim=Simulation(), bitwidth=64)
        x = np.arange(7, dtype=np.float32)
        req = s.get_array(Float32, 7)
        assert req.nwords() == 4
        np.testing.assert_array_equal(req.decode(_f32_words(x, 64)).val, x)
        short = req.decode(_f32_words(x, 64)[:2])
        np.testing.assert_array_equal(short.val, x[:4])

    def test_a_schema_cannot_arrive_in_part(self):
        from waveflow.hw.dataschema import DataList, IntField

        class Hdr(DataList):
            elements = {"a": {"schema": IntField.specialize(32)},
                        "b": {"schema": IntField.specialize(32)}}

        s = StreamIFSlave(name="s", sim=Simulation(), bitwidth=32)
        h = Hdr(a=3, b=4)
        words = np.asarray(h.serialize(word_bw=32), dtype=np.uint64)
        got = s.get_schema(Hdr).decode(words)
        assert (int(got.a), int(got.b)) == (3, 4)
        with pytest.raises(ValueError, match="ended after 1"):
            s.get_schema(Hdr).decode(words[:1])

    def test_a_deferred_write_array_holds_the_compute_to_its_type_and_count(self):
        from waveflow.hw.arrayutils import array

        m = StreamIFMaster(name="m", sim=Simulation(), bitwidth=32)
        st = m.write_array(Float32, 4)
        st.check(array(Float32, np.zeros(4, np.float32)))
        st.check(array(Float32, np.zeros(2, np.float32)))           # fewer: an early TLAST upstream
        with pytest.raises(ValueError, match="returned 5 elements"):
            st.check(array(Float32, np.zeros(5, np.float32)))
        with pytest.raises(TypeError, match="Float32"):
            st.check(array(Int32, np.zeros(4, np.int32)))
        with pytest.raises(TypeError):
            st.check(np.zeros(4, np.float32))

    def test_pipeline_takes_deferred_transfers_not_endpoints(self):
        a = _Doubler(name="a", sim=Simulation())
        with pytest.raises(TypeError, match="deferred transfers"):
            next(a.compute_phase.pipeline(lambda w: w, load=a.s_in.get(), store=a.m_out, n=1))

    def test_the_same_names_run_now(self):
        """Sequentially the same calls run: ``yield from get_array``, ``write_array(T, n, y)``, and a
        read handed straight to ``env.process`` (a generator to SimPy)."""
        from waveflow.hw.arrayutils import array

        sim = Simulation()
        env = sim.env
        m = StreamIFMaster(name="m", sim=sim, bitwidth=32)
        s = StreamIFSlave(name="s", sim=sim, bitwidth=32, queue_size=64)
        f = StreamIF(name="f", sim=sim, bitwidth=32, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)
        x = np.arange(4, dtype=np.float32)
        got = {}

        def producer():
            yield from m.write_array(Float32, 4, array(Float32, x))
            yield from m.write(np.arange(3, dtype=np.uint64))
            with pytest.raises(ValueError, match="returned 5 elements"):
                yield from m.write_array(Float32, 4, array(Float32, np.zeros(5, np.float32)))

        def consumer():
            got["a"] = yield from s.get_array(Float32, 4)
            got["w"] = yield env.process(s.get())

        env.process(producer())
        env.process(consumer())
        env.run(until=100)
        np.testing.assert_array_equal(got["a"].val, x)
        np.testing.assert_array_equal(np.asarray(got["w"]), np.arange(3))


# ---------------------------------------------------------------------------
# Pattern 3: a write paced by its producer (plans/unit_harness.md Stage 4)
# ---------------------------------------------------------------------------

PRODUCE_SEED = {"lead": {"intercept": 5.0, "c": 0.0}, "fill": {"intercept": -1.0, "c": 1.0}}


@dataclass
class _Producer(FreeRunMod):
    """Per command, a burst of ``c`` words made one a cycle: Pattern 3, timed from the command."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    wrong_spans: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_in, self.m_out):
            self.add_endpoint(ep)
        o = self.m_out
        spans = ({"lead": (self.s_in.last, o.first), "fill": (self.s_in.first, o.last)}
                 if self.wrong_spans else {"lead": (self.s_in.last, o.first), "fill": (o.first, o.last)})
        self.phase = TimedPhase("make", spans=spans, features=("c",), seed=PRODUCE_SEED)
        self.add_timing_phase(self.phase)

    def run_iter(self):
        w = yield from self.s_in.get()
        c = int(w[0])
        yield from self.phase.produce(self.m_out, np.arange(c, dtype=np.uint64), c=c)


def _produce_harness(cmds, out_depth=16, sink_delay=0.0, **kw):
    sim = Simulation()
    env = sim.env
    dut = _Producer(name="dut", sim=sim, **kw)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64)
    for name, m, s, d in (("a", drv, dut.s_in, 16), ("b", dut.m_out, snk, out_depth)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=d)
        f.bind("master", m)
        f.bind("slave", s)
    out = []

    def driver():
        for c in cmds:
            yield from drv.write(np.asarray([c], dtype=np.uint64))

    def sink():
        yield env.timeout(sink_delay)
        for _ in cmds:
            w = yield from snk.get()
            out.append((env.now, len(w)))

    env.process(driver())
    env.process(sink())
    env.process(dut._run_iter_forever())
    env.run(until=500)
    return dut, out


class TestPattern3:
    def test_the_write_starts_its_lead_after_and_lasts_its_fill(self):
        """The command lands at 1 (s_in.last); lead 5 -> the first beat at 6; fill 8 - 1 = 7 -> the
        last at 13, which is when the burst is delivered."""
        dut, out = _produce_harness([8])
        assert out == [(13.0, 8)]
        lead, fill = dut.phase.records
        assert lead.span == "lead" and lead.start == ("dut_s_in", 0, "last", 1.0)
        assert lead.end == ("dut_m_out", 0, "first", 6.0) and lead.actual == pytest.approx(5.0)
        assert fill.end == ("dut_m_out", 0, "last", 13.0) and fill.actual == pytest.approx(7.0)
        assert not lead.stalled and not fill.stalled

    def test_a_reader_that_holds_the_write_marks_it_stalled(self):
        """An 8-word link holds the first burst until the sink reads, at 100: the second write's end
        waits for room, and that occurrence is no sample of the module's own timing."""
        dut, out = _produce_harness([8, 8], out_depth=8, sink_delay=100.0)
        fills = [r for r in dut.phase.records if r.span == "fill"]
        assert [r.stalled for r in fills] == [False, True]
        assert out[1][0] >= 100.0

    def test_spans_that_are_not_lead_and_fill_are_refused(self):
        with pytest.raises(RuntimeError, match="produce"):
            _produce_harness([4], wrong_spans=True)


@dataclass
class _TwoLead(FreeRunMod):
    """A write that needs both its turn (after the command's last word) and its input (the data's first
    word on a second port): two leads to one event."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_cmd = StreamIFSlave(name=f"{self.name}_s_cmd", sim=self.sim, bitwidth=64)
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_cmd, self.s_in, self.m_out):
            self.add_endpoint(ep)
        o = self.m_out
        self.phase = TimedPhase(
            "make", spans={"turn": (self.s_cmd.last, o.first), "input": (self.s_in.first, o.first),
                           "fill": (o.first, o.last)},
            seed={"turn": {"intercept": 5.0}, "input": {"intercept": 3.0}, "fill": {"intercept": 1.0}})
        self.add_timing_phase(self.phase)

    def run_iter(self):
        yield from self.s_cmd.get()
        w = yield from self.s_in.get()
        yield from self.phase.produce(self.m_out, np.asarray(w, dtype=np.uint64))


def _two_lead_run(data_at: float):
    sim = Simulation()
    env = sim.env
    dut = _TwoLead(name="dut", sim=sim)
    cmd = StreamIFMaster(name="cmd", sim=sim, bitwidth=64)
    dat = StreamIFMaster(name="dat", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64)
    for name, m, s in (("a", cmd, dut.s_cmd), ("b", dat, dut.s_in), ("c", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)

    def drive_cmd():
        yield from cmd.write(np.asarray([1], dtype=np.uint64))

    def drive_dat():
        yield env.timeout(data_at)
        yield from dat.write(np.asarray([7, 8], dtype=np.uint64))

    def sink():
        yield from snk.get()

    for p in (drive_cmd(), drive_dat(), sink(), dut._run_iter_forever()):
        env.process(p)
    env.run(until=200)
    return dut


class TestSeveralLeads:
    def test_the_write_starts_when_every_lead_allows(self):
        """Input early: the turn binds (command last at 1, + 5 -> 6).  Input late (its first word at
        41): the input binds (41 + 3 -> 44)."""
        early = {r.span: r for r in _two_lead_run(0.0).phase.records}
        assert early["turn"].end[3] == pytest.approx(6.0)
        late = {r.span: r for r in _two_lead_run(40.0).phase.records}
        assert late["input"].start[3] == pytest.approx(41.0)
        assert late["turn"].end[3] == pytest.approx(44.0)

    def test_leads_to_one_event_are_lower_bounds(self):
        dut = _two_lead_run(0.0)
        assert dut.phase.lower_bounds == {"turn", "input"}


@dataclass
class _CutThrough(FreeRunMod):
    """A pipelined body timed from a read it is **in**: ``begin_read``, then the phase from the frame's
    first word (and, a second lead, from the last answer's last word), then the answer, then the read
    ended -- the HLS loop that writes while its frame arrives."""

    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))
    leads: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_in, self.m_out):
            self.add_endpoint(ep)
        spans = {"y": (self.s_in.first, self.m_out.first)}
        if self.leads:
            spans["after"] = (self.m_out.last, self.m_out.first)
        self.phase = TimedPhase("out", spans=spans, seed={s: {"intercept": 4.0} for s in spans})
        self.add_timing_phase(self.phase)

    def run_iter(self):
        x = yield from self.s_in.begin_read(pending_ok=True)
        yield self.phase.timeout()
        yield from self.m_out.write(np.asarray(x.data, dtype=np.uint64))
        yield from self.s_in.end_read(x)


@pytest.mark.parametrize("leads", [False, True])
def test_a_span_from_a_begun_read_starts_at_that_reads_first_word(leads):
    """The span starts at the first word of the transfer being read -- not, as when only ended
    transfers were looked at, the previous frame's (the first firing then had no start at all).  Frames
    at 1 and 101: each answer 4 cycles after its own frame's first word."""
    sim = Simulation()
    env = sim.env
    dut = _CutThrough(name="dut", sim=sim, leads=leads)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64)
    for name, m, s in (("a", drv, dut.s_in), ("b", dut.m_out, snk)):
        f = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        f.bind("master", m)
        f.bind("slave", s)

    def driver():
        for k in range(2):
            yield env.timeout(100.0 * k)
            yield from drv.write(np.asarray([1, 2, 3], dtype=np.uint64))

    def sink():
        for _ in range(2):
            yield from snk.get()

    for p in (driver(), sink(), dut._run_iter_forever()):
        env.process(p)
    env.run(until=400)
    ys = [r for r in dut.phase.records if r.span == "y"]
    assert [r.start[:3] for r in ys] == [("dut_s_in", 0, "first"), ("dut_s_in", 1, "first")]
    assert [r.start[3] for r in ys] == [x[1] for x in dut.s_in.xfer_log]
    assert [r.actual for r in ys] == pytest.approx([4.0, 4.0])


def test_an_unframed_port_is_framed_by_pysims_counts():
    """A port with no TLAST: its one burst of beats split by the word counts pysim logged."""
    from waveflow.calib.phases import _frame_by_counts

    burst = {"start_idx": 10, "beat_type": [0, 0, 1, 0, 0, 0, 1, 1, 0]}     # beats at 10,11,13,14,15,18
    rows = _frame_by_counts([burst], [2, 3, 1], hold=1, what="p")
    assert [(r[1], r[2], r[3]) for r in rows] == [(10.0, 11.0, 2), (13.0, 15.0, 3), (18.0, 18.0, 1)]
    assert [r[4] for r in rows] == [False, False, False]
    with pytest.raises(ValueError, match="differ"):
        _frame_by_counts([burst], [2, 3], hold=1, what="p")
