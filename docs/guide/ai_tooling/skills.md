---
title: Agent Skills
parent: AI Tooling
nav_order: 2.7
has_children: false
summary: "Short SKILL.md instruction folders an AI coding agent loads when a task matches: the rules Waveflow's patterns depend on, and which guide page to read before which step. Shipped with Waveflow and installed into a project with `waveflow skills install`, for Claude Code and for agents that read .agents/skills. A skill per step of the design flow (start, schemas, kernels, kernel HLS bodies, devices, pipelines, shared kernels, systems); experimental, and being evaluated."
---

# Agent Skills

> **Experimental.** There are several skills so far, and whether they help is still being measured: see
> [Evaluation: Agent skills](../../evaluation/agent_skills/index.md).

The [MCP server](./index.md) lets an assistant *search* the guide, but it only finds a pattern if it
thinks to look for it at the right moment. An assistant new to Waveflow often doesn't: it declares a
`DataList` and then unpacks the words by hand anyway. A **skill** fills that gap. It is a folder with
a `SKILL.md` file, holding a name, a one-line description and short instructions:

- The assistant sees only the **description** of each installed skill, about one line each.
- When a task matches a description, it loads that skill's **instructions**: the rules that always
  apply, and which guide page to read before which step.
- It reads the skill's other files, if any, only when the instructions point to them.

The format is an open standard (Agent Skills). Claude Code, Codex, Gemini CLI, GitHub Copilot and
other agents read it, each from its own folder.

## The skills

| skill | use it for |
|---|---|
| `waveflow-start` | any task that uses Waveflow: how to look up its API and guide (the MCP tools, or the same commands in a shell), installing Waveflow when a session does not have it, and how to begin a design |
| `waveflow-architecture` | the big picture of a Waveflow design -- a system around a DUT of devices, memories and the interconnect; a device as kernels plus adaptors; kernels on streams only, leaf or composite -- and how to map an algorithm onto it in a short chat answer: the stages and a rate check, the kernels, what each talks to, the devices, the system, the build order and the skill for each piece |
| `waveflow-schema` | defining a message as a `DataSchema` (`DataList`, `EnumField`, `FixedField`, arrays) and moving it in Python and in Vitis HLS: serializing it, reading and writing it on a stream or memory, and generating its C++ header |
| `waveflow-fixed-point` | fixed-point and complex arithmetic: a kernel's bit-exact Python golden with the toolkit (`fixputils`, `complexutils`, the `DataArray` operators, `quantize` / `cquantize`, `shift` / `cshift`), its formats chosen before it is written (growth, a scale by a power of two as a move of the binary point, one quantization, saturation) and checked against floating point, and the HLS twin of each call (`complex_utils.hpp`) |
| `waveflow-kernel-hls` | writing a Vitis HLS kernel body: one firing per message, the lane loop over packed samples with the generated array utils, `PIPELINE II=1`, state kept across commands, fixed-point datapaths, and the deadlocks and reset traps C simulation does not show |
| `waveflow-kernel` | writing a kernel from the interfaces its user describes: each one mapped to a stream port and the adaptor it needs (a queue, a register bank, an interrupt, a memory reader or writer), how commands and data travel when the user does not say, the pysim behaviour (`run_iter`), and a harness test that asserts counts |
| `waveflow-device` | building a device: a kernel's memory readers and writers (`MemRStream` / `MemWStream`, the writer's echo as "done"), the views a host reaches it through (queues, register bank, interrupts; `build_mm_device`), credit across a bus, BRAM, and what becomes the HLS top and sub-top |
| `waveflow-pipeline` | building a composite kernel: when to split into stages, the children and links (`add_comp`, `add_if`), each link's depth, `StreamBroadcast` (drain your own copy before waiting on a sibling), a token per job, the last stage answering, and testing each stage then the whole |
| `waveflow-shared-kernel` | sharing one expensive kernel among several clients, or feeding a kernel's output back to its own input: what to read before each step (the *Sharing a kernel* page, the arbiter, the demux, the FFT's per-frame direction), the reference design `os_filterbank`, and a checklist -- whole frames, a credit that bounds the loop, each client's outputs on their own ports, counts asserted |
| `waveflow-performance` | how fast a design runs and how much of a part it takes: a first budget from the platform's records before any code, what may be extrapolated from them and what must be measured, a timing model for a module of your own (timed phases, a harness, a calibration workload, a record per module), a parent composed from its children's records with its RTL as the check -- never a constant read off the parent -- and resources |
| `waveflow-system` | putting a design together and verifying it: `HwSystem(sim, dut)` and its derived testbench, each module alone in its harness, the build DAG (`add_system_steps` with a prefix per system, `run_dag_cli`, `--through`), the steps that need no toolchain and those that need Vitis / Vivado, a golden per module, error scenarios, and tests that count so a deadlock or a dropped word cannot pass |
| `waveflow-blocks` | using the library blocks rather than rebuilding them: finding one in the catalog (and what no block covers), choosing between a library block, a kernel of your own and software on the processor, then configuring, wiring, testing and pricing it -- `SsrFft`, `SystolicEngine` / `SystolicEngineMem`, the stream blocks, the processor model (`Processor`, `SwFunction`, `CpuPlatform`) -- with where `VecUnit` fits and the retired blocks never to use |
| `waveflow-rf` | a design beside the RF converters: the converter model (`Rfdc`) and its two sides, the sample word and I/Q, channels, rates and epochs; how the logic reaches a converter (a shot buffer `RfShotTx` / `RfShotRx`, a streaming buffer, or a never-stall ingress) and the dropped words otherwise; the RF environment (`RtChannel`, `RtSignalSource`, a committed channel file); and tests that count every loss, in pysim and at RTL |
| `waveflow-diagram` | drawing a design as an interactive HTML block diagram: a proposed architecture written as a YAML sketch before any code, a built module or system, or the build against the sketch; the loop (errors fixed, warnings read as design feedback, such as a missing adaptor), and reading the resources in the hover cards by their confidence |
| `waveflow-timeline` | what a run did over time: recording a pysim run's activity with one call and no annotation of the model, capturing and reading an RTL waveform, the same lanes (transfers, firings, timed phases) from both lined up by instance path, and drawing them as activity diagrams, waveforms or an interactive HTML timeline; a gap between pysim and RTL read as a finding, not tuned away |
| `waveflow-example` | writing an example and its pages: what kind it is (a showcase design, a pattern an agent copies, or a block in a harness -- a library block, or a template to copy and change, with its measured points), the folder, the steps and the skill for each, the pages in a fixed shape for the kind (theory, workload, golden, architecture with its diagram, interfaces, pysim with a timeline, RTL, calibration, results), registering it and checking it; also for writing up a design of your own the same way |

