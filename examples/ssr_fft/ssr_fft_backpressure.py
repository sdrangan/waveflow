"""ssr_fft_backpressure.py -- ``SsrFft`` behind a stalling sink, at RTL and in pysim.

    python -m examples.ssr_fft.ssr_fft_backpressure --stall 0 25 50 75
    python -m examples.ssr_fft.ssr_fft_backpressure --stall 25 50 --random-gaps
    python -m examples.ssr_fft.ssr_fft_backpressure --direction runtime --stall 0 50 --random-gaps

``plans/ssr_fft_gap_throughput.md`` (the ``os_filterbank`` residual).  ``L = 64`` by default, buffered
commutators, ping-pong reorder, the ``RadixWord`` boundary; frames back to back or ``ssr_fft_gaps``'s random
gaps; the sink drops TREADY on a seeded fraction of cycles (``StandInPolicy``'s ``stall_pct``).  Per run, from
the BFMs' records: the cycle of every input and output beat (and, for ``--direction runtime``, every direction
word), counted from the first input beat; the words in flight (inputs taken less outputs given) at their peak;
each frame's last input and output beat.  These are what ``tests/dsp/ssr_fft/test_chain.py`` replays through
the word-level chain (:mod:`waveflow.dsp.ssr_fft.chain`).  pysim runs the same scenario (``"tasks"`` and
``"words"``): its sink only approximates a stall policy (a delay per burst), so its numbers here show what an
unstalled FFT input looks like, not a comparison.  Records ``backpressure.json`` beside this file.  Vitis HLS /
xsim 2025.1, ``xczu48dr`` at 250 MHz.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from datetime import date
from pathlib import Path

import numpy as np

from waveflow.build.trace_steps import rtl_staleness
from waveflow.dsp.ssr_fft import rtl

from .ssr_fft_gaps import REPO, random_gaps

HERE = Path(__file__).resolve().parent
RECORD = HERE / "backpressure.json"
N_FRAMES = 24
SEED = 7
DIRS = [0, 1, 1, 0]
COMMUTATOR = "buffer"


def work_root(length: int, direction: str) -> Path:
    return REPO / "work" / "ssr_fft" / (f"gaps_L{length}_{COMMUTATOR}" if direction == "fixed"
                                        else f"bp_L{length}_{direction}")


def scenario(length: int, direction: str, stall: int, gaps: list[int]) -> dict:
    return dict(n_frames=N_FRAMES, burst_gaps=gaps, reorder="pingpong", commutator=COMMUTATOR,
                direction=direction, dirs=DIRS, sink_stall_pct=stall, stall_seed=SEED)


def rtl_run(length: int, direction: str, stall: int, gaps: list[int]) -> dict:
    """Generate, csynth only if the RTL is missing or stale, run under XSI; the beats."""
    root = work_root(length, direction)
    root.mkdir(parents=True, exist_ok=True)
    rtl.generate(root, length, **scenario(length, direction, stall, gaps))
    if not (root / f"{rtl.TOP}_proj").is_dir() or rtl_staleness(root, rtl.TOP) is not None:
        rtl.synth(root)
    rtl.run_xsi(root)
    ok = rtl.check_bits(root, length, N_FRAMES,
                        dirs=(DIRS * N_FRAMES)[:N_FRAMES] if direction == "runtime" else None)
    b = rtl.capture_beats(root)
    ins, outs = np.asarray(b["s_in"]), np.asarray(b["m_out"])
    t = np.arange(1, max(ins.max(), outs.max()) + 1)
    flight = np.searchsorted(ins, t, side="right") - np.searchsorted(outs, t, side="right")
    nw = length // 4
    r = {"bits_exact": bool(len(ok) == N_FRAMES and all(ok)),
         "in_done": [int(ins[(k + 1) * nw - 1] - ins[0]) for k in range(N_FRAMES)],
         "out_done": [int(outs[(k + 1) * nw - 1] - ins[0]) for k in range(N_FRAMES)],
         "max_in_flight": int(flight.max()),
         "first_in_cycle": int(ins[0]),
         "in_beats": [int(x - ins[0]) for x in ins], "out_beats": [int(x - ins[0]) for x in outs]}
    dcyc = rtl.vectors_dir(root) / "s_dir_acc" / "cycles.bin"
    if direction == "runtime":
        r["dir_beats"] = [int(x - ins[0]) for x in np.fromfile(dcyc, dtype="<u8").astype(int)]
    return r


def pysim_run(length: int, direction: str, stall: int, gaps: list[int], mode: str) -> dict:
    """The same scenario in pysim (``SsrFft(pysim=mode)``): each frame's input taken (the driver's write
    returned) and its output received, in cycles from the first input."""
    from waveflow.dsp.ssr_fft.testbench import SsrFftTB, pysim_frame_cycles, write_scenario
    from waveflow.simulation.simulation import Simulation

    with tempfile.TemporaryDirectory() as tmp:
        kw = scenario(length, direction, stall, gaps)
        kw.pop("n_frames")
        tb = SsrFftTB(name="tb", sim=Simulation(), root=Path(tmp), length=length, n_frames=N_FRAMES,
                      pysim=mode, **kw)
        write_scenario(Path(tmp), tb.n_frames, tb.length, lanes=False, **tb.config)
        ep, taken = tb.drivers[0].stream_ep, []
        write = ep.write

        def timed_write(words, *a, **k):
            yield from write(words, *a, **k)
            taken.append(ep.env.now / tb.clk.period)

        ep.write = timed_write
        tb.sim.run_sim()
        out = pysim_frame_cycles(tb)
    t0 = taken[0] - (length // 4 - 1)            # the first frame's first word
    return {"in_done": [round(x - t0) for x in taken], "out_done": [round(x - t0) for x in out]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--length", type=int, default=64)
    ap.add_argument("--direction", default="fixed", choices=("fixed", "runtime"))
    ap.add_argument("--stall", type=int, nargs="+", default=[0, 25, 50, 75])
    ap.add_argument("--random-gaps", action="store_true",
                    help="frames apart by ssr_fft_gaps's random gaps (a third 0, the rest 1 .. 2L/R), not back to back")
    a = ap.parse_args()
    data = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {"runs": {}}
    n = a.length
    gaps = random_gaps(n, N_FRAMES) if a.random_gaps else [0] * (N_FRAMES - 1)
    for s in a.stall:
        r = rtl_run(n, a.direction, s, gaps)
        key = (f"L{n}_{COMMUTATOR}" + ("_runtime" if a.direction == "runtime" else "") + f"_stall{s}"
               + ("_rgaps" if a.random_gaps else ""))
        data["runs"][key] = {"L": n, "commutator": COMMUTATOR, "direction": a.direction, "dirs": DIRS,
                             "stall_pct": s, "seed": SEED, "gaps": gaps,
                             "tools": "Vitis HLS / xsim 2025.1", "date": date.today().isoformat(), "rtl": r,
                             "pysim": {m: pysim_run(n, a.direction, s, gaps, m) for m in ("tasks", "words")}}
        data["runs"] = dict(sorted(data["runs"].items()))
        RECORD.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        print(f"{key}: bits {r['bits_exact']}, RTL max in flight {r['max_in_flight']} words "
              f"({r['max_in_flight'] / (n // 4):.1f} frames)", flush=True)


if __name__ == "__main__":
    main()
