"""run.py -- one agent run of the site's study: ``examples/dse_cg/run_agent.run_one`` with the site's adaptor
(``adaptor.AoaSiteAdaptor``), its replay tables (``g1/``), its objective and its pre-registration (``prereg.py``).

    ( export ANTHROPIC_API_KEY="$(cat ~/.secrets/anthropic_api_key)"
      python -m examples.aoa_detect.dse.agent.run --arm waveflow --pilot --model claude-opus-5-5 --effort high \\
          --max-turns 50 --max-wall-h 0.33 --root ~/sundeep/dse_runs/aoa_site )

The key is set for that one command only (never in a shell that outlives it); ``run_agent`` forwards it into the
agent's container by name and redacts its value from the record.  ``--root`` has no default: the records live
outside the repository, in a directory of the caller's.  A scored run takes every setting from ``prereg.py``, or
from another study's pre-registration module (``--prereg``: the same names, e.g. a budget of its own), which
leaves the site study's frozen one untouched.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    import importlib

    from examples.aoa_detect.dse.agent.adaptor import AoaSiteAdaptor
    from examples.aoa_detect.dse.agent.policy import G1
    from examples.dse_cg.run_agent import run_one

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=("traditional", "waveflow"), required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--root", type=Path, required=True, help="the records' root, outside the repository")
    ap.add_argument("--prereg", default="examples.aoa_detect.dse.agent.prereg",
                    help="the pre-registration module (prereg.py's names)")
    ap.add_argument("--pilot", action="store_true", help="a pilot run: unset settings from the flags")
    ap.add_argument("--model")
    ap.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--budget-h", type=float)
    ap.add_argument("--max-turns", type=int)
    ap.add_argument("--max-wall-h", type=float)
    a = ap.parse_args(argv)
    prereg = importlib.import_module(a.prereg)
    if not a.pilot and any(x is not None for x in (a.model, a.effort, a.budget_h, a.max_turns, a.max_wall_h)):
        ap.error("a scored run takes its settings from prereg.py; --model and the rest are for --pilot")
    over = {"model": a.model, "effort": a.effort, "max_turns": a.max_turns,
            "budget_s": None if a.budget_h is None else a.budget_h * 3600.0,
            "max_wall_s": None if a.max_wall_h is None else a.max_wall_h * 3600.0}
    rec = run_one(a.arm, prereg.OBJECTIVES[0]["id"], a.seed, a.root.expanduser(), a.pilot, over, G1,
                  design=AoaSiteAdaptor(), prereg=prereg)
    r = json.loads((rec / "record.json").read_text())
    print(r["void"] or "ok", rec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
