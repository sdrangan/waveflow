# Plan: "Try it in Claude" -- a two-minute entry point for a wireless researcher

Hand-off plan, written 2026-12-17. Start here; everything it names is in the repo.

## Goal

A wireless researcher with no hardware experience opens the Waveflow site, clicks **Try it in Claude**,
types *"How would I build X in hardware?"*, and within about two minutes gets three things back in a
claude.ai chat:

1. **An architecture**: the blocks, which come from the library (an FFT, the systolic engine) and which
   are small kernels of their own, what each talks to, and the rate check. This is the answer the
   `waveflow-architecture` skill already gives (`waveflow/skills/waveflow-architecture/`; session
   history in commits `e882291`..`829be12`, PR #332).
2. **A cost, when they ask** (decided 2026-12-17: the first answer is fast -- architecture and a rate
   check; resources wait until asked, in chat and on the diagram): "about N % of the DSPs of an
   RFSoC 4x2 at 250 MHz", computed from Waveflow's calibrated
   records on `xczu48dr_250mhz_vitis2025_1` where the blocks have records. A block with no record is
   named as unpriced, not guessed.
3. **Something running**: the pysim of the closest curated example, run in the chat's sandbox, with a
   plot (a detection curve, a latency histogram, queue depth over time).

It ends with an invitation to the full flow (`docs/gettingstarted/agents.md`: Claude Code plus `waveflow init`)
for building the real design.

It must be **fun, fast and simple**: no install on the researcher's machine, no GitHub account, no
settings to change if that can be avoided, and nothing Waveflow-specific for them to learn first.

Not a goal: building the design in the chat. The chat answers and shows; building is Claude Code's job.

## What exists today (measured 2026-12-17, in a cloud container)

| step | today | time |
|---|---|---|
| `git clone --depth 1` | 246 MB, of which `examples/` is 160 MB (build outputs, traces) | 9 s |
| `pip install -e .` | all runtime deps (numpy, pandas, simpy, sklearn, matplotlib, mcp, openai, ...) | 26 s |
| `waveflow kb --text search "PRACH detector FFT correlation"` | right pages (`fft_corr`, `systems/library.md`) | 2 s |

- `waveflow kb` reads the guide and the examples **from a checkout**: `waveflow/mcp/knowledge/roots.py`
  raises `RootNotFound` for a non-editable wheel. The bundle for that case was deliberately deferred
  (`plans/accel_mcp.md`). This plan needs it.
- **The wheel built today is not publishable** (`pip wheel .`, 2026-12-17): 23 MB, of which 19 MB is
  `examples/` installed as a **top-level `examples` package** in site-packages (from
  `include = ["waveflow*", "scripts*", "examples*"]` in `pyproject.toml`), no `docs/`, and
  `waveflow kb` fails from it with `RootNotFound`. Stage 2 fixes both.
- The skills live in `waveflow/skills/` and are copied to `.claude/skills/` and `.agents/skills/`.
  **A claude.ai chat does not read either folder.** It reads what a command prints.
- A first budget from records is a recipe in the `waveflow-performance` skill ("Planning: a budget
  before code"), done by the agent in Python. There is no command for it. The record machinery is in
  `waveflow/calib/record_store.py` and `waveflow/build/system_estimate.py`.
- The curated examples are listed by `waveflow kb --text examples`. Few run in seconds without
  generated artifacts. None is labelled as a quick demo.

## The researcher's path

1. **The landing page** (`docs/index.md`, and a short section in `docs/gettingstarted/agents.md`) gets a
   **Try it in Claude** block: three or four buttons with an example question each, plus "your own
   idea". Each is a link `https://claude.ai/new?q=<url-encoded prompt>` that opens a new chat with the
   prompt typed in. The researcher edits the blank and presses Enter.
2. **The prompt** (kept short, under about 600 characters, and versioned in the repo as
   `docs/try/prompt.md` so the buttons and the tests share one text):

   > I'm a wireless researcher with no hardware experience. Use Waveflow
   > (github.com/sdrangan/waveflow) to answer. In your code sandbox run
   > `pip install waveflow && waveflow quickstart` and follow what it prints. Then: **how would I build
   > ___ in hardware?** Keep it short, and show me something running.

3. **`waveflow quickstart`** prints, in about 300 lines at most, everything the chat needs: the role
   (an architect answering in chat, no files written), the picture of a Waveflow design, the library
   catalog with costs, the three steps (architecture, `waveflow estimate`, `waveflow demo`), the
   commands for looking more up (`waveflow kb ...`), and how to end (offer the Claude Code flow).
4. Claude answers, runs `waveflow estimate` on the blocks it chose, runs `waveflow demo <closest>`,
   shows the plot, and ends with the invitation.

**Interim, 2026-12-17:** until `waveflow quickstart` exists, the steps live in an "Ask an AI
assistant" section near the top of `README.md` and `docs/index.md`. A chat given the repository's or
the site's link fetches that page, so "Using github.com/sdrangan/waveflow, how would I build X in
hardware?" is the whole prompt. Stage 5 replaces those steps with `pip install ... && waveflow
quickstart`; keep the two pages' sections identical until then.

## Work, in stages

Each stage ends with its gate. Stop at each gate and report.

### Stage 1: the install path in a claude.ai sandbox (the main risk; do it first)

The sandbox behind claude.ai's code execution may reach only package registries, depending on the
account's network setting. github.com may be refused. This cannot be tested from a cloud container. It
needs a person in a claude.ai chat.

1. With the user, in a claude.ai chat: try `pip install git+https://github.com/sdrangan/waveflow`, a
   shallow clone, and (once Stage 2 has a wheel) `pip install <wheel>`. Record which network setting
   allows which, and how long each takes.
2. Decide with the user: **publish to PyPI** (recommended: it works under "package managers only",
   and it is a public release under the Waveflow Research License, so it is their decision), or a
   wheel attached to a GitHub release, or a clone. Record the decision here.

Gate: one install path that works in a default claude.ai chat, with its time.

### Stage 2: a wheel that carries the knowledge base

1. At build time, bundle what the index reads into the package as data (for example
   `waveflow/_kb/`): `docs/guide/`, `docs/examples/`, and the source of the curated examples only
   (`*.py`, `*.md`, small `*.json` / `*.yaml`), not their build outputs, traces or generated HLS. Target
   a wheel under about 20 MB.
2. `roots.py` gains a third resolution step: the bundled tree, after `WAVEFLOW_KB_ROOT` and the walk up
   to a checkout. An editable install keeps reading the live checkout.
3. Stop shipping `examples` and `scripts` as top-level packages: they only exist under `waveflow/_kb/`.
   Set the distribution name to `pywaveflow` and add `.github/workflows/publish.yml` (build on a tag,
   publish with trusted publishing; first to TestPyPI).
4. Tests in `tests/mcp/` (or wherever the knowledge tests live): the index built from the bundle finds
   the same top hits as the checkout for a fixed set of queries; a wheel built in CI installs in a
   fresh venv and `waveflow kb --text examples` works.

Gate: in a fresh venv, `pip install <wheel>` then `waveflow kb --text search ...` works, and the
install takes under 40 s.

**Done 2026-12-17** (commit "Wheels carry the knowledge base"): `build_backend/waveflow_build.py`,
`waveflow/mcp/knowledge/bundle.py`, the `roots.py` fallback, `setup.py`, the `pywaveflow` name,
`.github/workflows/publish.yml`, `tests/mcp/test_kb_bundle.py`.  The wheel is 6.5 MB (was 23 MB),
has only `waveflow` at the top, and its index equals the checkout's (450 pages, 31 examples, 6074
chunks).  Two routes, both building the same wheel: **the latest main**,
`pip install git+https://github.com/sdrangan/waveflow` (the package is in flux; this is the default
for the button while github.com is reachable), and **PyPI** releases from a `v*` tag, for sandboxes
that reach only package registries.  Not yet verified: the `git+` route end to end (the container ran
out of memory), and the workflow's first run.

### Stage 3: `waveflow estimate` -- a cost from records

A CLI over the existing record store, not a new model.

1. Input: blocks and their parameters, on the command line or as a small YAML/JSON
   (`SsrFft L=2048 R=4`, `SystolicEngine ...`, `MemRStream ...`, `kernel lanes=4 dsp_per_lane=...`).
   Output: per block and in total, LUT / FF / DSP / BRAM / URAM, throughput and latency at the
   platform's clock, the fraction of the part, and where each number comes from (a record, an
   interpolation the performance skill allows, or "no record").
