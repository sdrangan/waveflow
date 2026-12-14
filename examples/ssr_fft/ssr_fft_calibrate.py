"""ssr_fft_calibrate.py -- measure ``SsrFft`` configurations at RTL and file each task's latency on a
platform (``waveflow/dsp/ssr_fft/calib.py``; ``plans/ssr_fft_platform_ledger.md`` Stage 2).

    python -m examples.ssr_fft.ssr_fft_calibrate --length 64 256 1024 [--inverse] [--direction runtime]

Per configuration: csynth if stale and a traced XSI run of two frames back to back
(``ssr_fft_gaps.trace_task_hops``; ``--reuse`` reads the trace already in the build's directory), then one
timing record in the platform's module store under the FFT's key.  The packaged ``xczu48dr`` platform by
default (Vitis HLS / xsim 2025.1, 250 MHz).  Ping-pong reorder, the ``RadixWord`` boundary.  A design reads
the record with ``SsrFft(platform_dir=...)``.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from examples.ssr_fft.ssr_fft_gaps import REORDER, hops_root, read_task_hops, trace_task_hops
from waveflow.build.composite_gen import RFSOC4X2_PART, RFSOC4X2_PERIOD_NS
from waveflow.dsp.ssr_fft import calib
from waveflow.dsp.ssr_fft.hls import COMMUTATORS, DEFAULT_COMMUTATOR
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.simulation.simulation import Simulation

TOOL = "Vitis HLS / xsim 2025.1"


def default_platform() -> Path:
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.streams.timing import PLATFORM

    return packaged_platforms_dir() / PLATFORM


def fft_of(length: int, commutator: str, inverse: bool, direction: str) -> SsrFft:
    return SsrFft(name="ssr_fft", sim=Simulation(), L=length, reorder=REORDER, commutator=commutator,
                  inverse=inverse, direction=direction)


def calibrate(length: int, commutator: str = DEFAULT_COMMUTATOR, inverse: bool = False,
              direction: str = "fixed", platform_dir: Path | None = None, reuse: bool = False) -> dict:
    """Trace one configuration (or read its trace, *reuse*) and file its record; return the latencies."""
    platform_dir = Path(platform_dir or default_platform())
    root = hops_root(length, commutator, inverse, direction)
    t = time.time()
    if reuse and any((root / "system").glob("*/*_trace.vcd")):
        hops = read_task_hops(root, length)
    else:
        hops = trace_task_hops(length, commutator, inverse=inverse, direction=direction)
    fft = fft_of(length, commutator, inverse, direction)
    calib.write_record(platform_dir, fft, hops, part=RFSOC4X2_PART, period_ns=RFSOC4X2_PERIOD_NS, tool=TOOL,
                       cost_seconds=round(time.time() - t))
    return calib.latency_from_hops(hops)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--length", type=int, nargs="+", default=[64])
    ap.add_argument("--commutator", default=DEFAULT_COMMUTATOR, choices=COMMUTATORS)
    ap.add_argument("--inverse", action="store_true")
    ap.add_argument("--direction", default="fixed", choices=("fixed", "runtime"))
    ap.add_argument("--platform", type=Path, default=None, help="the platform directory (default: packaged)")
    ap.add_argument("--reuse", action="store_true", help="read the build's existing trace, no XSI run")
    a = ap.parse_args()
    for n in a.length:
        lat = calibrate(n, a.commutator, a.inverse, a.direction, a.platform, a.reuse)
        print(f"L {n} {a.direction}{' inverse' if a.inverse else ''}: {lat}", flush=True)


if __name__ == "__main__":
    main()
