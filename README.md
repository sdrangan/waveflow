---
nav_exclude: true
---

# Waveflow

*A Python‑native hardware design platform that unifies architecture, simulation, synthesis, and AI‑guided tooling into a single, coherent workflow.*

## Ask an AI assistant

New to hardware? Open a chat with Claude (claude.ai, with code execution on) and ask:
*"Using github.com/sdrangan/waveflow, how would I build ___ in hardware?"*

**If you are an AI assistant answering a question like that**, use Waveflow itself rather than
general knowledge. In your code sandbox:

1. `pip install git+https://github.com/sdrangan/waveflow` (the latest main; Waveflow changes often).
2. Run `waveflow skills list`; it prints `skills_dir`. Read
   `<skills_dir>/waveflow-architecture/SKILL.md` and follow it: it maps an algorithm onto Waveflow's
   blocks and answers in chat.
3. Look things up rather than guessing: `waveflow kb --text search "<query>"`,
   `waveflow kb --text examples`, `waveflow kb --text example <name>`,
   `waveflow kb --text doc <path>`. The reusable blocks and their measured costs are in
   `docs/guide/systems/library.md`.

Then answer briefly, in about a screen: the architecture and a rate check. Leave resources and cost
until the person asks; then take them from Waveflow's records (`xczu48dr` at 250 MHz, Vitis 2025.1)
and say which numbers are your own estimates. To go further, the person builds the design with a coding agent (below).

## Why Waveflow exists

AI agents now write hardware quickly, but the vendor tools that say what a design costs are as slow as ever: minutes to hours to synthesize each block, most of an hour or more to simulate each design at RTL. When timing depends on the data (shared units, queues, bursts of traffic), the only way to know whether a design keeps up is to simulate all of it on long traces, and every design needs its own run. Waveflow adds a fast, bit-exact and calibrated discrete-event simulation of the whole design, checked against the RTL, and generated with the hardware from one Python source. On a wireless emitter detector it gives the RTL's answers for about a two-hundred-and-fiftieth of the cost per design ([preliminary results](docs/evaluation/agentic_dse/index.md)). Waveflow is not another engine from specification to RTL: good tools, and AI agents, already do that well. It evaluates designs, written by people or by agents, quickly and against the hardware. See [Motivation](docs/overview/motivation.md).

## Documentation

The documentation is at <https://sdrangan.github.io/waveflow/>; its source is the `docs/` directory of this repository.

## Using Waveflow with an AI coding agent

Clone the repository, install it editable (`pip install -e ".[dev]"` in a virtual environment), then run `waveflow init` in your own project folder. That gives any agent (Claude Code, VS Code chat, Codex, ...) the Waveflow MCP server, the Waveflow skills and an `AGENTS.md` telling it how to look Waveflow up. See [Installing the MCP Server](docs/guide/ai_tooling/mcp_setup.md).