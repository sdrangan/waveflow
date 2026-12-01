"""ctl_system.py -- the controller's device in a system for its gates (``plans/aoa_devices_rtl.md``,
Part C).

The DUT: the controller's device (:func:`~examples.aoa_detect.controller.controller_device`: the
controller and both pools' ``StreamDispatch`` and ``StreamArbiter``, one HLS top).  The testbench: the
notifications (a driver, each at its scripted cycle), a stand-in per unit
(:class:`~examples.aoa_detect.unit_script.UnitScript`), and sinks for the state and the result
messages::

    notif -> s_notif [ controller + pools ] m_state  -> state
                                            m_result -> result
               m_ajob<u> / s_ares<u> <-> a<u> (UnitScript)     m_djob<u> / s_dres<u> <-> d<u>

**The script** (:func:`script`): ``ROUNDS`` rounds, every channel notified once a round, ``SPACE``
cycles apart; each notification's kind the channel's state then (an absent channel's an arrival, an
active one's a departure), as the capture's would be.  Each job's result is a rule of its round and
channel (:func:`rule`): a detection or not, a departure declared or not, the thresholds' edges
(``p == tau_p``, ``pb == tau_pb``) and late reads among them; each unit's delay too.  :func:`plan` runs
the system in pysim with the rule (the dry run) and keeps, per unit, the jobs it was dispatched and the
results it gave -- the bundles both backends then play, every job checked against the dry run's.

What is checked (:func:`check`): every notification answered once, with the state the reference
state machine says; the result messages the reference's decisions; and RTL = pysim (``compare``).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

FREQ = 250e6
MSG_BW = 128
#: Rounds of the script, and the cycles between them and between a round's notifications.
ROUNDS = 6
ROUND_CYCLES = 6000
SPACE = 40
START = 200
#: The units' delays: a search's, a check's, each varied per job (so no two units free on one cycle).
SEARCH_DELAY = 600
CHECK_DELAY = 300


@dataclass(frozen=True)
class Note:
    """A notification of the script, and what the reference says of its job."""

    tx: int
    rnd: int
    channel: int
    kind: int                   # Kind
    cycle: int


def _taus():
    from examples.aoa_detect.controller import thresh_tables
    from examples.aoa_detect.golden import AoaGolden, GoldenConfig

    return thresh_tables(AoaGolden(GoldenConfig()))


def rule(rnd: int, ch: int, kind: int, track: int):
    """The script's result for the job of round *rnd*, channel *ch* (*track*: the channel's direction):
    ``(status, ell, statistic, delay)``."""
    from examples.aoa_detect.schemas import Kind, ReadStatus

    tp, tpb = _taus()
    if kind == Kind.ARRIVAL:
        late = (rnd + ch) % 7 == 3
        ell = (37 * ch + 11 * rnd) % len(tp)
        m = (3 * rnd + ch) % 4
        p = int(tp[ell]) + {0: 5, 1: -1, 2: 0, 3: 900}[m]                # 1: a miss; 2: p == tau
        return (ReadStatus.LATE if late else ReadStatus.OK, ell, p if not late else 0,
                SEARCH_DELAY + 37 * ((rnd + 2 * ch) % 5))
    late = (5 * rnd + ch) % 6 == 2
    m = (rnd + 2 * ch) % 3
    pb = int(tpb[track]) + {0: -1, 1: 0, 2: 40}[m]                       # 0: declared; 1: pb == tau
    return (ReadStatus.LATE if late else ReadStatus.OK, track, pb if not late else 0,
            CHECK_DELAY + 13 * ((rnd * ch + ch) % 4))


@lru_cache(maxsize=None)
def script(C: int = 8):
    """The notifications and the reference: ``(notes, want_states, want_results)`` -- each note's
    answer ``(tx, channel, state)`` and every result message ``(channel, block, kind, ell, p)``, by the
    controller's state machine on the rule's results (each round's jobs answered before the next's)."""
    from examples.aoa_detect.schemas import ChState, Kind, ReadStatus

    tp, tpb = _taus()
    active, track = [False] * C, [-1] * C
    notes, states, results = [], [], []
    tx = 0
    for r in range(ROUNDS):
        for j in range(C):
            kind = Kind.DEPARTURE if active[j] else Kind.ARRIVAL
            notes.append(Note(tx, r, j, int(kind), START + r * ROUND_CYCLES + j * SPACE))
            st, ell, v, _dl = rule(r, j, kind, track[j])
            block = 100 + r
            if st == ReadStatus.OK and kind == Kind.ARRIVAL and v >= tp[ell]:
                active[j], track[j] = True, ell
                results.append((j, block, int(Kind.ARRIVAL), ell, v))
            elif st == ReadStatus.OK and kind == Kind.DEPARTURE and v < tpb[track[j]]:
                results.append((j, block, int(Kind.DEPARTURE), track[j], 0))
                active[j], track[j] = False, -1
            states.append((tx, j, int(ChState.ACTIVE if active[j] else ChState.ABSENT)))
            tx += 1
    return notes, states, results


def _note_msg(n: Note):
    from examples.aoa_detect.schemas import Kind, Notification

    return Notification(tx_id=n.tx, block=100 + n.rnd, channel=n.channel, kind=Kind(n.kind),
                        slot=(100 + n.rnd) % 8, energy=1000 * (n.channel + 1) + n.rnd)


def _rows(msg) -> np.ndarray:
    return np.asarray(msg.serialize(word_bw=MSG_BW), dtype=np.uint64).reshape(-1, 2)


def _rule_of(notes, C):
    """The dry run's rule for a stand-in: the job's words to ``(result words, delay)``."""
    from examples.aoa_detect.schemas import (ArrivalJob, ArrivalResult, DepartureJob, DepartureResult,
                                             Kind)

    by_tx = {n.tx: n for n in notes}

    def make(kind):
        Job = ArrivalJob if kind == Kind.ARRIVAL else DepartureJob

        def f(words, _k):
            jb = Job().deserialize(np.asarray(words, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
            n = by_tx[int(jb.tx_id)]
            track = int(jb.ell) if kind == Kind.DEPARTURE else -1
            st, ell, v, dl = rule(n.rnd, n.channel, kind, track)
            if kind == Kind.ARRIVAL:
                res = ArrivalResult(kind=Kind.ARRIVAL, tx_id=jb.tx_id, status=st, ell=ell, p=v)
            else:
                res = DepartureResult(kind=Kind.DEPARTURE, tx_id=jb.tx_id, status=st, pb=v)
            return _rows(res).reshape(-1), dl

        return f

    return make(Kind.ARRIVAL), make(Kind.DEPARTURE)


@dataclass
class Plan:
    notes: list
    want_states: list
    want_results: list
    jobs: dict          # unit name -> [job words]
    results: dict       # unit name -> [result words]
    delays: dict        # unit name -> [delay]


@lru_cache(maxsize=None)
def plan(n_search: int = 2, n_check: int = 2, C: int = 8) -> Plan:
    """The dry run: the system in pysim with the rule's stand-ins; each unit's jobs and results kept."""
    notes, states, results = script(C)
    sysm = ctl_system(n_search, n_check, C=C, _dry=True)
    sysm.run()
    jobs = {u.name: [j.reshape(-1) for j in u.jobs] for u in sysm.units}
    res = {u.name: [r.reshape(-1) for r in u.results] for u in sysm.units}
    dl = {u.name: list(u.used_delays) for u in sysm.units}
    return Plan(list(notes), list(states), list(results), jobs, res, dl)


def check(state_words, result_words, p: Plan, where: str = "") -> None:
    """The state and result messages against the reference: counts first, then every field."""
    from examples.aoa_detect.schemas import ResultMsg, StateMsg

    if len(state_words) != len(p.notes):
        raise AssertionError(f"{where}{len(state_words)} state messages for {len(p.notes)} notifications")
    got = sorted((int(m.tx_id), int(m.channel), int(m.state)) for m in (
        StateMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
        for w in state_words))
    if got != sorted(p.want_states):
        bad = [(a, b) for a, b in zip(got, sorted(p.want_states)) if a != b][:3]
        raise AssertionError(f"{where}state messages differ from the reference: {bad}")
    if len(result_words) != len(p.want_results):
        raise AssertionError(f"{where}{len(result_words)} result messages, the reference "
                             f"{len(p.want_results)}")
    got = sorted((int(m.channel), int(m.block), int(m.kind), int(m.ell), int(m.p)) for m in (
        ResultMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
        for w in result_words))
    if got != sorted(p.want_results):
        raise AssertionError(f"{where}result messages differ from the reference")


def ctl_system(n_search: int = 2, n_check: int = 2, *, C: int = 8, _dry: bool = False):
    """The system (the module docstring), as ``HwSystem(sim, dut)`` at *C* channels (every one notified
    once a round); *_dry*: the dry run's (the stand-ins on the rule, no bundles)."""
    from examples.aoa_detect.controller import UNIT_LINK_DEPTH, controller_device
    from examples.aoa_detect.unit_script import UnitScript
    from examples.aoa_detect.units import PLATFORM
    from waveflow.calib.fixtures.bram_window_contention import TimedSink
    from waveflow.hw.clock import Clock
    from waveflow.hw.hw_system import DutTop, HwSystem
    from waveflow.hw.interface import StreamIF
    from waveflow.simulation.simulation import Simulation
    from waveflow.simulation.stream_tb import StreamDriver
    from waveflow.utils.burst_io import write_burst_bundle

    notes, _states, _results = script(C)
    p = None if _dry else plan(n_search, n_check, C)
    sim = Simulation()
    clk = Clock(freq=FREQ)
    dev = controller_device(n_search, n_check, C)(name="ctl", sim=sim, clk=clk, platform_dir=PLATFORM)

    def link(nm, master, slave, depth=None):
        i = StreamIF(name=nm, sim=sim, clk=clk, bitwidth=MSG_BW, **({} if depth is None else {"depth": depth}))
        i.bind(ep_name="master", endpoint=master)
        i.bind(ep_name="slave", endpoint=slave)

    cycles = [n.cycle for n in notes]
    notif = StreamDriver(name="notif", sim=sim, bitwidth=MSG_BW, in_bundle="vectors/notif", has_tlast=True,
                         start_gap_cycles=cycles[0], burst_gaps=[b - a - 1 for a, b in zip(cycles, cycles[1:])],
                         accept_bundle="vectors/notif_acc")
    state = TimedSink(name="state", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/state", has_tlast=True,
                      queue_size=64)
    result = TimedSink(name="result", sim=sim, bitwidth=MSG_BW, out_bundle="vectors/result",
                       has_tlast=True, queue_size=64)
    link("notif_if", notif.stream_ep, dev.s_notif, 64)
    link("state_if", dev.m_state, state.stream_ep, 64)
    link("result_if", dev.m_result, result.stream_ep, 64)
    rules = _rule_of(notes, C) if _dry else (None, None)
    units = []
    for tag, n, r in (("a", n_search, rules[0]), ("d", n_check, rules[1])):
        for u in range(n):
            nm = f"{tag}{u}"
            kw = dict(rule=r) if _dry else dict(in_bundle=f"vectors/{nm}_res", expect_bundle=f"vectors/{nm}_exp",
                                                delays=list(p.delays[nm]), out_bundle=f"vectors/{nm}_job",
                                                sent_bundle=f"vectors/{nm}_sent")
            us = UnitScript(name=nm, sim=sim, **kw)
            link(f"{nm}_job_if", getattr(dev, f"m_{tag}job{u}"), us.s_job, UNIT_LINK_DEPTH)
            link(f"{nm}_res_if", us.m_res, getattr(dev, f"s_{tag}res{u}"), UNIT_LINK_DEPTH)
            units.append(us)
    dut = DutTop.of(("ctl_" if C == 8 else f"ctl_c{C}_") + f"{n_search}s{n_check}c", sim, comps=[dev], ifs=[])

    def inputs(root) -> None:
        v = Path(root) / "vectors"
        write_burst_bundle([_rows(_note_msg(n)) for n in notes], v / "notif", word_chunks=2)
        for us in ([] if _dry else units):
            write_burst_bundle([np.asarray(w).reshape(-1, 2) for w in p.results[us.name]],
                               v / f"{us.name}_res", word_chunks=2)
            write_burst_bundle([np.asarray(w).reshape(-1, 2) for w in p.jobs[us.name]],
                               v / f"{us.name}_exp", word_chunks=2)

    def words(sink):
        return [np.asarray(w, dtype=np.uint64).reshape(-1, 2) for w in sink.words]

    def check_run(sysm):
        if p is not None:
            check(words(state), words(result), p, where="pysim: ")
        return sysm

    n_cycles = START + ROUNDS * ROUND_CYCLES + 4000
    sysm = HwSystem(sim, dut, n_cycles=int(n_cycles), inputs=inputs, check=None if _dry else check_run,
                    fresh=lambda: ctl_system(n_search, n_check, C=C, _dry=_dry))
    sysm.clk, sysm.device, sysm.units, sysm.notif, sysm.state, sysm.result = clk, dev, units, notif, state, result
    sysm.plan = p
    return sysm


