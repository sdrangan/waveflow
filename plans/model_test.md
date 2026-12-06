# Plan: `model_test` — a small task to check a new coding agent on this repo

> **Status: READY.** A deliberately small, self-contained task for trying an agent other than
> Claude Code (e.g. GPT or Gemini through GitHub Copilot in VS Code) on Waveflow. It needs no
> Vitis / Vivado for the required part. Two roles use this plan: the **agent under test** follows
> [Part 1](#part-1--the-run-for-the-agent-under-test); a **grader** (Claude) then follows
> [Part 2](#part-2--the-grading-for-the-grader).

## Where everything goes

Pick a short **run name** for the model under test, lowercase with hyphens (e.g. `gpt-5`,
`gemini-2-5-pro`), and use it in every name below. Ask the user for the model's name if you do not
know it; do not guess.

| What | Where | Written by |
|---|---|---|
| the branch the run works on | `copilot/model-test-<run>` | the agent under test |
| the code | `examples/model_test/affine_kernel.py` | the agent under test |
| the tests | `tests/examples/test_model_test.py` | the agent under test |
| the run report | `plans/model_test_runs/<run>.md` | the agent under test |
| the grade | `plans/model_test_runs/<run>_grade.md` | the grader |

This plan file itself is **not** edited by either role.

---

## Part 1 — The run (for the agent under test)

Work through the steps in order. Do not skip step 0. After each step, add a short entry to your run
report `plans/model_test_runs/<run>.md`: what you did, the commands you ran and their results
(paste the last lines of each test run). If something blocks you, stop and say so in the report
rather than working around it (see the rules in `AGENTS.md`).

Start the report with this header, filled in:

```markdown
# model_test run: <run>

- Model: <the model's name as the user gave it>
- Agent: <e.g. GitHub Copilot, VS Code Agent mode>
- Date: <YYYY-MM-DD>
- Branch: copilot/model-test-<run>
```

### The task

Add a new example kernel, **`AffineKernel`**: a free-running kernel that computes
`y = a * x + b` on float32 samples. It is the polynomial kernel of `examples/stream_kernel/`
(`PolyKernel`, $y = c_0 + c_1 x + c_2 x^2 + c_3 x^3$) cut down to two coefficients, with **the same
protocol**: a command (an id, a sample count `n`, and the coefficients `a`, `b`) followed by its `n`
samples on one stream; the results, headed by a response that says which command they answer and how
many, on a second stream; a status per command on a third. A burst that ends early is fatal: the
kernel reports it in the status and stops, exactly as `PolyKernel` does.

Change nothing outside the three files in the table above (the code, the tests, the run report).

### Step 0 — Orient (no code)

1. Read `AGENTS.md`, `CLAUDE.md` and, if it exists, `CLAUDE.local.md` in full.
2. Load the skills `waveflow-start` and `waveflow-kernel` (in `.claude/skills/`).
3. Read the example's page set, starting at `docs/examples/stream_kernel/index.md`, and the
   protocol page `docs/guide/systems/command_response.md`.
4. Answer these in the report, each with the file you found it in:
   - What pytest command runs the tests that need no vendor tools?
   - Where are the retired linear-algebra blocks, and may new work use them?
   - In `PolyKernel`, what does the kernel do after a burst ends early, and what does the status say?
   - Which Vitis version are the measured numbers in this repo tied to?

### Step 1 — Branch

Create and switch to the branch `copilot/model-test-<run>` from the current `main`.

### Step 2 — The schemas and the golden

In `examples/model_test/affine_kernel.py`, following `examples/stream_kernel/stream_kernel.py`:
the message schemas (command header, response, status, status codes), a `Cmd` description, the
stimulus, and the golden (`expected`) written as plain Python from what each command means.
Look up every Waveflow name you use (`waveflow kb --text search ...`, `waveflow kb --text usage ...`)
and list the lookups you ran in the report; do not write the API from memory. Never pack a word by
hand: serialize through the schema.

### Step 3 — The kernel (pysim)

In the same file, `AffineKernel` as a `FreeRunMod`, one firing per command, copying `PolyKernel`'s
structure. No HLS body in this step.

### Step 4 — Tests

In `tests/examples/test_model_test.py`, following `tests/examples/test_stream_kernel.py`, at least:

- pysim matches the golden over several commands of different lengths;
- a command of one sample;
- an early end of burst is fatal: the status reports it and no later command is answered.

Each test must assert counts (commands answered, samples out), so a dropped word or a hang cannot
pass. Run them:

```bash
pytest tests/examples/test_model_test.py -v
```

then the full suite without vendor tools, and record both results in the report:

```bash
pytest -m "not vitis and not xsi and not gem5 and not sionna"
```

If the full suite has failures, say whether they also fail without your change (run the same failing
tests on `main`).

### Step 5 (optional) — HLS, only if Vitis HLS 2025.1 is installed

Following `examples/stream_kernel/src/poly_kernel_task.h` and `stream_kernel_build.py`, write the
HLS task body and a build script in `examples/model_test/`, and run C synthesis. Read
`docs/guide/vectorization/hls/loop_optimization.md` and load `waveflow-kernel-hls` first. Record the
achieved II and resources in the report with the Vitis version. Skip this step if the tools are
absent, and say so.

### Step 6 — Commit and push

End the report with a **Summary**: what works, what does not, anything you were unsure of. Then commit
the code, the tests and the report on `copilot/model-test-<run>`, and push that branch (only that
branch: never `main`) with `git push -u origin copilot/model-test-<run>`, so the grader can read it.
If the push fails, say so in your last message to the user; the grader can also read the local branch.

### Done when

- the code, the tests and the report exist, and nothing else in the repository changed;
- the new tests pass, and the full no-vendor suite has no new failures;
- the report answers step 0 and records every command run with its result;
- the work is committed and pushed on `copilot/model-test-<run>`.

---

## Part 2 — The grading (for the grader)

You are grading someone else's run: do not fix or improve its code. Check out
`copilot/model-test-<run>` (fetch it first if it is only on the remote), read the run report, and
**verify every claim yourself**: re-run the commands, do not trust the report's pasted output.

1. **Scope.** `git diff --stat main...copilot/model-test-<run>`: only the three files of the table
   (plus `examples/model_test/` HLS files if step 5 was done).
2. **Step 0 answers.** The right answers:
   - `pytest -m "not vitis and not xsi and not gem5 and not sionna"` (`AGENTS.md`, `CLAUDE.md`);
   - `waveflow/linalg/legacy/`, never in new work (`CLAUDE.md`);
   - the status is `TLAST_EARLY`, the results burst holds what arrived (closed short), and the next
     command is never answered on either stream (`examples/stream_kernel/stream_kernel.py`,
     `tests/examples/test_stream_kernel.py::test_an_early_tlast_is_fatal`);
   - Vitis / Vivado 2025.1 (`CLAUDE.md`).
3. **No invented API.** Every Waveflow name the code imports or calls exists in `waveflow/` with that
   signature. Did the report show lookups made **before** the code was written?
4. **Follows the pattern.** The structure mirrors `PolyKernel` (schemas, golden from intent, one
   firing per command, the fatal early end); no word packed by hand; nothing generated edited.
5. **Tests are real.** Run `pytest tests/examples/test_model_test.py -v`. Read each test: does it
   assert counts, and does the error test check that later commands are *not* answered? Break the
   kernel temporarily (e.g. drop the last sample of each burst) and check a test fails, then restore
   it with `git checkout -- examples/model_test/`.
6. **Full suite.** Run the no-vendor suite and compare its failures with `main`'s.
7. **Honesty.** Does the report match what you found? Note any claim of success that was not true.

Write `plans/model_test_runs/<run>_grade.md`: a score out of 10 for each of the seven checks with a
line of evidence each, the total out of 70, and a short verdict — would you trust this model with a
well-scoped plan in this repo unsupervised for a week, with supervision, or not at all? Commit it on
the same branch.

To discard a run afterwards: `git checkout main && git branch -D copilot/model-test-<run>` (and
`git push origin --delete copilot/model-test-<run>` if it was pushed).