`waveflow skills list` prints each skill's description, which is what decides when an assistant loads
it.

## Installing them into a project

The skills ship with the Waveflow package, so a project gets the skills that match its version of
Waveflow. [`waveflow init`](./mcp_setup.md#set-up-your-project-waveflow-init) installs them, along
with the MCP server config and an `AGENTS.md`; that is the usual way. To install only the skills,
from the project folder, with the virtual environment active:

```bash
waveflow skills install
```

This copies every skill into two folders:

| folder | read by |
|---|---|
| `.claude/skills/` | Claude Code |
| `.agents/skills/` | the cross-agent location, read by Codex and others |

`--for claude` (or `--for agents`) installs into one folder only, and `--dir <path>` installs into
another project. A skill already installed is left alone, so your edits to it are never overwritten.
`--force` replaces it, for example after upgrading Waveflow. Commit the folders with the project, so
everyone working on it, and every assistant, gets the same skills.

Each agent also needs the [MCP server](./mcp_setup.md): a skill tells the assistant which page to read,
and the server is how it reads the page.

**On claude.ai/code**, a session works from a clone of your repository, so it is offered exactly the
skills committed there: run `waveflow init` (or `waveflow skills install`) once on your machine and
commit both folders.

## In the Waveflow repository itself

The Waveflow repository commits the same copies (`.claude/skills/`, `.agents/skills/`) and its own
`AGENTS.md`, so an assistant opened on the repository -- locally, or in a claude.ai/code chat -- is offered the skills
too. `waveflow/skills/` is the source: after editing a skill there, refresh the copies with
`waveflow skills install --dir . --force` and commit them. A test
(`tests/mcp/test_skills.py`) fails when a copy differs from its source.

## Testing a skill

A skill is tested the way the MCP server is: with a [blind test](./blind.md). Two runs on the same
spec differ only in `--skills <folder>`, which installs the skill into the trial folder. The report
says whether the agent loaded the skill, and whether that was before or after it wrote its first file.
The specs and the review sheets are in `evaluation/skill_tests/`.
