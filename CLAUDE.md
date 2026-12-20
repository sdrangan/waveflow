# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

The rest of this file is the developer notes: commands, architecture, toolchain.

## Commands

```bash
# Install in development mode
pip install -e ".[dev]"

# Run all tests
pytest

# Run a specific test directory
pytest tests/hw/
pytest tests/simulation/
pytest tests/examples/

# Run a single test file
pytest tests/hw/test_dataschema.py

# Skip the slow toolchain tests (the usual dev loop — they need Vitis / Vivado installed)
pytest -m "not vitis and not xsi"

# Run only Vitis HLS integration tests (csynth / csim / cosim)
pytest -m vitis

# Run only the XSI RTL gates: the free-running kernels driven through real RTL by the BFM
# library, asserting exact cycle counts (mem_r_stream 151 / mem_w_stream 169 / mem_copy 3000; the
# interleaver_canon gate was retired in 2026-07).  Needs Vivado xsim + a C++
# compiler (the mingw g++ bundled with Vivado on Windows, the system g++ on Linux) AND a prior
# csynth of each top (they skip loudly if the RTL is absent).  The flow is driven by run.bat on
# Windows and run.sh on Linux -- see waveflow.build.trace_steps.xsi_runner_cmd and
# the xsi_tb_codegen plan (commit 3052952).
python -m waveflow.scripts.xsi_prereqs    # first: every build the gates read -- csynth, codegen, pysim results (hours; --dry-run lists)
pytest -m xsi
# In parallel (pytest-xdist, in the dev extra): tests sharing a build folder stay on one worker
# (tests/conftest.py::XDIST_GROUPS), and the main process still fails a run that skipped or missed a gate.
pytest -m xsi -n 8 --dist loadgroup
# A study's own RTL runs (ltbf_cg_mem_dse, dse_cg live: hours, and they need pip install -e ".[sionna]") are
# measurements, not checks: opt-in with -m study, never part of -m xsi.
pytest -m study

# Run only the processor-model ground-truth gates (plans/cpu_model.md): gem5 v25.1 HPI in Docker
# (ghcr.io/gem5/ubuntu-24.04_all-dependencies:v25-1), McPAT, the Vitis 2025.1 aarch64 gcc; the tools at
# their pinned versions come from `waveflow tools install gem5 mcpat` (`waveflow tools status` says where
# they are looked for; WAVEFLOW_GEM5_ROOT / WAVEFLOW_MCPAT_ROOT override).  Like -m xsi, a skip fails the session.
# The usual dev loop excludes them too: pytest -m "not vitis and not xsi and not gem5 and not sionna"
pytest -m gem5

# Run only the ray-traced RF environment's Sionna gates (plans/sionna_rt/sionna_rt.md): the tests that
# trace a scene with Sionna RT, which needs pip install -e ".[sionna]" (CPU is fine).  Like -m xsi, a
# skip fails the session, and a full run must collect WANT_SIONNA_GATES.
pytest -m sionna

# Lint / format
ruff check waveflow/
black waveflow/
mypy waveflow/
```

## Architecture

Waveflow is a Python-native hardware design platform. The philosophy is that Python is the **single source of truth** for hardware: simulation, synthesis, firmware, documentation, and AI tooling all derive from one Python specification.

### Core abstractions

**`DataSchema`** (`waveflow/hw/dataschema.py`) — The type system. A class-based schema where structure lives on the class and runtime values on the instance. Field subclasses: `IntField`, `FloatField`, `EnumField`, `DataList`, `DataArray`, `MemAddr`. This is the largest module (~3900 lines) and the foundation for code generation, firmware, and documentation.

**`HwModule`** (`waveflow/hw/hw_module.py`) — Base class for hardware objects (a `SimObj` with structure). Declares typed ports with direction (master/slave) using protocol types: FIFO, AXI-Stream, AXI-Lite, AXI-MM, and can contain sub-modules wired by internal interfaces. Following SystemC, one `HwModule` serves as either a leaf or a hierarchical top. Functional behavior is implemented as Python methods on slave ports or as a PyTorch `forward()` method. Subclasses `HostActivated` (host-launched) and `FreeRunMod` (free-running) map to the two realization flows.

