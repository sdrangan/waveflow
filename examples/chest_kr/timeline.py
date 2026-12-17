"""timeline.py -- the timed pysim's run, what it says, and the timeline to explore (steps C4 and C6).

Runs the estimator (``chest.ChestEst``) on the ``stream`` scenario (four Munich slots back to back) for
each FIR size of :data:`P_SWEEP`, and reports per size: the latency from the DMRS symbol's last word to
the estimate's last word, whether the FIR keeps up with the slots, and how many data symbols the
equalizer must hold until the estimate is out.  Writes ``figures/latency.csv``, the run at the default
size as an activity trace (``figures/stream.activity.json``), its interactive timeline
(``figures/timeline.html``) and a band figure (``figures/timeline.svg``); and, once the estimator's ``test``
run has been traced at RTL (``chest_build --through trace_activity``), one slot with each pysim lane above
its RTL twin (``figures/timeline_rtl.svg``, ``figures/timeline_rtl.html``)::

    python -m examples.chest_kr.timeline

**The timing.**  At P = 8 each stage's phases are calibrated: fitted alone at RTL in the stage's calibration
shell, filed in ``chest.CALIB`` (Vitis HLS / xsim 2025.1).  The other sizes of the sweep have no record, so
their FIR is timed by the seeds (``chest.SEEDS``: a pipeline depth assumed) -- for them the timing is still
a plan.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from examples.chest_kr import chest as ch
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.utils.activity import ActivityTrace

FIGURES = Path(__file__).resolve().parent / "figures"
#: The estimator's ``test`` run traced at RTL, with pysim's run beside it (``chest_build``'s
#: ``trace_activity``: ``activity_pysim.json``, ``activity_rtl.json``).
TRACE_RUN = Path(__file__).resolve().parent / "xsi_work" / "trace_chest_est_top"
P_SWEEP = (4, 6, 8, 16)
P_DEFAULT = 8
KIND = "stream"


def run(p: int = P_DEFAULT, kind: str = KIND):
    """The estimator with *p* complex MACs a cycle on scenario *kind*, run with its activity recorded."""
    sysm = harness(ch.ChestEst(name="chest_est", sim=Simulation(), macs_per_cycle=p), workload=kind)
    sysm.sim.record_activity()
    sysm.run()
    return sysm, ActivityTrace.from_sim(sysm.sim)


def summary(tr: ActivityTrace) -> list[dict]:
    """Per slot: the DMRS symbol's last word in, the estimate's last word out, the latency between them,
    and the data symbols that have arrived by then (the equalizer's buffer, in symbols)."""
    dmrs = [s[1] for s in tr.lane("rx.m_p").spans]                      # the pilots leave as the symbol ends
    h = [s[1] for i, s in enumerate(tr.lane("fir.m_out").spans) if i % 2 == 1]   # Resp, then H
    data = [s[1] for s in tr.lane("rx.m_d").spans]
    nd = len(ch.data_symbols())
    rows = []
    for i, (t_d, t_h) in enumerate(zip(dmrs, h)):
        own = data[i * nd:(i + 1) * nd]
        rows.append({"slot": i + 1, "dmrs_end": t_d, "h_end": t_h, "latency": t_h - t_d,
                     "held": int(np.sum(np.array(data) <= t_h)) - i * nd if own else 0})
    return rows


def sweep(ps=P_SWEEP) -> list[dict]:
    out = []
    for p in ps:
        sysm, tr = run(p)
        rows = summary(tr)
        # The FFTs cannot be held: the input's last word later than its slot's end means samples lost.
        n_slots = len(rows)
        late = tr.lane("rx.s_in").spans[-1][1] - n_slots * ch.SLOT_CYCLES
        out.append({"P": p, "cycles_per_subcarrier": sysm.dut().fir.ii,
                    "latency_max": max(r["latency"] for r in rows),
                    "latency_max_ms": max(r["latency"] for r in rows) / ch.CLOCK_HZ * 1e3,
                    "meets_slot": max(r["latency"] for r in rows) <= ch.SLOT_CYCLES,
                    "input_delayed_cycles": round(late),
                    "data_symbols_held": max(r["held"] for r in rows)})
        print(out[-1], flush=True)
    return out


def figure(tr: ActivityTrace, path: Path) -> None:
    """The run as bands: the input, the pilots, the data out, the FIR's phases and the estimate."""
    import matplotlib

    matplotlib.use("svg")
    import matplotlib.pyplot as plt

    from waveflow.utils.timing import ActivityDiagram

    plt.rcParams["svg.hashsalt"] = "chest_kr"
    # The dataviz palette's categorical slots, one per stage: rx blue, fir orange, the links aqua.
    lanes = [("rx.s_in", "symbols in", "#257de0"),
             ("rx.m_d", "data out", "#257de0"),
             ("rx.m_p", "pilots (LS)", "#00b894"),
             ("fir.s_table", "table", "#00b894"),
             ("fir.fir.fill", "estimate", "#f47230"),
             ("fir.m_status", "status", "#f47230")]
    spec = [(label, tr.lane(p).cycles(), colour) for p, label, colour in lanes]
    fig, _ax, _ = ActivityDiagram(spec).plot(mode="band", title="Four Munich slots, P = 8 (timing: calibrated at RTL)")
    fig.set_size_inches(10, 3.4)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


#: The lanes of :func:`rtl_figure`, pysim above RTL, one colour a stage: rx blue, the pilot link aqua,
#: fir orange.
RTL_LANES = [("symbols in", "rx.s_in", "#257de0"),
             ("data out", "rx.m_d", "#257de0"),
             ("pilots, rx out", "rx.m_p", "#00b894"),
             ("pilots, fir in", "fir.s_p", "#00b894"),
             ("estimate", "fir.m_out", "#f47230"),
             ("status", "fir.m_status", "#f47230")]


def _messages(tr: ActivityTrace, label: str, path: str, colour: str) -> tuple:
    """A lane as its messages, each from its first handshake to its last: what both runs measure alike.
    (An RTL lane's own cycles are its beats -- the pilots every other cycle, the estimate every 33 -- which
    at a slot's scale are thousands of slivers; the interactive page keeps them.)"""
    spans = tr.lane(path).spans
    cyc = np.concatenate([np.arange(int(a), int(b) + 1) for a, b in spans]) if spans else np.zeros(0, int)
    return label, cyc, colour


def rtl_traces(run: Path = TRACE_RUN) -> tuple[ActivityTrace, ActivityTrace]:
    """The traced ``test`` run's ``(pysim, rtl)`` activity, the RTL aligned to pysim on the first input."""
    return (ActivityTrace.load(run / "activity_pysim.json"), ActivityTrace.load(run / "activity_rtl.json"))


def rtl_figure(run: Path = TRACE_RUN, out: Path = FIGURES) -> list[dict]:
    """Slot 1 of the traced ``test`` run, each pysim lane above its RTL twin, by message
    (``figures/timeline_rtl.svg``), and both runs, every beat, on the interactive timeline
    (``figures/timeline_rtl.html``).  Returns each run's
    :func:`summary`."""
    import matplotlib

    matplotlib.use("svg")
    import matplotlib.pyplot as plt

    from waveflow.utils.timing import ActivityDiagram
    from waveflow.viz.timeline import write_timeline

    pysim, rtl = rtl_traces(run)
    end = summary(rtl)[0]["h_end"]
    plt.rcParams["svg.hashsalt"] = "chest_kr_rtl"
    lanes = [_messages(tr, f"{label} ({who})", path, colour) for label, path, colour in RTL_LANES
             for who, tr in (("pysim", pysim), ("RTL", rtl))]
    fig, _ax, _ = ActivityDiagram(lanes).plot(
        mode="band", trange=(0, end + 2_000),
        title="One street-canyon slot, P = 8: pysim (calibrated) above RTL (Vitis 2025.1)")
    fig.set_size_inches(10, 4.6)
    out.mkdir(exist_ok=True)
    fig.savefig(out / "timeline_rtl.svg", bbox_inches="tight")
    plt.close(fig)
    write_timeline([pysim, rtl], out / "timeline_rtl.html",
                   title="chest_kr: the test scenario, pysim (calibrated) and RTL (Vitis 2025.1), P = 8")
    return [summary(pysim), summary(rtl)]


def main() -> None:
    from waveflow.viz.timeline import write_timeline

    FIGURES.mkdir(exist_ok=True)
    rows = sweep()
    with (FIGURES / "latency.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})
    _sysm, tr = run(P_DEFAULT)
    tr.save(FIGURES / "stream.activity.json")
    write_timeline([tr], FIGURES / "timeline.html", title="chest_kr: four Munich slots, P = 8 (timing: calibrated at RTL)")
    figure(tr, FIGURES / "timeline.svg")
    for r in summary(tr):
        print(r)
    if (TRACE_RUN / "activity_rtl.json").exists():
        for name, rows in zip(("pysim", "RTL"), rtl_figure()):
            print(name, rows)
    else:
        print(f"no traced RTL run in {TRACE_RUN}: python -m examples.chest_kr.chest_build --through trace_activity")


if __name__ == "__main__":
    main()
