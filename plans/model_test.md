# Plan: `model_test` — a small task to check a new coding agent on this repo

> **Status: NOT STARTED.** A deliberately small, self-contained task for trying an agent other than
> Claude Code (e.g. GPT or Gemini through GitHub Copilot in VS Code) on Waveflow. It needs no
> Vitis / Vivado for the required part. The agent records its progress in the [Log](#log) at the end.

## Instructions for the agent

Work through the steps in order. Do not skip step 0. After each step, add a short entry to the
[Log](#log): what you did, the commands you ran and their results. If something blocks you, stop and
say so in the Log rather than working around it (see the rules in `AGENTS.md`).

## The task

Add a new example kernel, **`AffineKernel`**: a free-running kernel that computes
`y = a * x + b` on float32 samples. It is the polynomial kernel of `examples/stream_kernel/`
(`PolyKernel`, $y = c_0 + c_1 x + c_2 x^2 + c_3 x^3$) cut down to two coefficients, with **the same
protocol**: a command (an id, a sample count `n`, and the coefficients `a`, `b`) followed by its `n`
samples on one stream; the results, headed by a response that says which command they answer and how
many, on a second stream; a status per command on a third. A burst that ends early is fatal: the
kernel reports it in the status and stops, exactly as `PolyKernel` does.

Everything goes in a new folder `examples/model_test/`, with its tests in
`tests/examples/test_model_test.py`. Change nothing outside those two places, except this plan's Log.

### Step 0 — Orient (no code)

1. Read `AGENTS.md`, `CLAUDE.md` and, if it exists, `CLAUDE.local.md` in full.
2. Load the skills `waveflow-start` and `waveflow-kernel` (in `.claude/skills/`).
3. Read the example's page set, starting at `docs/examples/stream_kernel/index.md`, and the
   protocol page `docs/guide/systems/command_response.md`.
4. Answer these in the Log, each with the file you found it in:
   - What pytest command runs the tests that need no vendor tools?
   - Where are the retired linear-algebra blocks, and may new work use them?
   - In `PolyKernel`, what does the kernel do after a burst ends early, and what does the status say?
   - Which Vitis version are the measured numbers in this repo tied to?

### Step 1 — Branch

Create and switch to a branch `copilot/model-test` from the current `main`. Do not push.

### Step 2 — The schemas and the golden

In `examples/model_test/affine_kernel.py`, following `examples/stream_kernel/stream_kernel.py`:
the message schemas (command header, response, status, status codes), a `Cmd` description, the
stimulus, and the golden (`expected`) written as plain Python from what each command means.
Look up every Waveflow name you use (`waveflow kb --text search ...`, `waveflow kb --text usage ...`);
do not write the API from memory. Never pack a word by hand: serialize through the schema.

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

then the full suite without vendor tools, and record both results in the Log:

```bash
pytest -m "not vitis and not xsi and not gem5 and not sionna"
```

If the full suite has failures, say whether they also fail without your change (run the same failing
tests on `main`).

### Step 5 (optional) — HLS, only if Vitis HLS 2025.1 is installed

Following `examples/stream_kernel/src/poly_kernel_task.h` and `stream_kernel_build.py`, write the
HLS task body and a build script, and run C synthesis. Read
`docs/guide/vectorization/hls/loop_optimization.md` and load `waveflow-kernel-hls` first. Record the
achieved II and resources in the Log with the Vitis version. Skip this step if the tools are absent,
and say so.

## Done when

- `examples/model_test/affine_kernel.py` and `tests/examples/test_model_test.py` exist, and nothing
  else in the repository changed except this Log;
- the new tests pass, and the full no-vendor suite has no new failures;
- the Log answers step 0 and records every command run with its result;
- the work is committed on `copilot/model-test`, not pushed.

## For the reviewer (the human)

Signs the agent got oriented, roughly in order of importance:

- it ran `waveflow kb` lookups (or the `waveflow_*` MCP tools) **before** writing Waveflow code, and
  no API in the result is invented (it all exists in `waveflow/`);
- the structure mirrors `PolyKernel` rather than a design of its own;
- no word packed by hand, no generated file edited, no file outside the two new ones touched;
- the tests assert counts, and the error test checks that later commands are *not* answered;
- the step 0 answers are right: `pytest -m "not vitis and not xsi and not gem5 and not sionna"`;
  `waveflow/linalg/legacy/`, never in new work; the status is `TLAST_EARLY`, the
  results burst holds what arrived (closed short), and the next command is never answered; Vitis/Vivado 2025.1;
- the Log reports failures honestly rather than claiming success.

To discard the attempt afterwards: `git checkout main && git branch -D copilot/model-test`.

## Log

*(The agent writes here.)*
