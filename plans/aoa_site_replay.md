# Plan (proposal): the DSE-cost replay and the agentic study on the site (cache v7)

**Status: PROPOSAL, 2026-12-01, written overnight while the user slept. Nothing here is built or run; the
decisions marked "the user's" are open.** The paper's path, step 4 (`plans/aoa_buffer_pool.md`, *The model
frozen for the paper*): the DSE cost (the black-box replay) and the agentic study, on the same records as the
front. Both exist for the C = 8 study (`dse/replay.py`, `docs/examples/aoa_detect/optimizer.md`;
`plans/aoa_agentic.md`, decided 2026-11-29 on the v3 space). This is what moving them to the site takes.

## What carries over

- **The replay** (`dse/replay.py`): TPE over a measured table, a simulated clock with 4 worker slots, every
  step priced by `dse/costs.py`; arms RTL on the full trace, RTL on short prefixes then confirmed, pysim then
  confirmed, random, and the pysim sweep. It reads `table(model, blocks)` from the cache and scores by
  `score()` / `acceptable()`.
- **The agentic harness** (`examples/dse_cg/`: the service, the brief, `run_agent.py`, `prereg.py`), with a
  design adaptor per study.
- **pysim stands in for RTL**: on the site the lab ran the whole DUT at RTL against pysim (the ring's five
  designs, Part D of `plans/aoa_site_c12_rtl.md`; the pool's two, *At RTL: the pool's whole DUT*; six more
  next) -- every count and the per-block rates exact, the p99 within 9 cycles. So the table pysim makes is the
  table RTL would make, as v3 argued from Part E.

## What has to change

1. **The objective** (the user's): the site's rule is per-block -- block error (miss + false alarm against the
   golden) within 5%, then the block delay p99. Proposed: the hard objective, `acceptable(r)` := block error
   ≤ 5%, `score(r)` := block delay p99; the levels the rule's, 50%, 65% and 80%. (The soft objective of v3, J
   = p99 (1 + loss / 1%), would become p99 (1 + error / 1%).)
