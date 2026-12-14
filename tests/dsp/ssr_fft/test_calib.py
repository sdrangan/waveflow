"""``SsrFft``'s measured timing on a platform (``waveflow/dsp/ssr_fft/calib.py``,
``plans/ssr_fft_platform_ledger.md`` Stage 2): the packaged ``xczu48dr`` records, read by
``SsrFft(platform_dir=...)``, put pysim on the RTL's cycle frame by frame -- against the RTL frame times
``examples/ssr_fft/gaps.json`` recorded (Vitis HLS / xsim 2025.1, 250 MHz), back to back and at random gaps.
No vendor tools."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from examples.ssr_fft.ssr_fft_calibrate import default_platform, fft_of
from waveflow.dsp.ssr_fft import calib
from waveflow.dsp.ssr_fft.testbench import pysim_frame_cycles, run_pysim

GAPS = Path(__file__).resolve().parents[3] / "examples" / "ssr_fft" / "gaps.json"
#: The configurations filed on the packaged platform: (L, inverse).
MEASURED = [(16, False), (64, False), (256, False), (1024, False), (4096, False), (1024, True)]


@pytest.mark.parametrize("length,inverse", MEASURED)
def test_the_platform_has_a_record_for_each_measured_configuration(length, inverse):
    fft = fft_of(length, "buffer", inverse, "fixed")
    lat = calib.task_latency(fft, default_platform())
    assert set(lat) == {t.task.inst for t in fft.tasks}            # every task measured
    # a stage is its csynth pipeline depth less one: 2 for the last (no rotation), 3 or 4 otherwise
    stages = [lat[t.task.inst] for t in fft.tasks if t.task.kind == "stage"]
    assert stages[-1] == 2 and all(s in (3, 4) for s in stages[:-1])


@pytest.mark.parametrize("length", [16, 64, 256, 1024])
@pytest.mark.parametrize("run", ["back_to_back", "random"])
def test_measured_latencies_put_pysim_on_the_rtl_cycle_every_frame(length, run, tmp_path):
    """Every frame's last output beat, pysim with the platform's record against the RTL's: equal. (The
    analytic latencies are -1 at L = 256 and -3 at 1024.)"""
    r = json.loads(GAPS.read_text(encoding="utf-8"))["runs"][f"L{length}_buffer"]
    rec = r["const"]["0"] if run == "back_to_back" else r["random"]
    tb = run_pysim(tmp_path, length=length, n_frames=len(rec["gaps"]) + 1, burst_gaps=list(rec["gaps"]),
                   reorder="pingpong", commutator="buffer", platform_dir=default_platform())
    assert [round(float(x)) for x in pysim_frame_cycles(tb)] == rec["done"]


def test_an_unmeasured_configuration_is_refused(tmp_path):
    """A platform without this configuration's record: refused, naming the command that measures it."""
    from waveflow.dsp.ssr_fft.hw import SsrFft
    from waveflow.simulation.simulation import Simulation

    with pytest.raises(LookupError, match="ssr_fft_calibrate"):
        SsrFft(name="f", sim=Simulation(), L=64, reorder="pingpong", platform_dir=tmp_path)


def test_the_key_is_the_hardware_not_the_pysim():
    from waveflow.dsp.ssr_fft.hw import SsrFft
    from waveflow.simulation.simulation import Simulation

    keys = {calib.identity(SsrFft(name="f", sim=Simulation(), L=64, reorder="pingpong", pysim=p)).key
            for p in ("tasks", "flat")}
    assert len(keys) == 1
    assert calib.identity(fft_of(64, "buffer", True, "fixed")).key not in keys


def test_latency_from_hops():
    hops = [["in_reg", "in", 2], ["tp0", "commutator_buf", 6], ["st0", "stage", 4], ["out", "out", 7]]
    assert calib.latency_from_hops(hops) == {"in_reg": 0, "tp0": 5, "st0": 3, calib.OUT: 6}
