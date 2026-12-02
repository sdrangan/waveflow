# Plan: the agentic DSE study at scale

**For:** a collaborator's agent infrastructure (many agents, a large API budget), starting from a fresh clone.
**Status:** proposal, 2026-12-01. Everything here runs on the **replay**, with no FPGA tools. The results so far,
and what they do not show yet, are in `docs/evaluation/agentic_dse/index.md`; read it first.

## The question

Does an agent explore a hardware design space better with Waveflow's simulator (pysim) than with the
traditional tools alone (the algorithm's bit-exact model, HLS estimates, synthesis, RTL simulation)? Better
means a better design within a budget of tool time, or the same design with less tool time.

The pilots so far answer only "faster". On this space both arms reach the optimum at the pre-registered
budget, and the Waveflow arm uses 2.1 times less tool time (one pilot each; 1.1 to 3.5 times on an earlier
space). With one run per arm per objective, that is anecdote, not statistics. A large agent budget turns it
into curves with confidence intervals, and can find where the arms part.

## What runs where

| | where | needs |
|---|---|---|
| an agent run (both arms) | any Linux machine | Docker, Python 3.12, the repository, an Anthropic API key |
| scoring a run, the optimizer replay, the figures | anywhere | Python |
| the fast tests | anywhere | Python (`pytest -m "not vitis and not xsi and not gem5 and not sionna"`) |
| a design outside the 648, a new trace or seed, ground truth at RTL | the lab machine | Vitis HLS, Vivado and xsim 2025.1 and their licence (not needed for anything below) |
| a new site or scene | a machine with Sionna RT (a GPU helps) | `pip install -e ".[sionna]"` (only for E6) |

The replay answers every tool call (golden, pysim, calibration, synthesis, RTL simulation, submission) from
tables measured once, `examples/aoa_detect/dse/agent/g1/`. It charges each call its measured tool time on a
simulated clock with 4 worker slots, so a run that spends 48 tool-hours takes 1 to 4 minutes. The scorer
(`examples/aoa_detect/dse/agent/score.py`) confirms each submission from the same tables.

## Setup (once)

1. **The repository** is public: `git clone https://github.com/sdrangan/waveflow` and work from `main`. It is
   under the Waveflow Research License (`LICENSE`).
2. **Python:** `python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev,dse]"`. The `dse`
   extra pins `claude-agent-sdk==0.2.179` (it bundles Claude Code 2.1.319, the agent every run uses) and
   `optuna==5.1.0`.
3. **The agent's container:** `docker build -t waveflow-dse-agent:1 examples/dse_cg/agent`. Run as a user in
   the `docker` group. The container holds Python with numpy, pandas, scipy and matplotlib, and nothing of
   the repository.
4. **The credential:** your own Anthropic API key, in a file only you can read. Set it **only** for the command
   that runs agents: `( export ANTHROPIC_API_KEY="$(cat <key file>)"; ... )`.
   - Never put it in a startup file, a repository or a log.
   - The harness passes it into the container by name, and removes its value from every file of a run's record
     (`record.json` lists any file it had to clean, under `secrets_redacted`).
5. **Check:** `pytest tests/examples/test_aoa_agent.py` (8 pass). Then one pilot:
   ```bash
   ( export ANTHROPIC_API_KEY="$(cat <key file>)"
     python -m examples.aoa_detect.dse.agent.run --arm waveflow --seed 0 --pilot \
       --model claude-opus-5-5 --effort high --max-turns 50 --max-wall-h 0.33 --root <runs dir> )
   ```
   It should print `ok <record dir>`. `record.json` should show `"void": null` and the `dse` skill in
   `init.skills`, and the run should cost about $0.60 (`usage.total_cost_usd`).

## Running many

- **A run** is `(study, arm, seed)` with its settings. `--root <dir>` holds the records:
  `<dir>/<scored|pilot>/<arm>/site_levels/seed<NN>/`. A record directory is written once, and the harness
  refuses to overwrite it.
- **Settings:**
  - A pilot takes them from the flags (`--model`, `--effort`, `--budget-h`, `--max-turns`, `--max-wall-h`).
  - A scored run takes every one from a pre-registration module. Write your own, e.g.
    `examples/aoa_detect/dse/agent/prereg_scale_b12.py`: a copy of `prereg.py` with its own `DATE`, `MODEL`,
    `EFFORT`, `BUDGET_S`, `MAX_TURNS`, `MAX_WALL_S`. Pass it with `--prereg <module>`. Don't edit `prereg.py`:
    it is the site study's.
- **Parallelism:** runs are independent. Each starts its own service on a free local port and its own
  container, named by arm, objective and seed. Run one command per run under a pool (`xargs -P`, a
  scheduler). Limit concurrency to your API rate limits, not the machine; a run is mostly waiting on the API.
- **Guards:** keep `--max-turns` and `--max-wall-h` (pilots used 16 to 22 turns and 2 to 4 minutes; 50 turns
  and 20 minutes are generous). Stop a sweep on a spend-limit or authentication error; do not retry.

## The experiments, in priority order

Costs assume `claude-opus-5-5` at effort `high`: $0.58 and $0.79 for the two site pilots.

| # | experiment | runs | API cost | what it answers |
|---|---|---|---|---|
| E1 | **Replicates** at the pre-registered budget (48 tool-hours), both arms | 2 × 30 | about $45 | the distribution of tool time and regret per arm; is the 2.1 times real? |
| E2 | **Budget sweep:** 3, 6, 12, 24 and 48 tool-hours, both arms | 2 × 5 × 20 | about $140 | the probability of reaching the optimum against the budget: where the traditional arm fails and Waveflow does not. The decisive curve. |
| E3 | **Models and effort:** Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2 at effort `low` / `high`, at 12 tool-hours (or E2's crossover) | 2 × 8 × 10 | about $150 (Fable costs more, Haiku less) | does pysim help a weaker or cheaper model more? (the [agent skills](../docs/evaluation/agent_skills/index.md) evaluation found the skills' effect on the weaker model) |
| E4 | **Agent against optimizer:** E2's runs beside the replay's TPE and random search at the same budgets | no API | -- | is an agent a better explorer than a black-box optimizer, per tool-hour? (`python -m examples.aoa_detect.dse.replay_site`) |
| E5 | **More agents a run:** K agents (2, 4, 8) sharing one budget and one ledger | needs a harness change | -- | does a team of agents use a fixed budget better than one? |
| E6 | **New sites:** the same space on scenes traced with Sionna RT; designs chosen on one site scored on others | needs new tables (pysim, CPU; RTL samples from the lab) | -- | does the design choice generalize across sites? |
| E7 | **Bigger spaces, live pysim:** the space opened beyond the 648 measured designs, pysim run on demand | needs a live backend (below) and CPU | about E2's per run, plus pysim's CPU | does pysim change *what* an agent finds, not only how fast? |

**E1 and E2** need nothing new: one pre-registration module per budget, and the commands above. Freeze each
module (`DATE`) before its scored runs, and report every run, the void ones included.

**E3** needs a pre-registration module per model and effort. Keep the pairs of arms on the same model.

**E5** needs a design: the service already serves one agent's calls with a shared clock and ledger. Several
agents on one service (a lock on submissions, one budget) is a change to `examples/dse_cg/service.py` and
`run_agent.py`. Propose it to the owner before building it.

**E6** needs new tables:
- pysim of every design on each new site, about 12 s a design and 2,000 blocks (`examples/aoa_detect/dse/oracle.py`);
- the site's traces from `waveflow.rfenv` (Sionna RT).

The RTL ground truth for a sample of designs comes from the lab machine.

**E7** is the experiment where the arms should part on regret, not only on tool time. On the 648 designs both
arms reach the optimum: the space is small and regular enough for the traditional agent to reason its way
through. A space of 10^4 to 10^6 designs is not.

- **The live backend** (to be built by the repository's owner before E7 starts, about a day): the service
  answers `pysim` and `rtlsim` by running pysim on demand (`examples/aoa_detect/dse/oracle._run`, about 12
  CPU-seconds a design at 2,000 blocks), instead of looking them up. Each call is charged as now: pysim its own
  seconds, synthesis and RTL their modelled C = 12 times (`examples/aoa_detect/dse/replay_site.py`). pysim stands
  in for the RTL's numbers, as in the replay. A shared on-disk cache keyed by design and trace means each design
  is simulated once across all runs; every run is still charged for what it asks.
- **The space**: the 648 designs crossed with parameters pysim already models:
  - the capture's two thresholds (registers; [the thresholds study](../docs/examples/aoa_detect/site_study.md#the-thresholds-searched-with-no-synthesis));
  - the pool's hold depth K (`capture._CaptureStage.pool_holds`; K > 1 is not yet in HLS, so a design that uses
    it is marked as such);
  - up to 8 search units;
  - the sector gate.

  The resource model (`space.resources`) prices each design; the new parameters change resources only through
  K's hold queue, to be estimated.
- **The reference** for regret: with no table, the optimum is estimated by a large pysim sweep or TPE on the
  collaborator's CPUs (the sweep costs about 3.3 CPU-hours per 1,000 designs), and reported with how it was found.
- **RTL spot checks**: the winners each arm submits, run at RTL by the lab (`examples/aoa_detect/dut_rtl.py`,
  about an hour a design), to keep pysim honest where it is now trusted on designs never built.

## What to record and send back

For each run, the record directory: `record.json`, `ledger.jsonl`, `transcript.jsonl` and the `sandbox` as the
agent left it (no credential is in it; check `secrets_redacted`). For each study:

- **A table, one row a run:** arm, seed, settings, void or not, turns, wall time, API cost, tool time spent and
  on the service's clock, and per level the submitted design, its p99, block error and regret
  (`score.score_ledger` on the ledger).
- **The summary per arm:**
  - the share of runs at regret 1.0 at every level;
  - the median tool time, and its spread by bootstrap;
  - E2's curve, the share at the optimum against the budget, per arm, in the style of the replay's figure
    (`docs/examples/aoa_detect/images/replay_site_v7.png`).
- **Qualitative:** what the agents did (which tools, in what order, what they verified), from the transcripts,
  a paragraph per arm.

Send the summaries and an archive of the records to the repository's owner. The owner decides what enters the
repository; the records themselves stay outside it.

## Rules

- **Fairness:** both arms get the same model, effort, budget, brief and container; only pysim differs. Do not
  change the brief (`examples/dse_cg/brief.py`, `DSE.md`), the skill, the service, the tables or the scorer
  within a study.
- **Integrity:** pre-register before scored runs, report every run, and keep pilots apart (`pilot/` in the
  record tree).
- **Secrets:** a credential never enters a record, a log or the repository.
