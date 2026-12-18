"""
activity_overlay.py - pysim beside RTL, lane for lane, on a real waveform.

The polynomial accelerator of ``examples/stream_inband`` runs its ``early_tlast_vcd`` scenario in pysim
with activity recorded (``sim.record_activity()``; nothing in the model is annotated).  The same
scenario's committed cosim waveform (``examples/stream_inband/vcd/error_path.vcd``, Vitis 2024.1) is
read into the same lanes: each stream port's transfers, framed into the messages pysim logged, and each
declared timed phase's spans -- pysim pairing the events, the RTL timing them.  The RTL is aligned on the
first input transfer, and each pysim lane is drawn above its RTL twin.

No toolchain is needed: the waveform is committed.

Usage
-----
Run from the repository root to regenerate the docs asset::

    python examples/snippets/timing/activity_overlay.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EX = ROOT / "examples" / "stream_inband"
VCD = EX / "vcd" / "error_path.vcd"
SCOPE = "apatb_poly_top.AESL_inst_poly"
SCENARIO = "early_tlast_vcd"
_DEFAULT_OUTPUT_DIR = ROOT / "docs" / "guide" / "_static" / "timing"

#: One colour per stage: the input, the header's response, the samples' latency and fill, the output.
C_IN, C_HDR, C_LAT, C_FILL, C_OUT = "#4C78A8", "#B279A2", "#F58518", "#E45756", "#54A24B"
SPEC = [("s_in", "poly_accel.s_in", C_IN),
        ("hdr: resp_time", "poly_accel.hdr.resp_time", C_HDR),
        ("samples: latency", "poly_accel.samples.latency", C_LAT),
        ("samples: fill_time", "poly_accel.samples.fill_time", C_FILL),
        ("m_out", "poly_accel.m_out", C_OUT)]


def poly_traces(data_dir: Path):
    """``(pysim, rtl)`` activity traces of the scenario, the RTL aligned to pysim."""
    from examples.stream_inband import scenarios as S
    from examples.stream_inband.poly import PolyAccel, PolyTB, connect
    from waveflow.calib.phases import rtl_xfers, stream_ports
    from waveflow.hw.clock import Clock
    from waveflow.simulation.simulation import Simulation
    from waveflow.utils.activity import ActivityTrace
    from waveflow.utils.burst_io import read_bursts

    S.write_scenarios(data_dir, 32)
    sim = Simulation()
    sim.record_activity()
    clk = Clock(freq=100e6)
    a = PolyAccel(name="poly_accel", sim=sim, clk=clk)
    tb = PolyTB(name="poly_tb", sim=sim, stimulus=data_dir / SCENARIO / "in", word_bw=32,
                n_out=len(read_bursts(data_dir / SCENARIO / "expected")))
    connect(sim, tb, a, clk)
    sim.run_sim()
    pysim = ActivityTrace.from_sim(sim)
    beats: dict = {}
    rows = rtl_xfers(VCD, a, SCOPE, ports=stream_ports(a), beats=beats)
    rtl = ActivityTrace.from_rtl_rows([a], rows, clock_hz=pysim.clock_hz, beats=beats).aligned_to(pysim)
    return pysim, rtl


def save_overlay_figure(output_dir: str | Path) -> list[Path]:
    import tempfile

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from waveflow.utils.activity import pair_lanes
    from waveflow.utils.timing import ActivityDiagram

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pysim, rtl = poly_traces(Path(tmp))
    lanes = pair_lanes(pysim, rtl, SPEC)
    fig, _ax, _ = ActivityDiagram(lanes).plot(
        mode="beat", trange=(0, 110), fig_width=10, fig_height=4.6,
        title="poly, two commands: each pysim lane above its RTL twin (cosim, Vitis 2024.1)")
    out = output_dir / "activity_overlay.png"
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return [out]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate the pysim-vs-RTL activity figure.")
    parser.add_argument("--output", default=str(_DEFAULT_OUTPUT_DIR),
                        help=f"Directory to write the figure into (default: {_DEFAULT_OUTPUT_DIR})")
    args = parser.parse_args()
    for p in save_overlay_figure(args.output):
        print(f"Saved: {p}")