2. **The tables**: every design (516 that fit) at the full trace and at short prefixes. The full trace: the
   2,000 blocks of v7 (three seeds; the replay's v3 used one). Short prefixes: proposed 500 and 200 blocks of
   seed 1 -- pysim, about 15 minutes each on 4 cores, no tool. (The 10,000-block runs exist for ten designs
   only, so they cannot be the full trace.)
3. **The costs at C = 12** (`costs.py`): the block configurations of a site design (the capture: ring or pool,
   R, catch-up, the bank shape; the units at C = 12; the controller at C = 12; the crossbar at 512 / 256
   bits), each csynth and implementation time from the lab's records at C = 12 (Vitis / Vivado 2025.1), and
   **xsim of the whole DUT at C = 12: about 1,170 cycles a second** (the pool's two designs, 458,660 cycles in
   392 to 395 s, one search and one check unit; more units to be measured on the six). At 2,083 cycles a block,
   2,000 blocks are about an hour of xsim a design, 500 about 15 minutes. The lab has most of these numbers in
   its records; the six designs' runs give the rest.
4. **The truth for the regret**: the table itself (pysim = RTL above), at the full trace.

## The agentic study on the site

`plans/aoa_agentic.md`'s decisions (K = 2 designs per level, synthesis-only submissions confirmed by the
scorer, 24 and 96 tool-hours on 4 slots, 5 runs per arm per budget) were taken for the v3 space. Whether they
carry over is the user's; the site's slower xsim (an hour a design at 2,000 blocks) makes 24 tool-hours very
short for the traditional arm, which is the point of the comparison but worth a pilot. The adaptor
(`AoaAdaptor`) would take the site's space (ring and pool, `space.designs("v4") + designs("v4_pool")`), the
workloads (`siteg` at the table's lengths) and the C = 12 block configurations.

## Proposed order

1. The short-prefix tables (pysim, no decisions needed beyond the lengths): about half an hour.
2. `costs.py` at C = 12 from the lab's records, each number with its source; the six RTL designs' xsim times.
3. The replay on the site (`replay.py --version v7 ...` with the per-block objective), its page.
4. The agentic study: the user's decisions above, a pilot, the pre-registration, then the runs.

## For the user

- The objective and levels (1 above).
- The short-prefix lengths (2).
- Whether the agentic study's v3 decisions carry over, in particular the budgets.

## Decided (the user, 2026-12-01)

- **The replay**: the proposals above -- the hard objective (block error at most 5%, then the block delay
  p99), the levels 50%, 65% and 80%, the full trace 2,000 blocks and the short prefixes 500 and 200
  (`dse/replay_site.py`).
- **The agentic study**:
  - one budget, **48 tool-hours** on 4 worker slots (about 12 hours of wall time);
  - **one design per level** submitted;
  - submissions need synthesis only: the **scorer confirms** each at RTL, charged to both arms alike;
  - **3 runs per arm** to start (6 sessions); more only if the arms are close;
  - the **same model** for both arms, named in the paper;
  - **a pilot** run per arm on a small budget, read by hand, before the scored runs.

What one RTL run of 2,000 blocks costs in the price list (xsim 2025.1, C = 12, the model calibrated on the
pool's whole-DUT run alone, 1,162 cycles a second): 4.17 million cycles, about **1.0 hour** with one 16 x 16
search unit, 1.9 with two, 3.75 with four (0.35 hour with one 8 x 8), plus about two minutes of build.

## The replay, run (2026-12-01)

`python -m examples.aoa_detect.dse.replay_site --seeds 30 --trials 150 --jobs 4` (cache
`dse/cache/replay/site_v7/`, figure `docs/examples/aoa_detect/images/replay_site_v7.png`; the write-up in
`site_study.md`, *The optimization, replayed*). Median tool hours per run and the share of runs picking the
best at RTL, at 50% / 65% / 80%:

- pysim (TPE, 5 confirmed): 15.0 h, 93% / 19.2 h, 100% / 19.2 h, 100%;
- RTL on 2,000 blocks: 53.7 h, 93% / 104.3 h, 100% / 110.4 h, 100%;
- RTL on 500 blocks, 5 confirmed: 26.9 / 41.9 / 43.6 h, 93% / 100% / 100%;
- RTL on 200 blocks, 5 confirmed: 20.7 / 30.0 / 32.0 h, 97% / 7% / 3% -- the 200-block trace ranks designs
  without catch-up within 5% (4.91%), which exceed it at 2,000 blocks (5.46% to 5.64%);
- random at RTL on 2,000 blocks: 36.7 / 70.8 / 86.5 h, 43% / 53% / 53%;
- the pysim sweep of the whole space: 17.5 / 22.8 / 23.2 h, found at every level.

pysim's whole cost is synthesis (about 9 h, as every arm), confirmation (5 to 10 h) and 0.2 to 0.3 h of
simulation. The optimum at 65% and 80% on seed 1 at 2,000 blocks is the pool at R = 1 with two search units,
the design that exceeds 5% at 10,000 blocks: the replay scores on its own table, as the C = 8 replay did.

**Re-run (2026-12-01, the same day)**: the replay had charged a pool design suggested with `n_cred` 4 (which the
pool ignores) as a second design, a second RTL run of the same one. Fixed (`replay_site._site_init`:
`replay.Design` canonical), re-run: the RTL arms' hours fall (RTL on 2,000 blocks 45.1 / 75.0 / 82.6 h; on 500
24.4 / 36.9 / 38.6; on 200 19.4 / 29.1 / 31.0; random 35.6 / 68.0 / 83.2), pysim's do not (15.0 / 19.1 /
19.2), every arm's share finding the best is unchanged: pysim's advantage over RTL on the full trace is 3.0 to
4.3 times. The agents' service charges what this replay charges, to the second (`tests/examples/test_aoa_agent.py`).

## The agentic study's harness (built 2026-12-01)