def _types(unit: str):
    from examples.aoa_detect.schemas import ArrivalJob, ArrivalResult, DepartureJob, DepartureResult

    return (ArrivalJob, ArrivalResult) if unit.startswith("a") else (DepartureJob, DepartureResult)


def _msg(cls, w):
    return cls().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)


def rtl_latencies(work, sysm) -> dict:
    """The same at RTL, from the run's recordings: the driver's acceptances, each stand-in's jobs
    (taken) and results (as the DUT took them), the state sink's words."""
    from examples.aoa_detect.schemas import StateMsg
    from waveflow.utils.burst_io import read_burst_bundle

    v = Path(work) / "xsi_run" / "vectors"

    def cyc(name):
        return np.fromfile(v / name / "cycles.bin", dtype=np.uint64).astype(int).tolist()

    acc = cyc("notif_acc")
    sent = {n.tx: a for n, a in zip(sysm.plan.notes, acc)}
    out = {"notif": {}, "result": {}}
    res_sent = {}
    for us in sysm.units:
        Job, Res = _types(us.name)
        for w, c in zip(read_burst_bundle(v / f"{us.name}_job"), cyc(f"{us.name}_job")):
            tx = int(_msg(Job, w).tx_id)
            out["notif"][tx] = c - sent[tx]
        for w, c in zip(read_burst_bundle(v / f"{us.name}_sent"), cyc(f"{us.name}_sent")):
            res_sent[int(_msg(Res, w).tx_id)] = c
    for w, c in zip(read_burst_bundle(v / "state"), cyc("state")):
        m = _msg(StateMsg, w)
        out["result"][int(m.tx_id)] = c - res_sent[int(m.tx_id)]
    return out