2. It **refuses** what it has no record for, saying so, and never extrapolates past what
   `waveflow-performance` permits. A small kernel of the user's own is given a rough range with that
   label.
3. Default platform `xczu48dr_250mhz_vitis2025_1`, naming Vitis 2025.1 in its output.
4. Tests: its numbers equal the records for every library configuration it covers; an unknown block
   is refused.

Gate: an estimate for the PRACH answer from the blind run in PR #332 that matches a hand-made budget
from the same records.

### Stage 4: `waveflow demo` -- something running in seconds

1. Choose three or four curated examples whose pysim runs in under about 30 s on a laptop-class CPU
   with only the wheel installed (no Vitis, no generated artifacts), and that cover what researchers
   ask: an FFT-based correlator (`fft_corr`), a shared-unit detector with queueing (a small
   `aoa_detect` or `os_filterbank` scenario), a filter (`fir_block` or `mm_fir`), and a matrix product
   (the systolic engine).
2. `waveflow demo <name>` runs a small scenario, prints a few lines of results (throughput, latency,
   bit-exactness against the golden), and saves one PNG. `waveflow demo --list` says, in a
   researcher's words, what each shows.
3. Tests: each demo runs under its time limit and its PNG exists. Mark them so they run in the fast
   suite.

Gate: each demo under 30 s in a fresh venv from the wheel.

