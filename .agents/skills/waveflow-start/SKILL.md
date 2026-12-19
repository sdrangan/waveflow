---
name: waveflow-start
description: Start any task that uses Waveflow, the Python-native hardware design platform (HwModule, DataSchema, pysim, Vitis HLS kernels, accelerators, the `waveflow` command) -- how to look up its API and guide (MCP tools or the same in a shell), what to do when Waveflow is not installed or the guide is not found (clone and install it), and how to begin a design. Use first whenever the user mentions Waveflow, asks to build or simulate hardware with it, or a project's AGENTS.md says it uses Waveflow.
---

# Starting with Waveflow

Waveflow is a Python-native hardware design platform: one Python source is the single source of truth
for the simulation, the Vitis HLS kernel, its testbench, the firmware and the docs. It is recent and
specialised, so **assume you do not know its API**: look every name up before using it, and read the
page before the step.

## 1. Make sure you can look things up

The Waveflow MCP server (`waveflow_*` tools) searches and reads the Waveflow guide and its reference
examples. Without the server, the same lookups run in a shell and return the same content:

| MCP tool | shell |
|---|---|
| `waveflow_search` | `waveflow kb --text search "<query>"` |
| `waveflow_browse` | `waveflow kb --text browse [section]` |
| `waveflow_get_doc` | `waveflow kb --text doc <path>` (e.g. `systems/index.md`) |
| `waveflow_list_examples`, `waveflow_get_example` | `waveflow kb --text examples`, `waveflow kb --text example <name> [--file <f>]` |
| `waveflow_find_usage` | `waveflow kb --text usage <Symbol>` |
| `waveflow_list_frames`, `waveflow_get_process` | `waveflow frames --text`, `waveflow process [frame] --text` |

**If neither works** -- `waveflow` is not installed, or it says no Waveflow checkout was found (common
in a cloud session) -- clone Waveflow beside the project and install it editable (Python 3.10+):

```bash
git clone https://github.com/sdrangan/waveflow.git ../waveflow
pip install -e ../waveflow
waveflow kb --text browse        # lists the guide and the examples: the lookups work now
```

The guide is then also plain files in `../waveflow/docs/guide/`. Do not write Waveflow code from
memory while the lookups are broken: fix them first. Setup details: `ai_tooling/mcp_setup.md`.

## 2. Begin a design

- **The big picture first**: the `waveflow-architecture` skill -- systems, devices, kernels, adaptors,
  streams -- and how to map an algorithm onto them. Asked "how would I build X", give that map in chat
  and stop; build (the steps below) only when the person asks.
- To build an accelerator, **choose the architecture, then follow its process** before writing
  anything: `waveflow_list_frames` (the menu), then `waveflow_get_process(frame)`. If no frame fits,
  pick the closest reference example and follow the generic process (`waveflow_get_process()`).
- Read what is being built before how: the guide's four concept pages, in order --
  `systems/index.md` (*Waveflow Architecture*: the three levels of simulation, the layer around the
  DUT), `systems/kernels.md` (*Kernels*: a `FreeRunMod` on streams only, leaf or composite),
  `systems/devices.md` (*Devices and the DUT*: adaptors, devices, the HLS top and sub-top) and
  `systems/command_response.md` (the default protocol). Then the steps: `systems/flow.md` (*Flow
  Overview*). Every term is in `systems/glossary.md`.
- Copy the patterns of the closest reference example rather than inventing your own;
  `waveflow_find_usage` shows a name used in real code.

## 3. Which skill covers which piece

The other `waveflow-*` skills hold the rules for one piece each: load the matching one before that
step. If a skill is not installed, read its page instead.

| the piece | skill | or read |
|---|---|---|
| the big picture: system, DUT, devices, adaptors, kernels; an algorithm mapped onto them | `waveflow-architecture` | `systems/index.md` |
| a message: a `DataSchema`, fixed point, serializing it in Python and HLS | `waveflow-schema` | `schema/index.md` |
| a kernel in Python: its streams, the protocol, `run_iter`, its harness test | `waveflow-kernel` | `systems/kernels.md`, `systems/hwmodule.md` |
| fixed-point or complex arithmetic: the bit-exact golden, its formats and scale, the HLS twin of each call | `waveflow-fixed-point` | `vectorization/python/fixed.md`, `vectorization/python/complex.md` |
| a leaf kernel's HLS body: loops, the lane loop, pragmas, state and reset | `waveflow-kernel-hls` | `vectorization/hls/loop_optimization.md` |
| a device: memory readers and writers, a host's queues and registers, credit, BRAM, the HLS top | `waveflow-device` | `systems/devices.md` |
| a composite kernel: stages, internal streams, broadcast, a token per job | `waveflow-pipeline` | `systems/streams.md` |
| the system: `HwSystem`, the build DAG, RTL simulation, tests that count | `waveflow-system` | `systems/rtl.md`, `systems/verification.md` |
| a library block used, not rebuilt: which one (or a kernel, or software), `SsrFft`, the systolic engine, the stream blocks, the processor model; driving, testing and pricing it | `waveflow-blocks` | `systems/library.md` |
| beside the RF converters: `Rfdc`, the sample word, a sample buffer (shot or streaming), the RF environment, loss counters | `waveflow-rf` | `rf/index.md`, `rf/choosing.md` |
| how fast and how big: a budget from records, extrapolation, a module's timed phases and calibration, composing | `waveflow-performance` | `systems/calibration.md`, `calib/index.md` |
| a picture of a design: a sketch of a proposed architecture, a built design, or the two compared | `waveflow-diagram` | `ai_tooling/diagrams.md` |

## 4. Rules that hold everywhere

- Anything Waveflow generates is never hand-edited: change the Python source and regenerate.
- Messages and sample bursts are serialized through their schema or the generated array utilities,
  never packed into words by hand.
- Never work around a gap: no hand-made substitute for a missing block or interface, no edit to a
  generated file, no word packed by hand.
- Waveflow is early and meant to grow. When the right design needs something it does not have -- a
  block, an option, an interface, a generator feature -- do not bend the design around the gap:
  propose the extension, saying what it is, where it would live and its parts (a bit-exact model,
  the pysim module, the HLS body, tests, a guide page), following the closest existing block
  (`StreamBroadcast`, `SsrFft`). Inside the Waveflow repository, build it that way; in a design of
  your own, ask the user before changing Waveflow.
- Python simulation needs only Python. Vitis HLS / Vivado (2025.1) are needed only for synthesis and
  RTL simulation; say so rather than skipping a step silently when they are missing.
