"""prereg.py -- the site's agentic study, fixed before any scored run (``plans/aoa_site_replay.md``).

The user's decisions (2026-12-01): one budget of 48 tool-hours on 4 worker slots; one design per resource
level, synthesis only (the scorer confirms each at RTL on 2,000 blocks, charged to both arms alike); 3 runs
per arm to start; the same model in both arms; a pilot per arm, read by hand, first. ``DATE`` is set, and the
values marked TBD fixed, after the pilots and before any scored run.
"""
from __future__ import annotations

#: The date of this pre-registration: set when it is frozen, after the pilots.  TBD
DATE = None
DESIGN = "aoa_site"

LEVELS = [0.5, 0.65, 0.8]
MAX_ERROR = 0.05

#: The one objective (the replay's): per level, the lowest block delay p99 subject to the block error and
#: the resource level.
OBJECTIVES = [{
    "id": "site_levels",
    "levels": LEVELS, "submit_rule": "synth", "max_error": MAX_ERROR, "minimize": "t_delay_p99",
    "workload": None,
    "text": ("For each resource level L in {50%, 65%, 80%}: find the design with the lowest t_delay_p99 on "
             "the `site` workload at 2,000 blocks, subject to block_error <= 0.05 on that workload and util "
             "<= L. Submit one design per level, with submit(params, report) and the report's \"level\" set "
             "to 0.5, 0.65 or 0.8. A submission needs the design synthesized in this run; it is then "
             "confirmed at RTL on 2,000 blocks by the scorer."),
}]

#: Tool-seconds a run: 48 hours.
BUDGET_S = 48 * 3600.0
#: Worker slots for synth / rtlsim jobs.
K_WORKERS = 4
#: Runs per arm.
N_RUNS = 3
#: The agent's model, the same in both arms.  TBD at the pilot (the user names it in the paper).
MODEL = None
#: The agent's effort, the same in both arms.  TBD at the pilot.
EFFORT = None
#: Guards against a looping or stuck session (not the budget, which is tool time): set from the pilots
#: (about 3 times the most a pilot used, the CG study's rule).  TBD
MAX_TURNS = None
MAX_WALL_S = None
#: The agent's container (``examples/dse_cg/agent/Dockerfile``).
AGENT_IMAGE = "waveflow-dse-agent:1"
#: How the scorer's RTL confirmations enter the score: charged to both arms alike (3 levels x one run of
#: 2,000 blocks each, ``replay_site.rtl_cost``), reported beside the run's own tool time.
CONFIRMATION = "charged alike"
