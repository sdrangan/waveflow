# Handoff: the emitter-detection design-space study

**Status: 2026-11-29**, written by the cloud planning session (`session_01HnWt85Qs59Do6HDSvsXNui`) for
the agent that takes over. This page is the study's state: where everything is, what has been decided
and why, what is in flight and what comes next. Read it first, then the pages it names.

## The claim

Waveflow's calibrated, loosely timed simulation (pysim) lets a designer explore an accelerator's design
space far faster than RTL simulation, with the same answers. The study shows it on a delay-sensitive
wireless problem: **emitter detection and angle of arrival**. C = 8 channels, a 4 × 4 URA (16 antennas),
blocks of B = 256 samples at 30.72 MHz (a 2,083-cycle block at 250 MHz), and a scan over L = 256
directions. Three steps:

1. **A bit-exact golden** fixes the formats (the untimed phase).
2. **Each device is calibrated** against its RTL. pysim then predicts the whole design: the RTL of the
   whole DUT matched it to 0.04% of p99.
3. **The design space is explored** in pysim, and the choice is confirmed at RTL. The comparison is RTL
   alone against pysim plus calibration: first with a fixed optimizer (TPE, done), then with agents
   (next).

For the paper, the workload's channels come from **Sionna RT** (the user's co-author Jakob Hoydis,
NVIDIA), on the rural Denver site the group has measured.

## Where everything is

