---
title: Build System
parent: Reference
nav_order: 9
has_children: true
summary: "The path from a Python design to its Vitis outputs, modelled as a DAG of typed steps. Each step declares the named artifacts it consumes and produces — files on disk or in-memory Python objects — and the DAG wires the dependencies, runs them in topological order, propagates failures, and skips whatever is already fresh. One flow and one fidelity ladder (schema/codegen, pysim golden, csim, csynth) with a fork only at the RTL rung: a control-driven top goes through Vitis cosim, a free-running composite through XSI and a BFM. Also covers sweeping a parameter grid through the same DAG."
---

# Build System

Waveflow's build system models the full path from a Python design to its Vitis HLS outputs as a directed acyclic graph of typed steps. Each step declares the named artifacts it **consumes** and **produces** — files on disk *or* in-memory Python objects — and the DAG wires dependencies automatically, runs steps in topological order, propagates failures, and skips steps whose outputs are already fresh. The result is a single Python pipeline that can carry a design from schema declaration through code generation, Python simulation, Vitis C-sim, C-synth, and report inspection, with incremental rebuilds and one source of truth for what gets built and why.

## One flow, with a fork at the RTL rung

There is one build flow and one fidelity ladder. The front half is shared:

`schema/codegen -> pysim golden -> csim -> csynth`

The flow forks only at the final RTL-exercising rung, based on top execution model:

| top kind | RTL rung |
|---|---|
| single-kernel top (`ap_ctrl_hs`, register-map launched) | [Vitis cosim](./vitis.md) |
| composite free-running task-network top (`ap_ctrl_none`) | [XSI + BFM](./xsi.md) |
| a memory-mapped system: kernels, adaptors, crossbar, host | [XSI system simulation](./xsi_system.md) |

That fork is two realizations of one flow, not two separate flows. A system then goes toward a
board as IP, one per device, wired in a block design ([IP packaging](./ipi.md)): a realization,
not a verification rung.

## Why it's useful

- **One DAG, one command.** `dag.run(config)` executes every step in the right order. No shell scripts, no make.
- **Mixed file / in-memory artifacts.** A `PySimStep` can produce a Python object; a downstream `ExtractPyTimingStep` consumes it directly without serialising to disk.
- **Auto-wired dependencies.** Steps declare `consumes = [...]` and `produces = {...}`; the DAG figures out who depends on whom. No manual `dep_step.add_dependent(self)` calls.
- **Incremental rebuilds.** File freshness is checked by mtime; only stale steps re-run. `force=True` or `force=["step_name"]` overrides when needed.
- **Subgraph execution.** `dag.run(config, through="csim")` runs everything required by `csim` and stops.
- **Introspectable.** `dag.info()` / `dag.describe()` / `dag.results_status()` give machine- and human-readable views of the graph and freshness state.
- **Progress callbacks.** `on_step_begin` / `on_step_end` hooks let CLIs print status without each step having to know about logging.

## Topics

- [Core Components](./corecomp.md) — `BuildConfig`, `BuildArtifact`, `BuildStep`, `SourceStep`, `Buildable`, `BuildDag`, plus the incremental-rebuild model.
- [Code Generation Steps](./codegen.md) — built-in steps that ship with Waveflow for generating C++ headers from Python schemas.
- [Python Simulation Pattern](./python.md) — recipe for writing a step that runs a SimPy simulation and produces in-memory or file artifacts.
- [Vitis Pattern](./vitis.md) — recipe for invoking Vitis HLS C-sim / C-synth and parsing the resulting reports.
- [Authoring `run.tcl`](./tcl.md) — the Vitis script shared by both single-kernel and composite flows.
- [XSI Build Rung](./xsi.md) — what XSI/`xvlog`/`xelab`/BFM mean and how the composite RTL rung runs end-to-end;
  also `SvSimStep`, for a hand-written SystemVerilog testbench with no HLS in it.
- [XSI System Simulation](./xsi_system.md) — a whole memory-mapped system at RTL, from the pysim
  system object: the generated top, the host as a hooked module, and the trace conformance gate.
