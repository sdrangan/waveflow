# Plan: the emitter detector explored by an agent, with and without pysim

**Status: DECIDED 2026-11-29.** Written in the cloud planning session, after the black-box replay
(`docs/examples/aoa_detect/optimizer.md`, v3). The user's decisions: **K = 2** designs per level;
submissions need **synthesis only** (the scorer confirms at RTL, charged to both arms alike); budgets of
**24 and 96 tool-hours** on 4 worker slots; **5 runs** per arm per budget.

## Why

The replay held the search fixed: TPE in both arms. It shows what each measurement costs, not what a
designer does with it. Here an agent replaces TPE. It is given the space, the tools and a budget of tool
time, and asked for the front. Two arms:

- **traditional**: synthesis and implementation, RTL simulation on any trace length, the golden;
- **waveflow**: the same, plus calibration and pysim.

The expectation from the replay: the waveflow agent calibrates the blocks, sweeps the space in pysim,
and confirms a few designs. The traditional agent rations RTL runs, on short traces or few designs. The
question is how far the gap the replay measured survives a designer who reasons, and whether the
traditional agent extrapolates well from short runs.

## What exists

`examples/dse_cg/` is the harness, built for the CG study (`plans/dse_cg.md`):
- `DseAdaptor` (a design as the harness sees it);
- `service.py`: the one process that charges and answers, with a ledger, k worker slots on a simulated
  clock, and a `ReplayBackend` over a measured table (G1);
- `brief.py` and `DSE.md.tmpl` (the agent's brief), the skill and `dselib`;
- `run_agent.py` (the Agent SDK in a Docker sandbox), `prereg.py`, `score.py`.

None of it knows CG except `ltbf_cg_mem.py`. This plan adds a second design.

## What to build

1. **The costs in one place.** Move the replay's tool costs (`replay.COST`, `XSIM_V3`, `block_configs`,
   `synth_cost`, `calib_cost`, `rtl_cost`) into `examples/aoa_detect/dse/costs.py`. The replay and the
   service both charge from it, so the two experiments price every step the same.
2. **The adaptor**, `examples/aoa_detect/dse/agent_adaptor.py` (`AoaAdaptor(DseAdaptor)`):
   - the space (`space.SPACE`), the workloads (the timing workload at 500, 1,000, 2,000 and 5,000
     blocks), and the architecture: the block configurations of `block_configs`, as the sub-tops;
   - each part's identity;
   - `context()`: the prose of the agent's `DSE.md` (the problem, the blocks, the metrics), written from
     `docs/examples/aoa_detect/` and naming no result.
3. **G1, the table the service replays**, from the v3 caches. For every design: resources (`space.resources`),
   and loss, p99, p90 and mean at each trace length. `rtlsim` answers from it at RTL's cost, `pysim` at
   pysim's, and calibration is charged once per block configuration. pysim is RTL here: Part E matched it
   to 0.04% of p99 on the real units.
4. **The objective, the Pareto ask.** At each resource level -- 30%, 50% and 80% -- submit up to **K**
   designs (**K = 2**). Each is scored at RTL on the 5,000-block trace by the soft objective
   J = p99 × (1 + loss / 1%); an arm's score at a level is its best submission's regret against the
   level's optimum, with ties inside the bootstrap interval. The hard objective at 5% loss is reported
   alongside, from the same submissions.
5. **The submit rule**:
   - **(a) decided:** submissions need synthesis only. The scorer runs each at RTL and charges both
     arms the same confirmation (K × 3 runs at 5,000 blocks).
   - **(b)** each submission RTL-simulated by the arm on the full trace before it is accepted (the CG
     study's rule). That is 2.9 to 5.4 hours a design, so with K = 2 and three levels, up to 32 hours of
     every budget goes to confirmation.
6. **The budget**: tool time on a simulated clock with **k = 4** worker slots. Two budgets,
   **24 and 96 tool-hours**: the smaller leaves the traditional arm short of RTL time, the larger
   lets it run the long trace on a few dozen designs. Each budget is a separate run.
7. **Runs**: **5 per arm per budget**, on the model the SDK pins, the same brief except the
   pysim and calibration calls. The sandbox has no access to the caches, the plans or the docs' results.
8. **Pre-registration** (`prereg.py`, before any scored run): the objective, the levels, K, the budgets,
   the scoring, and the analysis -- per level and budget, the two arms' regret and tool time, with the
   TPE replay as a reference. Pilots before it run on the 500-block table and are not scored.

## Gates

| Gate | What |
|---|---|
| Costs shared | the replay's results unchanged after the move (`cache/replay/v3_*` byte-identical) |
| Adaptor | `DseAdaptor`'s own checks (`plans/dse_cg.md` Phase 2); every design's identities; G1 complete (432 designs × 4 trace lengths) |
| Service | a scripted policy (TPE through `dselib`) reproduces the replay's numbers to the second |
| Fairness | the traditional arm refused `pysim` and calibration; the brief identical but for them; the sandbox's file list checked |
| Pilot | one run per arm on the 500-block table, read by hand |

## Then

The page `docs/examples/aoa_detect/agentic.md`: the two arms per budget and level, beside the replay's TPE
arms. Then the paper's section: the TPE replay (the cost of a measurement, the search fixed) and the
agents (what a designer makes of it).

## Read first

- `plans/dse_cg.md` (the harness, the fairness rules, the pre-registration), `examples/dse_cg/README.md`
- `examples/aoa_detect/dse/replay.py`, `space.py`, `oracle.py`; `docs/examples/aoa_detect/optimizer.md`
