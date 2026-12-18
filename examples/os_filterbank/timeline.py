"""timeline.py -- the filter bank's pysim run on the ``test`` scenario, as a timeline.

Runs the bank (``os_filterbank.OsFilterBank``) with every stream block timed on the packaged platform, as
``test_pysim_timing_is_within_tolerance_of_the_rtl`` runs it, records its activity, and writes the
interactive timeline (``docs/examples/os_filterbank/timeline.html``) and a band figure of the loop
(``docs/examples/os_filterbank/images/timeline.svg``)::

    python -m examples.os_filterbank.timeline

The example's own stages are timed by their records in ``os_filterbank.CALIB``, each fitted alone at RTL
(Vitis HLS / xsim 2025.1, xczu48dr at 250 MHz).
"""
from __future__ import annotations

from pathlib import Path

import examples.os_filterbank.os_filterbank as fb
from waveflow.hw.harness import harness
from waveflow.utils.activity import ActivityTrace

DOCS = Path(__file__).resolve().parents[2] / "docs" / "examples" / "os_filterbank"
KIND = "test"

#: The band figure's lanes, as the data flows round the loop: the channels in, the arbiter, the FFT,
#: the feedback, the answers out.
LANES = [("ch 0 in", "front0.s_in", "#257de0"),
         ("ch 1 in", "front1.s_in", "#257de0"),
         ("ch 2 in", "front2.s_in", "#257de0"),
         ("into the FFT", "pre.m_x", "#f47230"),
         ("out of the FFT", "fft.rp.m_out", "#f47230"),
         ("feedback", "post.m_fb", "#00b894"),
         ("answers", "post.m_ans", "#7d5ba6"),
         ("statuses", "post.m_st", "#7d5ba6")]


def run(kind: str = KIND):
    """The bank on scenario *kind*, its stream blocks timed on the platform, with activity recorded."""
    from examples.os_filterbank.os_filterbank_build import N_CYCLES
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.streams.timing import PLATFORM

    sysm = harness(fb.OsFilterBank, workload=kind, n_cycles=N_CYCLES[kind])
    dut = sysm.dut()
    for blk in (dut.arb, dut.dmx_ans, dut.dmx_st, dut.dmx_crd):
        blk.platform_dir = packaged_platforms_dir() / PLATFORM
    sysm.sim.record_activity()
    sysm.run()
    return sysm, ActivityTrace.from_sim(sysm.sim)


def _path(tr: ActivityTrace, suffix: str) -> str:
    """The lane whose path ends with *suffix* (the instance names carry the bank's own prefix)."""
    hits = [p for p in tr.paths if p.endswith(suffix)]
    if len(hits) != 1:
        raise KeyError(f"{suffix}: {hits}")
    return hits[0]


def figure(tr: ActivityTrace, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from waveflow.utils.timing import ActivityDiagram

    spec = [(label, tr.lane(_path(tr, p)).cycles(), colour) for label, p, colour in LANES]
    fig, _ax, _ = ActivityDiagram(spec).plot(mode="band", title="The filter bank, test scenario, pysim (calibrated)")
    fig.set_size_inches(10, 3.4)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    from waveflow.viz.timeline import write_timeline

    _sysm, tr = run()
    figure(tr, DOCS / "images" / "timeline.svg")
    write_timeline([tr], DOCS / "timeline.html", title="os_filterbank, test scenario, pysim")
    print(f"wrote {DOCS / 'timeline.html'} and {DOCS / 'images' / 'timeline.svg'}")


if __name__ == "__main__":
    main()