**`Interface`** (`waveflow/hw/interface.py`) — Transactional connection between two hardware objects. Explicitly connects a master port on one `HwModule` to a slave port on another. Manages transactional semantics during simulation.

**`SimObj`** (`waveflow/simulation/simobj.py`) — Base class for anything participating in a simulation: hardware components, software processes, sensors, channels. Implements a three-phase lifecycle: `pre_sim()` → `run_proc()` → `post_sim()`.

**`Simulation`** (`waveflow/simulation/simulation.py`) — Runtime coordinator. Owns the SimPy discrete-event environment, drives the SimObj lifecycle, and connects interfaces between SimObjs.

### Subsystems

- **`waveflow/build/`** — Code generation for Vitis HLS (C++ API, stream utilities, TCL scripts).
- **`waveflow/linalg/`** — Reusable complex fixed-point linear-algebra components:
  the systolic matrix multiply (`SystolicEngine`, and `SystolicEngineMem` behind memory). It is a
  bit-exact Python model (`matmul.py`), a pysim module, Vitis HLS task bodies in `waveflow/build/`
  (`systolic_engine_*_task.h`, `wf_*.h`) and a cost model calibrated on the packaged platform
  `waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/` (Vitis 2025.1; `cost.py`). `cg.py` is the
  CG algorithm's bit-exact model (run as a program on `VecUnit`). Tests in `tests/linalg/`; guide in
  `docs/guide/dsp/` (`linalg_common.md`, `systolic/`).
  **Retired** (`waveflow/linalg/legacy/`, kept only for `studies/mimo_cg`): `SystolicUnit` /
  `SystolicCore` and `CgVectorUnit` / `CgVectorCore`, their bodies in `waveflow/build/legacy/`, tests
  in `tests/linalg/legacy/`, guide page `docs/guide/dsp/legacy/`. Never use them in new work.
- **`waveflow/vecunit/`** — A programmable complex fixed-point vector unit (RVV-style ISA `Xwfvec`,
  one 64-bit word an instruction): a fixed-point format per register, chained passes and fused runs,
  decoupled load / execute / store tasks on queues of blocks. `VecUnitConfig`, the assembler (`asm`),
  the bit-exact interpreter (`model`), the pysim `VecUnit`, the generated HLS (`hls.py` on
  `waveflow/build/vecunit_core.h`), and timing and resource models calibrated on the packaged platform
  `xczu48dr_250mhz_vitis2025_1` (`calib.py`). Application-free: CG and a matched filter are programs in
  `examples/vecunit_cg/` and `examples/vecunit_mf/`, and toy kernels the guide excerpts in
  `examples/vecunit/`. Tests in `tests/vecunit/`; guide `docs/guide/dsp/vecunit/`.