`examples/aoa_detect/dse/agent/`: `adaptor.py` (`AoaSiteAdaptor`, the site's space and parts, the C = 12 costs,
the brief's text), `table.py` (the replay tables, `g1/`, from cache v7 seed 1 at 200, 500 and 2,000 blocks),
`policy.py` (the replay's TPE through the service), `prereg.py` (the decisions above; the model, effort and
guards TBD at the pilot), `score.py` (each level's submission confirmed at RTL, regret, tool time plus the
confirmations). In `examples/dse_cg/`: the service charges a design's calibration once per part before its
first pysim (`design.calibration`), and takes one submission per level with synthesis only (`objective`'s
`levels`, `submit_rule: "synth"`); the brief takes a design's own costs and modules table; `run_agent.run_one`
takes a study's pre-registration module. Tests: `tests/examples/test_aoa_agent.py`, the CG study's unchanged.

- **The gate**: the replay's TPE through the service gives the same designs, the same tool time to the second
  and the same pick as the replay, in both arms.
- **One difference from the replay**: through the service pysim returns a design's resources from the
  calibrated model (as in the CG study), so the Waveflow arm need not synthesize to learn them; the replay
  charged synthesis before every measurement in every arm (conservative to pysim).
- **The brief links no documentation page**: the sandbox builder copies a linked page's whole section, which
  here holds the results; the design's description, architecture and costs are in `DSE.md` itself.
- **Open**: the agent's container image (Docker Hub refused the base image here, 429; the lab machine has run
  the CG pilots); an API credential for the sessions (the user's, through the secure form); then a pilot per arm.

## The first pilot (2026-12-01, the lab machine, branch `lab/aoa-site-c12`)

**The credential.** A standard API key (the user's, in the Console's Default workspace with a $200 spend limit),
in `~/.secrets/anthropic_api_key` (mode 600), set for the one command that runs an agent and forwarded into the
container by name (`run_agent.FORWARD_ENV`). The `ant` OAuth login cannot serve here: Claude Code in the container
neither sees its files nor can renew its token. A check through the harness's own wrapper and image: Claude Code
2.1.319 (`claude-agent-sdk` 0.2.179, the CG study's pin) reports `apiKeySource: ANTHROPIC_API_KEY`, $0.07.
`run_agent.redact_secrets` now removes a forwarded credential's value from every file of a run's record (an
agent's `env` would copy it into the transcript) and names the files in `record.json`.

**The entry point**: `python -m examples.aoa_detect.dse.agent.run` (`run_one` with the site's adaptor, `g1/`, its
objective and `prereg.py`; `--root` required, so no run lands in another user's directory).

**The pilot**: the Waveflow arm, seed 0, `claude-opus-5-5` at effort `high` (the CG study's), at most 50 turns and
20 minutes. Valid (the `dse` skill loaded), ended by itself after submitting: **16 turns, 116 s, $0.58** (552,001
cache-read, 55,625 cache-write, 32 input and 9,421 output tokens); no network flag, no credential in the record.
Tool time 45,056 s of the 172,800 (34,400 s on the service's clock with 4 workers), the scorer's confirmations
17,616 s. **Every level at regret 1.0**: 50% the pool, 1 search unit, R = 2 (p99 6,484, error 1.43%); 65% and 80%
the pool, 2 search units, R = 1 (p99 4,459, error 4.35%) -- the same design twice. The agent ran pysim on all 648
legal designs at 2,000 blocks (about 9,300 s), synthesized and ran at RTL the four best, and trusted the sweep's
ranking where RTL agreed with it. Records: `~/sundeep/dse_runs/aoa_site/pilot/waveflow/site_levels/seed00`.

- The session's skills are the sandbox's `dse` and Claude Code's bundled ones (the same in both arms).
- Next: the traditional arm's pilot, then the guards (`MAX_TURNS`, `MAX_WALL_S`: about 3 times the most a pilot
  used) and the model and effort in `prereg.py`.
