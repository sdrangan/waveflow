"""``SsrFft(pysim="words")``: the word-level chain inside pysim -- bit-exact, and on the RTL's beats.

The chain itself is checked beat for beat against the RTL in ``test_chain.py``; here it runs inside the
pysim testbench, coupled to its streams a frame at a time.  With a polite sink its every input and output beat
must be the RTL's (``examples/ssr_fft/backpressure.json``, Vitis HLS / xsim 2025.1).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.dsp.ssr_fft.testbench import SsrFftTB, golden, pysim_output, write_scenario
from waveflow.simulation.simulation import Simulation

RECORD = Path(__file__).resolve().parents[3] / "examples" / "ssr_fft" / "backpressure.json"
RUNS = json.loads(RECORD.read_text(encoding="utf-8"))["runs"] if RECORD.exists() else {}


def run_words(tmp_path, n_frames=24, gaps=(), direction="fixed", dirs=(0, 1, 1, 0), lanes=False,
              reorder="pingpong"):
    """The testbench with ``pysim="words"``; the chain's beats (cycles) recorded as it steps (with *lanes*,
    the four lanes' common beats)."""
    tb = SsrFftTB(name="tb", sim=Simulation(), root=Path(tmp_path), length=64, n_frames=n_frames,
                  burst_gaps=list(gaps), reorder=reorder, pysim="words", direction=direction,
                  dirs=list(dirs), lanes=lanes)
    write_scenario(Path(tmp_path), tb.n_frames, tb.length, lanes=lanes, **tb.config)
    ch, per, ins, outs = tb.dut._chain, tb.clk.period, [], []
    step = ch.step

    def logged(*a):
        took, gave = step(*a)
        t = round(tb.sim.env.now / per)
        if took:
            ins.append(t)
        if gave:
            outs.append(t)
        return took, gave

    ch.step = logged
    tb.sim.run_sim()
    return tb, ins, outs


def frames_equal(got, want) -> bool:
    return len(got) == len(want) and all(np.array_equal(g[0], w[0]) and np.array_equal(g[1], w[1])
                                         for g, w in zip(got, want))


@pytest.mark.parametrize("build", ({}, {"lanes": True}, {"reorder": "sob"}))
@pytest.mark.parametrize("gaps", [(), (0, 5, 0, 33, 16, 1, 0)])
def test_words_is_bit_exact(tmp_path, gaps, build):
    n = len(gaps) + 1 if gaps else 8
    tb, _, _ = run_words(tmp_path, n_frames=n, gaps=gaps, **build)
    assert frames_equal(pysim_output(tb), golden(n, 64))


def test_words_runtime_direction_is_bit_exact(tmp_path):
    dirs = [0, 1, 1, 0]
    tb, _, _ = run_words(tmp_path, n_frames=8, gaps=(0, 3, 0, 20, 0, 0, 1), direction="runtime", dirs=dirs)
    assert frames_equal(pysim_output(tb), golden(8, 64, dirs=(dirs * 2)[:8]))


@pytest.mark.parametrize("key", ("L64_buffer_stall0", "L64_buffer_lanes_stall0", "L64_buffer_sob_stall0"))
def test_words_beats_are_the_rtl_beats(tmp_path, key):
    """Back to back, a polite sink: every input and output beat on the RTL's cycle, counted from the first
    input beat (RadixWord ports, the four-lane port group, the stream-of-blocks reorder)."""
    if key not in RUNS:
        pytest.skip("examples/ssr_fft/backpressure.json not present")
    rec = RUNS[key]["rtl"]
    _, ins, outs = run_words(tmp_path, lanes=RUNS[key].get("lanes", False),
                             reorder=RUNS[key].get("reorder", "pingpong"))
    assert [x - ins[0] for x in ins] == rec["in_beats"]
    assert [x - ins[0] for x in outs] == rec["out_beats"]


def test_words_refuses_a_build_not_measured():
    with pytest.raises(ValueError, match="measured"):
        SsrFft(name="f", sim=Simulation(), L=64, inverse=True, reorder="pingpong", pysim="words")
    with pytest.raises(ValueError, match="measured"):
        SsrFft(name="f", sim=Simulation(), L=256, reorder="sob", pysim="words")
