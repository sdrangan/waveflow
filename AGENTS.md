# Agent instructions: the Waveflow repository

Waveflow is a Python-native hardware design platform: one Python source is the single source of
truth for the simulation, the Vitis HLS kernel, its testbench, the firmware and the docs. It is
recent and specialised, so assume you do not know its API: look every name up before using it.

This file is for any coding agent opened on this repository, whether the task is to *use* Waveflow
(try it, answer a question about it, build a design) or to *develop* it. Claude Code reads it
through `CLAUDE.md`, which adds the developer notes (architecture, test markers, toolchain); other
agents should read `CLAUDE.md` too when changing Waveflow itself.

## Set up

Python 3.10+. In a virtual environment, from the repository root:

```bash
pip install -e ".[dev]"
waveflow kb --text browse          # checks the install: lists the guide and the examples
```

The install must be editable (`-e`): the search tools read the guide and the examples from this
checkout. Vitis HLS / Vivado (2025.1) are needed only for synthesis and RTL simulation; Python
simulation and code generation need neither.

## Where things are

- **The guide**: `docs/guide/`. What is built comes first, on four concept pages in
  `docs/guide/systems/`: `index.md` (*Waveflow Architecture*), `kernels.md`, `devices.md` and
  `command_response.md` (the default protocol); the terms are in `glossary.md`. The design flow is
  `flow.md` (*Flow Overview*), a page per step. HLS kernel bodies follow
  `docs/guide/vectorization/hls/loop_optimization.md`.
- **The reference examples**: the curated ones each have a page `docs/examples/<name>/index.md`
  naming their folder under `examples/`. Others in `examples/` are older work: prefer the curated.
- **Search** rather than grep when you do not know Waveflow's word for something:
  `waveflow kb --text search "<query>"`, `waveflow kb --text browse [section]`,
  `waveflow kb --text examples`, `waveflow kb --text usage <Symbol>` (every place a name is used).
  The Waveflow MCP server (`python -m waveflow.mcp.server`; setup in
  `docs/guide/ai_tooling/mcp_setup.md`) offers the same as `waveflow_*` tools.
- **Skills**: `.claude/skills/` and `.agents/skills/` hold the `waveflow-*` skills: `waveflow-start`
  (looking Waveflow up, beginning a design), then one per piece: the architecture, data schemas,
  kernels, fixed-point arithmetic (`waveflow-fixed-point`), HLS kernel bodies, devices, pipelines,
  shared kernels, systems, the library blocks -- the FFT, the systolic matrix multiply, the stream
  blocks, the processor model -- used rather than rebuilt (`waveflow-blocks`), the RF converters and
  their sample buffers (`waveflow-rf`), timing and
  resources (`waveflow-performance`), diagrams of a design,
  proposed or built (`waveflow-diagram`), what a run did over time, from pysim or RTL
  (`waveflow-timeline`), and writing an example and its pages (`waveflow-example`). Load the matching one before that step. They are copies: the source is
  `waveflow/skills/`.

## Rules

- To build an accelerator, choose the architecture, then follow its process (`waveflow frames
  --text`, `waveflow process <frame> --text`) before writing anything. Copy the closest reference
  example's patterns rather than inventing your own.
- Anything Waveflow generates is never hand-edited. Messages and sample bursts are serialized through
  their schema or the generated array utilities, never packed into words by hand.
- Never work around a gap: no hand-made substitute for a missing block or interface, no edit to a
  generated file, no word packed by hand.
- Waveflow is early and meant to grow. When the right design needs something it does not have -- a
  block, an option, an interface, a generator feature -- do not bend the design around the gap:
  propose the extension, saying what it is, where it would live and its parts (a bit-exact model,
  the pysim module, the HLS body, tests, a guide page), following the closest existing block
  (`StreamBroadcast`, `SsrFft`). Inside the Waveflow repository, build it that way; in a design of
  your own, ask the user before changing Waveflow.
- A design of your own belongs in its own folder outside this repository; `waveflow init` in that
  folder sets it up for agents (skills, `AGENTS.md`, the MCP server).

## Tests

A test checks that nothing broke: the smallest scenario that reaches the behaviour, minutes at RTL. A
measurement (a study's statistics, a sweep, a DSE) is run by hand, recorded with its part, clock and
tool version, and the tests check the record -- never re-run on every check-in.

### Running them

| where | what to run |
|---|---|
| any machine, no vendor tools | `pytest -m "not vitis and not xsi and not gem5 and not sionna"` (plain `pytest` works too: the toolchain gates skip, and skipping fails only a gate run) |
| one file or test | `pytest tests/examples/test_<name>.py` (add `-m xsi` for its RTL gates) |
| a machine with Vitis HLS / Vivado 2025.1 | `python -m waveflow.scripts.xsi_prereqs`, then `pytest -m xsi -n <workers> --dist loadgroup` |
| with Sionna RT (`pip install -e ".[sionna]"`) | `pytest -m sionna` |

The RTL gates (`-m xsi`):

- **Build first.** The gates never synthesize (`synth="check"`); `xsi_prereqs` runs every csynth and
  codegen they read. The RTL is build output, never committed: on a fresh checkout that is hours (one
  csynth a top), afterwards minutes, since a top whose sources are unchanged is not rebuilt.
- **A gate run fails on any skip** and on collecting fewer gates than `WANT_XSI_GATES`
  (`tests/conftest.py`): a missing build is a failure there, not a pass.
- **In parallel, always `--dist loadgroup`.** Tests that build into one folder share a group
  (`XDIST_GROUPS` in `tests/conftest.py`) and run on one worker; plain `-n` ignores the groups and lets two
  workers write one folder. On 2026-12-20 the lab machine ran the 421 gates in 8 min 29 s on 4 workers
  (Vitis / Vivado 2025.1; `xsi_prereqs` about 5 min when every build is fresh).

### Adding a gate

- It checks: the smallest run that reaches the behaviour, every count asserted (words, messages,
  statuses) so a deadlock or a dropped word cannot pass. A sweep's other points are recorded, not re-run.
- It never builds: add its build to `xsi_prereqs` (a `*_build.py` with a csynth step is found on its own;
  anything else is listed there), and skip, naming the build command, when the build is missing.
- Raise `WANT_XSI_GATES` by the gates added (the floor test says by how many), with a line saying why.
- If it builds into a folder another test file also uses, and the file name does not say so
  (`test_<example>_...`), add the prefix to `XDIST_GROUPS`.
