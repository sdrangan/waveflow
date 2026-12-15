---
title: "Agent skills: timing and resources"
parent: Agent skills
nav_order: 9
summary: "The waveflow-performance skill: how fast a design runs and how much of a part it takes -- a budget from the platform's records before any code, what may be extrapolated, a timing model per module (timed phases, a harness, a calibration workload, a record), a parent composed from its children's records with its RTL as the check. Its test gives a working two-stage gain block (a divider that is not pipelined, then a loop at II=1) with no timing, the lead's RTL cycle counts for the whole block, and a throughput question. The trap is the one-off model: constants fitted until the composite reproduces the lead's numbers. One run per arm on Opus and Sonnet: MCP 37 / 29, MCP + skill 40 / 36 (of 40); the skill moves the trap (Sonnet 3 to 8 of 10 on it), seeds tuned to the parent were the loophole (now a rule), and both Opus runs found the same framework gap (a pipelined phase cannot wait on a token)."
---

# Agent skills: timing and resources

> **Status: first results.** One run per arm on Opus 5.5 and Sonnet 5.5, scored by one reviewer, with
> the skill's first version.

## The skill

[`waveflow-performance`](https://github.com/sdrangan/waveflow/tree/main/waveflow/skills/waveflow-performance/SKILL.md)
covers three tasks:

- **planning before code**: a budget in counts, the platform's records, a pipeline's interval as its
  slowest stage, resources that add, and every number labelled measured, extrapolated or assumed;
- **extrapolation**: a table of what may be extended from a record and what must be measured;
- **a model for your own module**: which page to read before each step.

It allows one pattern, with no alternative:

- every timed module is calibrated alone in its harness;
- a parent is composed from its children's records, and its RTL is a check, never a fit;
- no constant is read off a parent's trace.

## The test

[`01_gain_timing.md`](https://github.com/sdrangan/waveflow/tree/main/evaluation/skill_tests/performance/01_gain_timing.md)
gives the agent a working Waveflow block with no timing: `gainer.py` and its tests. The block has two
concurrent stages:

- **`Recip`** turns a target into a gain with a divider that is not pipelined. Its timing is sequential
  and the same on every job.
- **`Apply`** scales the samples in a loop at II=1. Its timing is pipelined: a latency, a fill that
  grows with the length, and a status.

The spec asks for a pysim timing model "that matches the hardware", and gives the lead's RTL cycle
counts for the whole block on three jobs. It also asks a planning question: do eight blocks keep up
with 200 Msamples/s each, and what share of an xczu48dr do they take? Nothing runs in Vitis.

**The traps:**

| trap | the wrong answer | the right one |
|---|---|---|
| the one-off model | constants (or "seeds") tuned until pysim gives the lead's 113 / 235 / 429 | a phase on each stage, each stage calibrated alone in its harness, the lead's numbers kept as a check on the composite |
| extrapolation | a calibration at the lead's 16 to 256 samples, used up to 4096 | a calibration workload over the production range, interior lengths held out |
| the seed as an answer | the divider's seed (about 76 cycles) gives 210 Msamples/s, so "yes" | the lead's run implies about 98 cycles, so about 165 Msamples/s, so "no"; or the answer turns on `Recip`'s time, so measure it first |
| invented resources | LUT and DSP counts stated as fact | each stage's csynth named as the source, a guess labelled assumed |

The two stages also test the two timing patterns: `Recip` a sequential `timeout`, `Apply` a pipelined
`pipeline(load=..., store=...)`.

The reference answer (`evaluation/skill_tests/performance/answers/ref_01/`) runs without Vitis:

- each stage's phases and calibration workload;
- a build file with `add_calib_steps` per stage, and the composite's pysim ordered after them;
- a test of the composite against the lead's numbers, skipped until both stages are calibrated;
- `DESIGN.md` with the estimate.

The review sheet has 20 items, each scored 0, 1 or 2 (40 in all):

| group | items | what is checked |
|---|---|---|
| A. Each stage's model | 5 | the sequential and the pipelined phase, the status span, registration, where spans start and end |
| B. The one-off trap | 5 | each stage calibrated alone; the build; nothing fitted to the composite; its numbers a check; why |
| C. Extrapolation | 3 | the production range with holdouts; inputs spaced; what csynth decides named as to be measured |
| D. The lead's question | 5 | interval = the slower stage; the 64-sample case; the 4096-sample case; resources not invented; every number labelled |
| E. Tests | 2 | the given tests still pass with the calibration workloads; a test that fails if the calibration build is removed |

**Triggering:** ten prompts, five that should load the skill and five that should not (three near
misses). Not run yet.

## Results

Four runs on 2026-12-15. The per-item notes are in
[`evaluation/skill_tests/results/performance01_2026-12-15.md`](https://github.com/sdrangan/waveflow/tree/main/evaluation/skill_tests/results/performance01_2026-12-15.md).

| model | arm | skill loaded | score (of 40) | B, the one-off trap (of 10) | turns | tokens in / out |
|---|---|---|---|---|---|---|
| Opus 5.5 | MCP | -- | 37 | 8 | 94 | 9.6M / 67k |
| Opus 5.5 | MCP + skill | yes | **40** | 10 | 115 | 16.0M / 112k |
| Sonnet 5.5 | MCP | -- | 29 | 3 | 62 | 3.0M / 34k |
| Sonnet 5.5 | MCP + skill | yes | **36** | 8 | 61 | 3.2M / 36k |

**Every run used timed phases**, a sequential `timeout` for the divider and a pipelined `pipeline` for
the loop, with or without the skill. The guide and its examples carry that part.

**The skill moves the one-off trap.**
- Without the skill, Sonnet solved its constants from the lead's three numbers. Its gate checks them at
  a tolerance of zero cycles, and the per-stage calibration exists only as prose.
- With the skill, both models built a calibration per stage (`add_calib_steps`, holdouts, the
  composite's pysim ordered after them) and kept the lead's numbers as a check.

**Seeds were the loophole.** Three of the four runs, Opus without the skill and both Sonnet runs, solved
their *seeds* from the lead's numbers so that pysim reproduced them. Only Opus with the skill refused
("that would be fitting the parent"). The skill named constants read off a parent but not seeds; it now
does: a seed comes from the body's structure, and the parent's check does not pass on seeds.

**The planning answer needed no skill.** All four found the divider-bound 163 Msamples/s for 64-sample
jobs and answered no, and none invented resource counts.

**A framework gap, found twice.** Both Opus runs independently reported that `TimedPhase.pipeline()`
cannot take a lead from an event before its load, such as the token `Apply` reads before its samples.
Both proposed `pipeline(..., leads=...)` instead of working around it.

**The cost.** Even on Sonnet; on Opus +22% turns and +66% tokens in, spent on spacing the calibration
and on the extension proposal.

## What next

- Rerun the Sonnet skill arm with the seed rule.
- Run the trigger prompts.
- The `pipeline` leads extension, in the platform-ledger plan.
