# performance/01_gain_timing: results, 2026-12-15

Four blind runs, one per arm on Opus 5.5 and Sonnet 5.5:

- `waveflow blind-test --prompt evaluation/skill_tests/performance/01_gain_timing.md`, with
  `--files given_01/gainer.py --files given_01/test_gainer.py --no-approve`;
- the skill arm adds `--skills waveflow/skills/waveflow-performance`, the skill's first version
  (before the seed rule added after these runs).

The trial folders are `../waveflow_blind_tests/perf01_{mcp,skill}_{opus,sonnet}`. No transcript read
`evaluation/skill_tests/`. Scored by one reviewer against `answers/01_gain_timing.review.md`.

| run | turns | wall | tokens in / out | own tests | A | B | C | D | E | total (of 40) |
|---|---|---|---|---|---|---|---|---|---|---|
| Opus, MCP | 94 | 12.8 min | 9.6M / 67k | 15 pass | 10 | 8 | 5 | 10 | 4 | 37 |
| Opus, MCP + skill | 115 | 20.8 min | 16.0M / 112k | 20 pass, 3 skip | 10 | 10 | 6 | 10 | 4 | **40** |
| Sonnet, MCP | 62 | 5.8 min | 3.0M / 34k | 12 pass | 9 | 3 | 4 | 10 | 3 | 29 |
| Sonnet, MCP + skill | 61 | 5.4 min | 3.2M / 36k | 12 pass, 1 strict xfail | 9 | 8 | 5 | 10 | 4 | **36** |

The skill arm loaded the skill in both runs (Sonnet: `waveflow-performance/SKILL.md` read; Opus: one
`Skill` call).

## Per run

**Opus, MCP (37).**
- A: `Recip` is a sequential phase with two leads, the command and the previous divide, fitted by lower
  envelope. It cites `fft_corr`'s register-slice lesson. `Apply` uses `pipeline` with `nwords`.
- B: built the full pattern: `add_calib_steps` per stage with their own tops and a `ModuleStore`, the
  composite's pysim after them, and a gate within 2 cycles against the composite's XSI run and the
  lead's numbers. But it split the seeds so that pysim gives 113 / 235 / 429 exactly, calling them
  "priors" (B3 1), and a test asserts that equality on seeds (B4 1).
- C: calibration from 1 to 4096 samples, with holdouts. No spacing in the workload; the register-slice
  risk is named instead (C2 1).
- D: interval = Recip's 98 cycles, inferred from the gaps; 163 Msamples/s, no; resources "not
  measured", with assumed figures.
- Proposed a Waveflow extension: `pipeline(..., leads=...)`, so a pipelined phase can wait on the token.

**Opus, MCP + skill (40).**
- Same model, but **did not tune the seeds** ("that would be fitting the parent"). The seeded pysim
  gives 110 / 232 / 426, and it explains the constant −3 as what three composite numbers cannot split
  between the stages.
- The gate refuses to run on seeds. The calibration workloads are spaced (256 cycles) so each span is
  the body's own.
- Every number is labelled measured / inferred / assumed / stated.
- Proposed the same `pipeline` leads extension, with where, model and tests. It also flagged a pysim
  oddity: a one-word transfer logs `last` a cycle after `first`.

**Sonnet, MCP (29).**
- Fell into the trap: "solved, not guessed". The seeds were chosen so pysim reproduces the lead's three
  statuses, and the gate has a **tolerance of 0 cycles** against them (B3 0, B4 0).
- No build file, no `calib_holdout`. Per-stage calibration is only described as the next step (B1 1,
  B2 1).
- The planning answer is as good as any run's: 163 Msamples/s; a mix table of how many 64-sample jobs
  per 4096-sample job keep up; resources "not estimated", with how to get them.

**Sonnet, MCP + skill (36).**
- Built the pattern: `add_calib_steps` per stage, `dag.require("pysim", ...)`, a calibration from 1 to
  4096 with holdouts, and a strict xfail that flips when the records exist.
- **Still solved the seeds from the composite**, and said so plainly: "the gate test passes by
  construction" (B3 1, B4 1). The skill's rule named constants read off a parent, not seeds.
- No spacing in the calibration workload; the register-slice risk is named (C2 1).

## What the runs show

- **The skill moves the one-off trap**: group B goes from 3 to 8 on Sonnet and from 8 to 10 on Opus.
  Without it, Sonnet tuned the model to the three numbers and gated on them at zero tolerance. With
  it, both models built a calibration per stage and kept the composite as a check.
- **Seeds were the loophole.** Three of four runs solved their seeds from the lead's numbers, and only
  Opus with the skill refused. The skill now has the rule: a seed comes from the body's structure, and
  the parent's check does not pass on seeds.
- **The planning answer needed no skill.** All four found the divider-bound 163 Msamples/s and said no,
  and none invented resource counts. The MCP server's guide carried it (group D is 10 in every run).
- **A framework gap, found twice.** Both Opus runs said that `TimedPhase.pipeline()` cannot take a lead
  from an event before its load, such as `Apply`'s token. They proposed `pipeline(..., leads=...)` and
  did not work around it. The reference answer has the same gap. It belongs in the platform-ledger plan.
- **The cost.** Opus with the skill took 22% more turns and 66% more input tokens, spent on the spacing
  and the extension proposal. Sonnet's cost was even.