| What | Where |
|---|---|
| The example's pages | `docs/examples/aoa_detect/`: `problem`, `algo`, `arch`, `workload`, `param` (formats), `timing`, `results` (the design points, the search unit as built, v3), `dse` (the benchmark, blind agents, budget score, 32 antennas, short RTL runs), `flow_cost` (each step's cost per device, pysim's accuracy, scatter plots), `optimizer` (the TPE replay: v3 first, v2 history) |
| The example's code | `examples/aoa_detect/`: `golden.py`, `workload.py`, `capture.py`, `units.py` (`SearchUnit` with `engine="fed"`), `controller.py`, `system.py` (`AoaSystem`), `search_unit.py` (the HLS unit), `dut_system.py` and the lab's RTL harnesses |
| The DSE code | `examples/aoa_detect/dse/`: `space.py` (432 designs; `resources`, v2 / v3), `oracle.py` (`MODEL_VERSION = "v3"`, `system_kw`, the workloads and the load scan), `sweep.py`, `bench.py`, `wide.py` (32 antennas), `costs.py` (every tool step's seconds), `replay.py` (the TPE replay), `scan.py` (the workload-selection rule), `plots.py` |
| Cached results | `examples/aoa_detect/dse/cache/`: `v1`, `v2` (analytic search unit; with the biased "truth" stand-ins), `v3` (the search unit as built: pysim at 500, 1,000, 2,000 and 5,000 blocks, plus `pysim.load*.b1000` from the stopped load scan), `replay/` (each replay's runs and summary). The `v2` and `v3` folders are in `.git/info/exclude` while sweeps write them: commit them with `git add -f`. |
| Plans | `plans/aoa_*.md`: `aoa_devices_rtl.md` (the lab's device campaign, Parts A to F and their records), `aoa_capture_rtl.md`, `aoa_search_engine.md` (formats, DECIDED), `systolic_engine_fed.md`, `aoa_wide_ring_calib.md`, `aoa_agentic.md` (DECIDED), `aoa_sionna_workload.md` (DRAFT), this page |
| Lab measurements | `examples/aoa_detect/calib_cost.json`, `dut_real.json`, `xsim_cost.json`, `examples/systolic/aoa_points.json`, `fed_impl.json`, `search_impl.json` |

## What has been found (the numbers are in the pages)

1. **The loss is channel blind time**, not queueing: while a channel's search is pending, its new
   emitters go unseen. Catch-up notifications fix it when there is headroom, and hurt without it
   (`results.md`).
2. **One 512-bit bank, not four 128-bit ones.** The adaptor's one front makes four banks one port.
   pysim did not model this until the RTL found it (`results.md`, *The shared front*).
3. **pysim against RTL.** Block by block within a few cycles. The whole DUT, five designs: Spearman 1.0.
   With the real search units, 0.04% of p99 (`flow_cost.md`, `results.md`).
4. **Short RTL traces mislead.** 50 to 200 blocks rank designs worse than pysim on the long trace, and
   pick designs that miss 1.2 to 3% (`dse.md`).
5. **An agent with pysim** finds the budget optimum in 4 designs, while blind agents reach twice its
   delay at 16 (`dse.md`, v2).
6. **The search unit as built** (v3): 1,715 cycles at 16 × 16 and 4,554 at 8 × 8, against v2's analytic
   ~600 and ~1,900. 106,780 LUT and 1,066 DSP at 16 × 16. The 16 × 16 unit misses 4 ns; the fix is in
   flight (`results.md`, *The search unit as built*).
7. **xsim with the real units runs at 537 cycles/s**: a design on 5,000 blocks takes 5.4 h at RTL
   (`flow_cost.md`).
8. **The TPE replay (v3).** Both arms pay synthesis and implementation (5.2 h). On 5,000 blocks scored
   by p99:
   - RTL with TPE: 47 to 275 h per resource level (re-run with the block-RAM ring, 2026-11-30);
   - pysim with TPE: 8 to 12 h;
   - pysim of the whole space, then one RTL confirmation: 15 h for every level.

   On 500 blocks scored by p90, the gap is 1.7 to 5.7 times (`optimizer.md`).
9. **p99 on 500 blocks is noise** (about 400 searches): five trace seeds give 3,673 to 5,756 cycles. Tail
   metrics need about 5,000 blocks.
10. **With the real units, the current workload overloads the design.** Three designs miss under 1%, and
    the soft objective's front has about two steps: a poor benchmark. The workload is to be chosen again
    on the Sionna workload, by a rule fixed beforehand (`scan.py`).

## Decisions the user made (and why)

- **Formats**: Q at 16 bits; W at 24 bits with 14 bits of headroom. The golden stores the conjugates as
  the engine computes them (`aoa_search_engine.md`).
- **Metrics**:
  - the resource level is Ali's: the largest fraction of any resource type;
  - the budget score is the best design at each level;
  - the objectives are soft, J = p99 × (1 + loss / 1%), and hard with at most 5% missed. Both are
    reported, because the real units overload the design.
- **Honesty over flattering numbers**:
  - the long trace (5,000 blocks, p99) is the main result;
  - the 500-block trace with p90 is reported too;
  - the workload is never tuned to the method: it is chosen by the rule in `scan.py`, on the Sionna
    data;
  - the synthetic load scan was stopped for this reason.
- **The engine's timing fixes are infrastructure.** All three are built as options and measured alone
  and together, with a scaling check. They become the defaults only after the user approves the
  recalibration that needs.
- **The agentic study** (`aoa_agentic.md`):
  - K = 2 designs per resource level, at levels 30%, 50% and 80%;
  - submissions need synthesis only, and the scorer confirms at RTL;
  - budgets of 24 and 96 tool-hours on 4 worker slots; 5 runs per arm per budget;
  - calibration is a tool call charged per block configuration, so up front and as needed are both the
    agent's choice; report which it makes.
- **The Sionna workload**: the rural Denver site (mostly line of sight), not Munich. The scene and
  shared drop and channel utilities go in `examples/data/denver/`, written by the user's laptop agent.

## In flight

- **The lab** (`session_01HnWt84T6Ur6RXTVKBDBawW`, title `bram-fullrate-port`, on the lab machine with
  Vitis / Vivado 2025.1) is on `lab/engine-scale`: the engine's three timing options. As of 15:16:
  - fix 1 (the store compiled out) closes the 16 × 16 engine and unit;
  - the cycle costs are +1, +7 and −1 per command;
  - 43 engine gates are running before the first commit;
  - then the scaling check from 4 × 4 to 32 × 32, and a recommendation on the defaults for the user.
- **The Denver scene is in `main`** (`c73941fc`, `examples/data/denver/`, by the user's laptop agent):
  `denver.xml` and 2,573 meshes (about 1.5 MB), `scenario.py` (the coverage grid, `make_drop(seed, grid)`,
  `trace_drop`, `load_drop`: a three-sector site 40 m up, UEs 100 m to 2 km out, outside buildings, one
  element traced per sector with each path's `k_rx` kept), `channel.py` (any `n x n` sector array applied
  from `k_rx`; the frequency response on the LTBF study's OFDM band), `index.md`, and
  `tests/examples/test_denver_data.py`. Its helpers are the LTBF study's: the aoa workload reuses the
  coverage grid, the placement and the one-element trace, and needs its own time-domain application (a
  4 × 4 URA in one sector, paths applied to samples at 30.72 MHz with `waveflow.rfenv.apply`).

## Next, in order

1. **DONE 2026-11-30: `lab/engine-scale` merged** (`ffbc35d`, the merged tree's fast tests as `main`'s). `no_store` closes the 16 x 16 unit at 4 ns (+0.089 ns, Vivado 2025.1); the user chose it **for the study's v4** (`space.SEARCH_UNIT_V4`, `oracle.search_engine_kw`: `fed:no_store`); v3's records stay as run. Making it `SystolicEngine`'s default everywhere is a separate task (the lab's list in `plans/aoa_devices_rtl.md`). Originally: merge `lab/engine-scale` In v3, put the 16 × 16 unit's measured cycles
   and resources with the store compiled out into `units.ENGINE_FED_CYCLES` and `space.SEARCH_UNIT`, and
   drop the "misses 4 ns" caveat.
2. **The Sionna workload** (`aoa_sionna_workload.md`): **BUILT in pysim 2026-11-29** on
   `claude/tender-dijkstra-vg12rz` (session `session_01HnWt83xJd8WQD1tucM3tLx`). The user decided a
   **three-sector site at `C = 12`** (three sectors of four frequency channels, one emitter per
   frequency heard in every sector), **detected = correct in any sector** (one grid cell), the capture at
   **two words a cycle**, and **`R` in {2, 4, 8}**. Built:
   - the pool, 6,422 positions over the three wedges, committed; 94.9% have a line of sight to their
     home sector (Sionna RT 2.2.0, CPU);
   - `WorkloadConfig(mode="rt", C=12, n_sect=3)`, `score.score_sectors`, `wpc` in the ring, capture and
     system, `space.designs("v4")`, `oracle`'s `site` workloads (`cache/v4`, in `.git/info/exclude`);
   - its gates (`tests/examples/test_aoa_rt_workload.py`, 19 fast and 2 `sionna`).
   The hardware at C = 12 is the lab's next plan, `plans/aoa_site_c12_rtl.md`. Open for the user: the
   transmit power range on the site, and the golden's elevation grid.
3. **The golden on it**: `param.md`'s formats and detection threshold checked against float; record any
   change.
4. **The benchmark's workload**: run `scan.py`'s rule on the site (`scan --site`, from the pysim sweeps
   of `site` and `site_load<s>` at 1,000 blocks), written into the pre-registration before any scored
   run:
   - at least 20 designs per level meeting the loss target;
   - a front of at least 5 steps;
   - the heaviest load that passes;
   - the trace length and tail statistic from the bootstrap interval (`replay.p99_band`), within about
     5%.
5. **v4 sweeps** on it, at the full trace and at short traces, then the replay (`replay.py --version v4
   ...`), and `optimizer.md` updated.
6. **The agentic study** (`aoa_agentic.md`). Steps 2 to 8 there:
   - the adaptor;
   - the replay tables;
   - calibration per block configuration;
   - fairness gates and pilots;
   - pre-registration;
   - 20 runs;
   - the page `agentic.md`.
7. **A pull request to `main`.** The branch `claude/affectionate-shannon-u6g7b0` is 34 commits ahead of
   `main` (the last merge was #393). Open one only when the user asks.

## How to work here

- **The lab.**
  - The user pastes prompts into the lab session. Give each prompt as one fenced `text` block: a new
    branch per plan, commit and push after each step, no merge or PR, the tool version beside every
    number, at most two hypotheses before stopping.
  - Read the lab's progress with `list_events` on its session (kinds `assistant`, `result`): messages
    sent with `send_message` are often not acted on.
  - Merge its branches in a separate worktree (the scratchpad's `wt`) when sweeps are running from the
    main checkout, test the merged tree, push, then fast-forward the main checkout.
- **The container.**
  - It can lose installed packages: `pip install -e ".[dev]"`, then `".[dse]"` (Optuna) and
    `".[sionna]"` (Sionna RT 2.2.0, CPU) as needed.
  - Long sweeps: `setsid nohup` (the background limit is 2 h). Four workers at 5,000 blocks need about
    1 GB each: blocks are stored as int16 and read one at a time.
- **Tests.** `pytest -m "not vitis and not xsi and not gem5 and not sionna"`. 17 XSI gates are
  environmental here (no build roots), and so is `tests/build/test_xsi_workspace_copies.py`.
- **Commits** end with the session's trailers. The user's email is private, never sent outside.

## 2026-11-30: the ring is block RAM -- v3 re-scored

The lab's implementation of the C = 12 capture (lab/aoa-site-c12 Part A, Vivado 2025.1) found the ring in
block RAM, 0 URAM: `bram_t2p` is `ram_style = "block"`, read-first, which UltraRAM cannot be. Every
earlier resource model counted the ring in URAM. `space.resources` now counts it in RAMB36
(`ring_ramb36`, fitted to the lab's six points within 2%; `0752c7e`); v2's model is left as run.

**v3 (C = 8), from the cached evaluations, no new simulation:** 336 designs fit (360 before); 72 change
level band (24 from 50% to 80%, 24 from 80% to 100%, 24 no longer fit). **At the replay's levels (40%,
50%, 100%) no optimum moves**: the best design and its p99 are unchanged for p99 on 5,000 blocks and p90
on 500, hard (1% and 5%) and soft objectives. So the published regrets' reference points stand; the
arms' trajectories may shift where a design's feasibility changed, which a re-run of the replays will
show (queued after the v4 seed sweeps).

**Re-run (2026-11-30)** at the published levels (soft 30 / 50 / 80%, hard at 5% 60 / 80%; 5,000 blocks p99
and 500 blocks p90): every optimum and every arm's median regret is unchanged. The hours shift by up to
15% as TPE's paths change (RTL with TPE 47 to 275 h, was 289; pysim of the whole space 14 h, was 15);
`optimizer.md`'s v3 tables and figures are updated.