- [IP Packaging and Block Design](./ipi.md) — a system packaged as Vivado IP, one per device,
  then wired in a validated block design from the same spec as the XSI system top: the two steps,
  the interfaces each IP declares, the address map, and the gates.
- [Software Threads](./sw_threads.md) — the host as threads, with one API in Python (SimPy) and C++
  (fibers): the primitives side by side, writing a host's C++ twin, and the gate that checks they agree.
- [BFM Testbenches](./bfm.md) — the framework's AXI-MM / AXI-Stream models and their five-phase
  lifecycle, assembled from the testbench graph or by hand.
- [Sweeping a design](./sweep.md) — running the DAG at every point of a parameter grid to build a
  calibration corpus: `ParamGrid`, `Stage`, `SweepRunner` and `sweep_cli`.
- [Timing Events](./timing_events.md) — where a build's wall clock goes: every step, nested step,
  toolchain run, XSI phase and MCP call as a timing span; `--timing`, `analyze_events`, and what
  each fidelity costs.

Steps documented outside this section:

- [System resources](../resource/systems.md) — the steps `add_system_steps` adds after the RTL:
  `kernel_resources`, `system_synth` (`SystemSynthStep`, one Vivado synthesis of the system top),
  `leaf_resources` (`LeafResourcesStep`) and `resource_report` (`ResourceReportStep`).
- [A module realized as Verilog](../comp_codegen/rtl_module.md#the-two-build-steps) — `GenRtlStep`
  and `GenWrapperStep`, for a kernel beside hand-written RTL.
- [Code Generation Steps](./codegen.md#framework-task-body-headers) — the steps that copy the
  framework's hand-written task bodies (`MemStreamStep`, the RF buffer steps, `MemLockStep`).

## Quick example

A complete poly accelerator build, from schema to synthesis report, declared as one DAG:

```python
from waveflow.build.build import BuildConfig, BuildDag, SourceStep

dag = BuildDag()
dag.add(SourceStep(artifact="poly_source", path="poly.py"))
dag.add(SourceStep(artifact="scenarios_source", path="scenarios.py"))

dag.add(ScenariosStep(name="scenarios"))                         # data/w<W>/<scenario>/{in,expected}
dag.add(ModelStep(name="py_model"))                              # the pure model, every scenario
dag.add(CheckStep(name="check_model", stage="model", ...))       # vs the expected responses
dag.add(PySimStep(name="py_sim"))                                # pysim: the timing model
dag.add(CheckStep(name="check_pysim", stage="pysim", ...))
dag.add(ExtractPyTimingStep(name="extract_py_timing_w32", word_bw=32))   # results/py_timing_w32.json
dag.add(HlsGenIncludeStep(name="gen_include"))                   # include/*.h
dag.add(SourcesStep(name="sources"))                             # hand-written C++ in place
dag.add(HlsCodegenStep(name="gen_kernel", comp_class=PolyAccel, ...))  # the kernel boundary
dag.add(CSimStep(name="csim"))                                   # Vitis C-sim, hand-written TB
dag.add(CheckStep(name="check_csim", stage="csim", ...))
dag.add(CSynthStep(name="csynth_w32", word_bw=32))               # Vitis C-synth + cosim
dag.add(InspectSynthStep(name="inspect_synth_w32", word_bw=32))  # parses csynth.xml
dag.add(CheckStep(name="check_cosim", stage="cosim", ...))
dag.add(ExtractCosimTimingStep(name="extract_cosim_timing_w32", top="poly", ...))
dag.add(ValidateTimingStep(name="validate_timing_w32", tolerance_cycles=20, ...))
# ... and the same five steps again for the 64-bit top, poly_bw64
dag.add(SummaryStep(name="summary"))                             # every check, one file

config = BuildConfig(root_dir=".", params={"clk_freq": 100e6})
dag.run(config, through="check_pysim")               # stop before Vitis
# or:
dag.run(config, through="summary")                    # the full build, every check
```

See [examples/stream_inband/poly_build.py](https://github.com/sdrangan/waveflow/tree/main/examples/stream_inband/poly_build.py) for the full working pipeline this snippet is drawn from.
