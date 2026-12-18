"""The matched filter's pysim timeline: the ``steady`` workload (four frames of 256 samples at eight
antennas, ``VLMAX 64``) run in pysim with its activity recorded, drawn as an interactive page.

    python -m examples.vecunit_mf.mf_timeline        # -> docs/examples/vecunit_mf/timeline.html

Each lane is a stream or queue of the unit (the load, execute and store tasks) or a harness stand-in;
the page is ``docs/examples/vecunit_mf/pysim.md``'s figure.  The run's statuses and the interval
between them are printed: pysim's cycles a frame, timed by the vector unit's calibrated models.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from examples.vecunit_mf.mf_unit import MfVecUnit
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.utils.activity import ActivityTrace

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "docs" / "examples" / "vecunit_mf" / "timeline.html"
KIND = "steady"


def run(kind: str = KIND):
    """The matched-filter unit as built, on workload *kind*, with its activity recorded."""
    unit = MfVecUnit(name="vecunit", sim=Simulation())
    sysm = harness(unit, workload=kind, n_cycles=10**6)
    sysm.write_scenario(tempfile.mkdtemp())
    sysm.sim.record_activity()
    sysm.run()
    return sysm, unit, ActivityTrace.from_sim(sysm.sim)


def status_cycles(tr: ActivityTrace) -> list[float]:
    """The cycle each job's status left the execute task: the end of each transfer on its
    ``m_status`` lane."""
    return [b for _a, b in tr.lane("vecunit.exec.m_status").spans]


def main(argv=None) -> int:
    from waveflow.viz.timeline import write_timeline

    sysm, unit, tr = run()
    write_timeline([tr], OUT, title="vecunit_mf: four frames of 256 samples at 8 antennas, VLMAX 64 (pysim)")
    cyc = status_cycles(tr)
    print("statuses at", [round(c) for c in cyc])
    print("intervals", [round(b - a) for a, b in zip(cyc, cyc[1:])])
    print("written", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
