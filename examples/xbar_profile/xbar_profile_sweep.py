"""xbar_profile_sweep.py — every crossbar configuration in ``xbar_profile``: 5 shapes x 2 modes x 2 widths.

Each point is one ``create_ip`` (~30 s), one out-of-context synthesis + place and route (minutes), and
one XSI run (~1 min to build, seconds to simulate), all cached by configuration::

    python -m examples.xbar_profile.xbar_profile_sweep --dry-run      # IP generation only
    python -m examples.xbar_profile.xbar_profile_sweep
    python -m examples.xbar_profile.xbar_profile_sweep --shape 4x4 --resume
    python -m examples.xbar_profile.xbar_profile_table               # the tables, from the store

The records land in the **work-tier** platform ``calib/work/zu7ev_xbar_250mhz`` (untracked), which
is where an exploratory sweep belongs; promoting them into a tracked platform library is a deliberate
step, ``waveflow_calib publish`` (dry-run by default).
"""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

from waveflow.build.sweep import ParamGrid, Stage, SweepRunner, sweep_cli  # noqa: E402

from examples.xbar_profile.xbar_profile import (  # noqa: E402
    CLK_FREQ,
    DATA_WIDTHS,
    MODES,
    PART,
    SHAPES,
)
from examples.xbar_profile.xbar_profile_build import (  # noqa: E402
    PLATFORM,
    PLATFORMS_ROOT,
    build_xbar_profile_dag,
    platform_name,
)

#: Width outermost, so a partial run covers every shape and mode at one width first.
GRID = ParamGrid(dw=DATA_WIDTHS, shape=SHAPES, mode=MODES)

RUNNER = SweepRunner(dag_factory=build_xbar_profile_dag, root_dir=HERE,
                     platform=PLATFORM, platforms_root=PLATFORMS_ROOT,
                     part=PART, clk_freq=CLK_FREQ)

#: One stage: IP, synthesis + place and route, XSI latency, records.  ``--dry-run`` stops after the
#: IP (no license needed, no platform touched).
STAGES = [Stage("records")]
DRY_RUN_STAGES = [Stage("ip", use_platform=False)]


def main(argv: "list[str] | None" = None) -> int:
    # ``--part`` picks the part and with it the work-tier platform (one part a platform), as the
    # single-point build does: ``--part xczu48dr-ffvg1517-2-e`` measures the RFSoC itself, where the
    # Vivado licence covers it.
    import argparse
    import sys

    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--part", default=PART)
    known, rest = pre.parse_known_args(sys.argv[1:] if argv is None else argv)
    RUNNER.part = known.part
    RUNNER.platform = platform_name(known.part)
    return sweep_cli(RUNNER, GRID, description="Sweep axi_crossbar area, timing closure and latency",
                     stages=STAGES, dry_run_stages=DRY_RUN_STAGES, argv=rest,
                     extra_args=[(("--part",), {"default": PART, "help": f"part to measure on "
                                                f"(default {PART}, a stand-in for the RFSoC)"})])


if __name__ == "__main__":
    raise SystemExit(main())
