# Copilot instructions: the Waveflow repository

The instructions for this repository are shared by every coding agent and live in two files. Read
both in full before your first change, in every chat:

1. **`AGENTS.md`**: what Waveflow is, setup, where things are, the rules, how to search the guide.
2. **`CLAUDE.md`**: the developer notes: commands, the pytest markers (`vitis`, `xsi`, `gem5`,
   `sionna`) and what a skip means, the architecture map, retired modules never to use, and the
   toolchain version every measured number belongs to. The file is named for Claude Code but applies
   to any agent; ignore its first line (`@AGENTS.md`, an import directive) and read `AGENTS.md`
   directly.

If a `CLAUDE.local.md` exists at the repository root, read it too: it holds this machine's setup
(the virtual environment, the Vitis / Vivado install). It is per-machine and gitignored.

## Working rules

- Waveflow is recent and specialised: you do not know its API. Look every name up before using it
  (`waveflow kb --text search "<query>"`, `waveflow kb --text usage <Symbol>`, or the `waveflow_*`
  MCP tools when configured) and copy the closest reference example rather than writing from memory.
- Before each design step, load the matching skill in `.claude/skills/` (the same copies are in
  `.agents/skills/`): `waveflow-start` first, then the schema, kernel, kernel-HLS, device, pipeline,
  shared-kernel or system skill for the step at hand. Before writing an HLS kernel body, read
  `docs/guide/vectorization/hls/loop_optimization.md`.
- When a task follows a plan in `plans/`, read the plan first and keep to it; record progress where
  the plan says to.
- Run the tests that need no vendor tools before you say a change is done:
  `pytest -m "not vitis and not xsi and not gem5 and not sionna"`. Report failures with their output;
  never skip or weaken a test to make it pass.
- Work on a branch, never on `main`. Do not push, merge or open a pull request unless asked.
