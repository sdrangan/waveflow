"""F3 of ``plans/ssr_fft.md``, the RTL rung: ``SsrFft`` through csynth and XSI.

The ``ap_ctrl_none`` top that ``composite_top_spec`` derives from the module (12 ``hls::task``s at
L = 64), driven by the BFM harness ``tb_top_spec`` derives from the testbench graph, timed from the
BFMs' capture bundles, for the RFSoC 4x2 at 250 MHz.  Both reorders:

* every frame bit-exact with ``VitisFft``'s golden, and every frame out (the burst drains);
* the frame interval: **L/R exactly** with the ping-pong reorder; L/R + 5 with the SOB pair, whose
  reader re-fires once a frame;
* timing met at 250 MHz on the real top (worst slack >= 0);
* the inverse (ping-pong): the same three -- its golden is the library's inverse arithmetic with
  the exact ``1/L``, and its interval is the forward's, since it is the same pipeline with other ROMs;
* the direction chosen per frame (ping-pong, ``direction="runtime"``): the same three, each frame
  the golden of its own direction (``DIRS``, forward and inverse frames back to back).

Measured 2026-10-05: ping-pong done = 113, 129, ... (interval 16); SOB 115, 135, ... (20).  For
scale: ``VitisFft``, AMD's core as shipped, runs 120 cycles a frame at L = 64.

Builds into a short directory under the repo (csynth fails silently past the Windows path limit) and
re-csynths only when the RTL is missing or stale.  Run: ``pytest tests/dsp/ssr_fft/test_xsi.py -m xsi``.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from waveflow.build.trace_steps import rtl_staleness
from waveflow.dsp.ssr_fft import hls, rtl
from waveflow.dsp.ssr_fft.model import Geometry
from waveflow.toolchain.toolchain import find_vitis_path, find_vivado_path

pytestmark = pytest.mark.xsi

ROOT = Path(__file__).resolve().parents[3] / "work" / "ssr_fft"
L, N_FRAMES = 64, 8
EXPECTED_INTERVAL = {"pingpong": L // 4, "sob": L // 4 + 5}


#: The runtime-direction build's per-frame directions (plans/shared_kernel.md Stage 3).
DIRS = [0, 1, 1, 0, 1]


@pytest.fixture(scope="module", params=[("pingpong", False, "fixed"), ("sob", False, "fixed"),
                                        ("pingpong", True, "fixed"), ("pingpong", False, "runtime")],
                ids=["pingpong", "sob", "pingpong-inverse", "pingpong-runtime"])
def run(request):
    if not (find_vivado_path() and find_vitis_path()):
        pytest.skip("XSI gate prerequisite missing: Vitis HLS + Vivado")
    reorder, inverse, direction = request.param
    suffix = "_inv" if inverse else "_rt" if direction == "runtime" else ""
    root = ROOT / f"L{L}_{reorder}{suffix}"
    root.mkdir(parents=True, exist_ok=True)
    rtl.generate(root, L, n_frames=N_FRAMES, reorder=reorder, inverse=inverse, direction=direction,
                 dirs=DIRS)
    if not (root / f"{rtl.TOP}_proj").is_dir() or rtl_staleness(root, rtl.TOP) is not None:
        rtl.synth(root)
    rtl.run_xsi(root)
    return reorder, inverse, direction, root


def test_every_frame_out_and_bit_exact(run):
    _, inverse, direction, root = run
    dirs = DIRS if direction == "runtime" else None
    assert rtl.check_bits(root, L, N_FRAMES, inverse=inverse, dirs=dirs) == [True] * N_FRAMES


def test_frame_interval(run):
    reorder, _, _, root = run
    done = [f["done"] for f in rtl.frame_times(root, L)]
    assert len(done) == N_FRAMES
    assert set(np.diff(done)) == {EXPECTED_INTERVAL[reorder]}, done


def test_timing_met_at_250_mhz(run):
    _, _, _, root = run
    rpt = (root / f"{rtl.TOP}_proj" / "solution1" / "syn" / "report" / "csynth.rpt").read_text(
        encoding="utf-8")
    slacks = [float(s) for s in re.findall(r"^\s*\|\s*\+ \S+\s*\|\s*\S+\|\s*(-?\d+\.\d+)\|", rpt,
                                           flags=re.M)]
    assert slacks and min(slacks) >= 0, slacks


# --- the buffered commutator (SsrFft(commutator="buffer"), plans/ssr_fft_gap_throughput.md) ------------------

#: Gaps before frames 1 .. 11: back to back, one cycle, a few, up to past a frame (L/R = 16).
BUF_GAPS = [0, 1, 1, 2, 3, 8, 15, 16, 0, 0, 24]
#: fft_corr's critical path at 250 MHz (csynth, Vitis 2025.1): no buffered commutator may exceed it.
CEILING_NS = 2.901


@pytest.fixture(scope="module")
def buffered():
    if not (find_vivado_path() and find_vitis_path()):
        pytest.skip("XSI gate prerequisite missing: Vitis HLS + Vivado")
    root = ROOT / f"L{L}_pingpong_buf"
    root.mkdir(parents=True, exist_ok=True)
    n = len(BUF_GAPS) + 1
    rtl.generate(root, L, n_frames=n, burst_gaps=BUF_GAPS, reorder="pingpong", commutator="buffer")
    if not (root / f"{rtl.TOP}_proj").is_dir() or rtl_staleness(root, rtl.TOP) is not None:
        rtl.synth(root)
    rtl.run_xsi(root)
    return root, n


def test_buffered_every_frame_out_and_bit_exact(buffered):
    root, n = buffered
    assert rtl.check_bits(root, L, n) == [True] * n


def test_buffered_interval_is_l_over_r_plus_the_gap(buffered):
    """The point of the buffered form: a gap of ``g`` costs ``g`` -- the delay line's costs a whole frame."""
    root, n = buffered
    done = [f["done"] for f in rtl.frame_times(root, L)]
    assert len(done) == n
    assert list(np.diff(done)) == [L // 4 + g for g in BUF_GAPS], done


def test_buffered_latency_does_not_depend_on_arrival(buffered):
    """Every frame, whatever the gaps around it, takes the same cycles from its first input beat to its
    last output beat."""
    root, _ = buffered
    assert len({f["done"] - f["in"] for f in rtl.frame_times(root, L)}) == 1


def test_buffered_commutators_meet_the_ceiling(buffered):
    """Every loop at II = 1, and no buffered commutator's estimate above ``fft_corr``'s critical path."""
    root, _ = buffered
    rep = root / f"{rtl.TOP}_proj" / "solution1" / "syn" / "report"
    names = [t.inst for t in hls.task_instances(Geometry(L), reorder="pingpong", commutator="buffer")
             if t.kind == "commutator_buf"]
    assert names
    for name in names:
        xml = next(rep.glob(f"*_{name}_csynth.xml")).read_text(encoding="utf-8")
        assert re.findall(r"<PipelineII>(\d+)</PipelineII>", xml) == ["1"], name
        assert float(re.search(r"<EstimatedClockPeriod>([\d.]+)<", xml).group(1)) <= CEILING_NS, name
