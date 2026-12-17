"""timeline.py -- the timed pysim's run, what it says, and the timeline to explore (step C4).

Runs the estimator (``chest.ChestEst``) on the ``stream`` scenario (four Munich slots back to back) for
each FIR size of :data:`P_SWEEP`, and reports per size: the latency from the DMRS symbol's last word to
the estimate's last word, whether the FIR keeps up with the slots, and how many data symbols the
equalizer must hold until the estimate is out.  Writes ``figures/latency.csv``, the run at the default
size as an activity trace (``figures/stream.activity.json``), its interactive timeline
(``figures/timeline.html``) and a band figure (``figures/timeline.svg``)::

    python -m examples.chest_kr.timeline

**The timing is a plan** (``chest.SEEDS``): the links at a word a cycle, the FIR at ``ceil(4 x 65 / P)``
cycles a subcarrier, pipeline depths assumed.  No RTL exists yet.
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
    fig, _ax, _ = ActivityDiagram(spec).plot(mode="band", title="Four Munich slots, P = 8 (timing: a plan, no RTL yet)")
    fig.set_size_inches(10, 3.4)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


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
    write_timeline([tr], FIGURES / "timeline.html", title="chest_kr: four Munich slots, P = 8 (timing: a plan)")
    figure(tr, FIGURES / "timeline.svg")
    for r in summary(tr):
        print(r)


if __name__ == "__main__":
    main()
