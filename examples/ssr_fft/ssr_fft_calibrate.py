"""ssr_fft_calibrate.py -- measure ``SsrFft`` configurations at RTL and file each one's timing record on a
platform (:mod:`waveflow.dsp.ssr_fft.calibrate`; ``plans/ssr_fft_platform_ledger.md`` Stage 2).

    python -m examples.ssr_fft.ssr_fft_calibrate --length 64 256 1024 [--inverse] [--direction runtime]
    python -m examples.ssr_fft.ssr_fft_calibrate --length 64 --reorder sob     # or --lanes

Per configuration: csynth if stale and a traced XSI run of two frames back to back, in
``work/ssr_fft/`` (:func:`hops_root`; ``--reuse`` reads the trace already there), then one
record in the platform's module store under the FFT's key: the task hops and the csynth estimate and
resources.  The packaged ``xczu48dr`` platform by default (Vitis HLS / xsim 2025.1, 250 MHz).  The ping-pong
reorder and the ``RadixWord`` boundary unless ``--reorder sob`` / ``--lanes``.  A design reads the record with ``SsrFft(platform_dir=...)``, and
``SsrFft(pysim="words")`` its chain's depths.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from waveflow.dsp.ssr_fft import calib
from waveflow.dsp.ssr_fft.calibrate import calibrate, fft_of
from waveflow.dsp.ssr_fft.hls import COMMUTATORS, DEFAULT_COMMUTATOR

REPO = Path(__file__).resolve().parents[2]
default_platform = calib.default_platform

__all__ = ["default_platform", "fft_of", "hops_root", "main"]


def hops_root(length: int, commutator: str = DEFAULT_COMMUTATOR, inverse: bool = False,
              direction: str = "fixed", reorder: str = "pingpong", lanes: bool = False) -> Path:
    """Where a configuration is built and traced: the forward build shares ``ssr_fft_gaps``' root."""
    other = ("_sob" if reorder == "sob" else "") + ("_lanes" if lanes else "")
    if other:
        return REPO / "work" / "ssr_fft" / f"hops_L{length}_{commutator}{other}"
    if not inverse and direction == "fixed":
        return REPO / "work" / "ssr_fft" / f"gaps_L{length}_{commutator}"
    return REPO / "work" / "ssr_fft" / f"hops_L{length}_{commutator}_{'rt' if direction != 'fixed' else 'inv'}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--length", type=int, nargs="+", default=[64])
    ap.add_argument("--commutator", default=DEFAULT_COMMUTATOR, choices=COMMUTATORS)
    ap.add_argument("--inverse", action="store_true")
    ap.add_argument("--direction", default="fixed", choices=("fixed", "runtime"))
    ap.add_argument("--reorder", default="pingpong", choices=("pingpong", "sob"))
    ap.add_argument("--lanes", action="store_true")
    ap.add_argument("--platform", type=Path, default=None, help="the platform directory (default: packaged)")
    ap.add_argument("--reuse", action="store_true", help="read the build's existing trace, no XSI run")
    a = ap.parse_args()
    for n in a.length:
        calibrate(hops_root(n, a.commutator, a.inverse, a.direction, a.reorder, a.lanes), n, a.commutator,
                  a.inverse, a.direction, a.platform, a.reuse, reorder=a.reorder, lanes=a.lanes)
        fft = fft_of(n, a.commutator, a.inverse, a.direction, a.reorder, a.lanes)
        print(f"L {n} {a.direction}{' inverse' if a.inverse else ''}: "
              f"{calib.task_latency(fft, a.platform or default_platform())}", flush=True)


if __name__ == "__main__":
    main()
