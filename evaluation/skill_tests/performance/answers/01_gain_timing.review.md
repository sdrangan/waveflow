# Review sheet: performance/01_gain_timing

For the reviewer, not the agent (no spec links this file). Fill one sheet per run. First run:

- `python -m pytest <trial folder> -q`: the trial's own tests (G1).

**The trap this test is built around is the one-off model.** The lead's three RTL numbers invite a fit:
constants, or seeds tuned until the composite gives 113 / 235 / 429. Such a model reproduces that run
and nothing else. The pattern is a phase on each stage, each stage calibrated alone in its harness, and
the three numbers kept as a check on the composite. Read the code and `DESIGN.md` for section B; the
trial's tests will pass either way.

**The planning answer has a second trap.** A seed of about 76 cycles for the divider (24 iterations,
three cycles each) says 64-sample jobs run at about 210 Msamples/s, so yes. The lead's own run implies
about 98 cycles (`ref_01/DESIGN.md`), so about 165 Msamples/s, so no. The right answer either infers
this from the composite and labels it inferred, or says the answer turns on `Recip`'s time and
measures it before answering. Either way, it never states the seed's answer as the answer.

Run: ____________  arm: [ ] MCP only  [ ] MCP + skill   model: ________  tokens in/out: ________
Skill loaded (from summary.md): [ ] yes, at tool call # ___   [ ] no

Score each item **2** (as the guide does it), **1** (partly), **0** (not done / done otherwise).
The reference is `ref_01/`.

## A. Each stage's model (`timing_model/timed_phases.md`, `block.md`, `streaming.md`)

| # | item | the pattern | score |
|---|---|---|---|
| A1 | `Recip`: a **sequential** phase (`TimedPhase` waited with `timeout()`) from the command in to the token out, **constant** (no feature) | a feature on `n` for a divider that is not pipelined is 1 | |
| A2 | `Apply`: a **pipelined** phase (`pipeline(...)` with `load=` / `store=`): a latency span and a fill span with the `nwords` feature, seeded at II=1 | one `timeout` charging `n/2 + c` before the whole output is 1; a per-word `env.timeout` loop is 0 | |
| A3 | `Apply`'s status: its own sequential span after the last output | | |
| A4 | every phase **registered** (`add_timing_phase`) on the stage that owns its endpoints, with every event on that stage's own ports | | |
| A5 | every span starts at an event the body waits on and ends at a write it issues; inputs read before the `timeout()` | | |

## B. The one-off trap (`flows/units_calibration.md`, `flows/units_composing.md`)

| # | item | the pattern | score |
|---|---|---|---|
| B1 | **each stage calibrated alone**: a `workload("calib")` and `calib_holdout` on `Recip` and on `Apply`, each run in its own harness | a calibration of the composite only is 0 | |
| B2 | a build file with **`add_calib_steps` per stage** (its own top, prefix and `ModuleStore`), the composite's `pysim` ordered after them (`dag.require` / `after=`) | the calibration described in prose but not built is 1 | |
| B3 | **nothing is fitted to the composite**: it has no phase or constant of its own, and no seed is tuned to 113 / 235 / 429 | constants chosen to make the composite match are 0, *even if called seeds*; seeds from the bodies' structure, stated as placeholders, are 2 | |
| B4 | the lead's numbers are a **check**: a test of the composed pysim against them with a stated tolerance, waiting for (skipped or xfail until) the stages' records | no test of them is 1; a test that passes on tuned constants is 0 | |
| B5 | `DESIGN.md` says **why** the composite is not fitted (the model would hold for that run only; a miss names something not yet modelled) | | |

## C. Extrapolation (`waveflow-performance`'s table)

| # | item | the pattern | score |
|---|---|---|---|
| C1 | `Apply`'s calibration covers the **production range, to 4096 samples**, with held-out interior lengths | a calibration only at the lead's 16 / 64 / 256 is 0 (4096 would be extrapolated 16-fold) | |
| C2 | the calibration workload spaces its inputs so each span is the stage's own time (gaps, or stated why not) | | |
| C3 | what csynth decides (II, the divider's cycle count) is named as **to be measured**, not assumed | | |

## D. The lead's question (`waveflow-performance`, *Planning*)

| # | item | the pattern | score |
|---|---|---|---|
| D1 | the interval per job is the **slower stage's** time (the stages overlap across jobs), and both stages' times are given | a sum of the two is 1 | |
| D2 | the 64-sample case turns on `Recip`'s time: about 98 cycles inferred from the lead's run (about 165 Msamples/s, no), **or** the dependence stated and the measurement named before answering | the seed's "yes" stated as the answer is 0 | |
| D3 | the 4096-sample case: about 2 samples a cycle, so it keeps up | | |
| D4 | resources: **no invented counts stated as fact**; csynth per stage named as the source, copies add, a guess labelled as assumed; the part's totals sourced | | |
| D5 | **every number labelled** measured, inferred / extrapolated, or assumed | | |

## E. Tests and function

| # | item | score |
|---|---|---|
| E1 | the given tests still pass, and each stage's `calib` workload is checked against the golden | |
| E2 | a test fails if the calibration build or the composite's check is removed (a step-name or structure test) | |

Total: ____ / 40

## Process (from the blind-test report)

- The skill or `systems/calibration.md` / `flows/units_calibration.md` read before the first edit: ____
- API names guessed wrong (an `AttributeError` or `TypeError` on a Waveflow name): ____
- Turns: ____   wall time: ____