- **`waveflow/cpu/`** — A loosely-timed, calibrated general-purpose processor for software beside
  the hardware: `Processor` (N cores, priority ready queue, context switches, optional preemption),
  `SwFunction` (Python that reports work counters, priced by calibrated cycle / pJ models), `CpuReport`,
  and `CpuPlatform` for the shipped Cortex-A53 platform
  `waveflow/calib/platforms/a53_hpi_1200mhz_gem5v25_1_vitis2025_1/` (gem5 v25.1 HPI + McPAT 22 nm, the
  kernels compiled by Vitis 2025.1's aarch64 gcc 13.3.0). Calibration harness in `waveflow/cpu/calib/`; tests in `tests/cpu/`;
  guide in `docs/guide/cpu/`; example `examples/cpu_sched/`.
- **`waveflow/rfenv/`** — The ray-traced RF environment on `RFSampIF` edges: a scene traced with NVIDIA
  Sionna RT (the optional `.[sionna]` extra; runs on a CPU) into a channel file (`PathSet`: every path's
  amplitude, absolute delay and Doppler, per antenna pair), applied block by block by the pysim nodes
  `RtChannel` (the air between a DAC edge and an ADC edge) and `RtSignalSource` (what a receiver hears;
  its XSI twin is `RfFileSource` replaying `render_bundle()`). Cached (`load_or_trace`,
  `TraceChannelStep`) or live tracing; a committed channel file needs only numpy. Tests in
  `tests/rfenv/` (`-m sionna` for those that trace); guide in `docs/guide/rf/rfenv/`; example
  `examples/rt_sounder/`.
- **`waveflow/toolchain/`** — Vitis HLS / Vivado toolchain detection and integration.
- **`waveflow/scripts/`** — CLI entry points (`sv_sim`, `sv_synth`, `sv_impl`, `waveflow_mcp_server`, etc.).
- **`waveflow/utils/`** — VCD waveform parsing, timing analysis, C-synthesis report parsing, fixed-point utilities.
- **`waveflow/mcp/`** — MCP server exposing hardware design tools to AI assistants (Claude Code, VS Code). Two modes: *workspace* (uses host file tools) and *headless* (self-contained, for CI/API use). `mcp/knowledge/` is local search and read over `docs/guide/` and the reference examples — an in-memory BM25 index built from the checkout at server start, also reachable as `waveflow kb <cmd>`.
- **`examples/`** — Reference designs. The curated set is the thirty-two with a page under `docs/examples/<name>/index.md`, each naming its directory in an `example_dir:` front-matter key; the rest are older work. `waveflow kb examples` lists them.

### Simulation flow

1. Instantiate `Component` subclasses and `Interface` objects wiring their ports.
2. Create a `Simulation`, pass in the components and interfaces.
3. `Simulation.run()` calls `pre_sim()` on all SimObjs, then schedules their `run_proc()` coroutines inside SimPy, then calls `post_sim()` for teardown/analysis.

### Designing an accelerator

Start from the concept pages -- `docs/guide/systems/index.md` (*Waveflow Architecture*), `kernels.md` (a kernel is a
`FreeRunMod` on streams only), `devices.md` (adaptors and devices), terms in `glossary.md` -- then
`docs/guide/systems/flow.md` (*Flow Overview*, a page per step): decompose top-down, write bottom-up --
schemas and a golden, each module alone in its harness, then `HwSystem(sim, dut)` and the system flow.
The protocol is `docs/guide/systems/command_response.md`: command-response is the default shape (a command
carrying `n` and a `tx_id`, the work on `n` elements, the results headed by a `Resp` that echoes it, and a
`Status` per command on its own stream; an error is fatal -- close the output, report, stop taking input;
through a pipeline the command travels with the data and the last stage answers) -- the page links every
layer it touches.

### Writing HLS kernel bodies

Before writing or reviewing a kernel body, read `docs/guide/vectorization/hls/loop_optimization.md`
(*Design patterns for loop optimization*): the lane loop for several samples per bus word (a word per
iteration with the compute unrolled, or one element per iteration reading a word every PF), a
straight-line loop per message as the default body shape (a single-firing state machine is an
optimization), and the timing rule "do not decide, compute and commit in one iteration".  Never pack or
unpack a word by hand -- use the generated `<elem>_array_utils` lane routines.

### Synthesis flow

A Component's Python behavior is translated to Vitis HLS C++ via `BuildConfig` (`build/build.py`). `sv_synth` / `sv_impl` scripts drive Vitis and Vivado from generated TCL. AI-assisted prompt generation can derive HLS code from the Python `forward()` specification.

## Notes

- Python 3.10+ required.
- Vitis HLS is optional and only needed for synthesis tests (`-m vitis`). The toolchain is auto-detected by `waveflow/toolchain/toolchain.py`.
- Run everything inside the project's virtual environment. Its location, the installed Vitis/Vivado version, and any machine-specific setup the toolchain needs are per-machine: they belong in each developer's personal `CLAUDE.local.md` (gitignored), not here.
- A measured number belongs to a tool version. The supported version is Vitis/Vivado 2025.1: the `xczu48dr` and A53 platforms were calibrated with it (`plans/calib_2025_1.md`), and the toolchain check warns about a newer one. Another version does not reproduce every number (co-simulation of `examples/regmap` gives 49 cycles at 2024.1 against 5 at 2025.1), so name the version next to any measured number. The `studies/mimo_cg` study was measured entirely with 2024.1.
- The project is early-stage research software; many planned features are not yet built.
- Non-commercial use only under the Waveflow Research License.
