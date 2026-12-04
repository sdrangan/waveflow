---
nav_exclude: true
---

# Waveflow

*A Python‑native hardware design platform that unifies architecture, simulation, synthesis, and AI‑guided tooling into a single, coherent workflow.*

## Why Waveflow exists

AI agents now write hardware quickly, but the vendor tools that say what a design costs are as slow as ever: minutes to hours to synthesize each block, most of an hour or more to simulate each design at RTL. When timing depends on the data (shared units, queues, bursts of traffic), the only way to know whether a design keeps up is to simulate all of it on long traces, and every design needs its own run. Waveflow adds a fast, bit-exact and calibrated discrete-event simulation of the whole design, checked against the RTL, and generated with the hardware from one Python source. On a wireless emitter detector it gives the RTL's answers for about a two-hundred-and-fiftieth of the cost per design ([preliminary results](docs/evaluation/agentic_dse/index.md)). Waveflow is not another engine from specification to RTL: good tools, and AI agents, already do that well. It evaluates designs, written by people or by agents, quickly and against the hardware. See [Motivation](docs/overview/motivation.md).

## Documentation

The documentation is at <https://sdrangan.github.io/waveflow/>; its source is the `docs/` directory of this repository.

## Using Waveflow with an AI coding agent

Clone the repository, install it editable (`pip install -e ".[dev]"` in a virtual environment), then run `waveflow init` in your own project folder. That gives any agent (Claude Code, VS Code chat, Codex, ...) the Waveflow MCP server, the Waveflow skills and an `AGENTS.md` telling it how to look Waveflow up. See [Installing the MCP Server](docs/guide/ai_tooling/mcp_setup.md).