### Stage 5: `waveflow quickstart` -- the map, printed

1. Generated from the sources it summarizes, so it cannot drift: the `waveflow-architecture` skill's
   picture and questions, the catalog in `docs/guide/systems/library.md` with the costs that
   `waveflow estimate` would give, the list from `waveflow demo --list`, and the closing invitation.
2. Written for a researcher's chat, not for a coding agent: answer in chat, no files, short, plain
   words, a plot when one helps, every number named with its source and tool version.
3. Under about 300 lines; a test pins that and checks that every command it names exists.

Gate: in a claude.ai chat, the prompt from `docs/try/prompt.md` with "a 5G NR PRACH detector" reaches
an answer with an architecture, an estimate and a plot.

### Stage 6: the buttons and the page

1. `docs/try/prompt.md` holds the prompt and the example questions; a small script builds the
   `claude.ai/new?q=` links from it, so the page and the tests use one text.
2. The **Try it in Claude** block on `docs/index.md` (near the top, before "Results so far") and in
   `docs/gettingstarted/agents.md`, plus a line in `README.md`.
3. Check the links render on github.io (`just-the-docs`) and open a chat with the prompt filled in.
4. The prompt names the exact install command (`pip install git+https://github.com/sdrangan/waveflow`,
   or `pip install pywaveflow` once published), so the person's own words ask for it. Found in a
   test on 2026-12-17: when only a fetched README asked for the install, Claude Code's auto mode
   stopped for approval, and the agent then wrote its own venv command (`python -m venv -q`, an
   invalid option), which failed and needed a second approval. With the command in the prompt
   there is nothing to improvise, and at most one approval.

Gate: the buttons work from the published site.

### Stage 7: the test with people's eyes

`waveflow blind-test` runs Claude Code, not a claude.ai chat, so this is by hand, with the user:

1. Each button in a fresh claude.ai chat, on Sonnet 5.5 and Opus 5.5 (record which), with memory off.
2. Record per run: time to the first answer, whether it ran `quickstart`, whether the architecture
   follows the skill (library blocks only for hard parts), whether the estimate came from
   `waveflow estimate` (not from the model's general knowledge), whether a demo ran and its plot showed,
   and anything that would confuse a researcher.
3. Results in `docs/evaluation/try_in_claude.md`, like the agent-skills pages
   (`docs/evaluation/agent_skills/`).

Gate: at least three of four buttons reach all three results in under about two minutes, on both
models.

## Decisions for the user

- **D1: the install path** (Stage 1): **decided 2026-12-17: PyPI.** The user owns `pywaveflow` there
  (0.0.1, a placeholder); `waveflow` was unclaimed on that date. The distribution keeps the name
  `pywaveflow` (`pip install pywaveflow`), the import and the command stay `waveflow`. Publish from
  GitHub Actions with PyPI trusted publishing (no token in the repo), once Stage 2's wheel passes its
  gate.
- **D2: chat or Claude Code on the web first.** Recommended: claude.ai chat for the button, with
  Claude Code (`waveflow init`) as the next step. Claude Code on the web can run the whole flow but
  needs a GitHub connection and a repository of the researcher's own.
- **D3: the demos** (Stage 4): which three or four examples.

## Risks

- **The sandbox's network.** If neither PyPI nor GitHub is reachable by default, the prompt must say
  how to allow it, which costs the "no settings" goal. Stage 1 finds out before anything is built.
- **The model answers from its own knowledge** and skips `quickstart`. The prompt and the printed text
  must make running the commands the obvious first move; Stage 7 measures it.
- **Numbers out of their range.** `waveflow estimate` must refuse rather than extrapolate; every
  number names its platform and tool version (CLAUDE.md: a measured number belongs to a tool version).
- **Install time** grows with dependencies. If it exceeds about 40 s, consider making `mcp` and
  `openai` optional extras for this path.