def pysim_latencies(sysm) -> dict:
    """pysim (*sysm* run): ``{"notif": [notification sent -> its job at a unit], "result": [result sent
    -> its state message at the sink]}``, in cycles, by ``tx_id``."""
    from examples.aoa_detect.schemas import StateMsg

    notes = sysm.plan.notes
    sent = {n.tx: n.cycle for n in notes}
    out = {"notif": {}, "result": {}}
    res_sent = {}
    for us in sysm.units:
        Job, Res = _types(us.name)
        for w, t in zip(us.jobs, us.arrivals):
            tx = int(_msg(Job, w).tx_id)
            out["notif"][tx] = round(t * FREQ) - sent[tx]
        for w, t in zip(us.results, us.sent):
            res_sent[int(_msg(Res, w).tx_id)] = round(t * FREQ)
    for w, (t, _n) in zip(sysm.state.words, sysm.state.arrivals):
        m = StateMsg().deserialize(np.asarray(w, dtype=np.uint64).reshape(1, -1), word_bw=MSG_BW)
        out["result"][int(m.tx_id)] = round(t * FREQ) - res_sent[int(m.tx_id)]
    return out


__all__ = ["FREQ", "Plan", "check", "ctl_system", "plan", "pysim_latencies", "rtl_latencies", "rule",
           "script"]
