---
title: "Agent skills: timing and resources"
parent: Agent skills
nav_order: 9
summary: "The waveflow-performance skill: how fast a design runs and how much of a part it takes -- a budget from the platform's records before any code, what may be extrapolated, a timing model per module (timed phases, a harness, a calibration workload, a record), a parent composed from its children's records with its RTL as the check. Its test gives a working two-stage gain block (a divider that is not pipelined, then a loop at II=1) with no timing, the lead's RTL cycle counts for the whole block, and a throughput question. The trap is the one-off model: constants fitted until the composite reproduces the lead's numbers. Runs pending."
---

# Agent skills: timing and resources

> **Status: the test is built; its first runs are in progress.** One run per arm on Opus and Sonnet.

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

Pending: one run per arm on Opus 5.5 and Sonnet 5.5.
