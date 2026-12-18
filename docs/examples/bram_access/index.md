---
title: A memory reached three ways
parent: Reference examples
nav_order: 6
has_children: true
example_dir: examples/bram_access
summary: "A BRAM shared by two tasks, the pattern: one true-dual-port memory outside the Vitis kernel, hand-written Verilog (bram_t2p.v, an rtl_module) joined by a generated wrapper, reached through BramIF by two free-running tasks with three transactions -- WRITE a payload in (II=1), COMPUTE over the words in place (II=2, a read-write port), READ them back (II=1). Every transaction answers with (tid, status); the read fill comes from the READ_LATENCY the Verilog declares; the RTL runs the real memory under XSI, and a read-during-write hazard is found from the waveform, with a deliberate collision as the positive control."
---
# A memory reached three ways

## Learning objectives

1. **Share a BRAM between two tasks**: the memory outside the kernel as hand-written Verilog
   ([`rtl_module()`](../../guide/comp_codegen/rtl_module.md)), a generated wrapper joining it, each task
   reaching it through a `BramIF` registered with `add_rtl_if` ([Python model](python.md),
   [code generation](codegen.md); `test_the_memory_ports_stay_boundary_ports_of_the_kernel`,
   `test_bram_access_system_top_instantiates_the_wrapper`).
2. **Price a port by its access shape**: a write or a read at II=1, an in-place compute at II=2 on a
   read-write port ([reading the trace](timing.md);
   `test_the_compute_costs_two_cycles_per_element_and_the_write_costs_one`,
   `test_each_loop_achieves_the_ii_its_port_allows`).
3. **Take the read latency from the memory, not from Python**: pysim pays the fill the Verilog's
   `READ_LATENCY` declares, then a word a cycle ([Python simulation](pysim.md);
   `test_the_read_latency_is_read_from_the_memory_not_declared`,
   `test_the_two_backends_agree_on_rate_and_the_model_pays_the_fill`).
4. **Check a hazard from the waveform, with a positive control**: scan for read-during-write on the
   memory's nets, and drive a deliberate collision that the scan must find
   ([reading the trace](timing.md#the-hazard-that-cannot-be-heard); `test_a_deliberate_hazard_is_detected`,
   `test_scenario_zero_has_no_hazard`).

## What it shows

Two free-running tasks share one true-dual-port BRAM that lives outside the kernel and inside its
wrapper, since a memory shared by two tasks has no expression inside a Vitis kernel
([the BRAM interface](../../guide/interface/primitive/bram.md#why-a-shared-memory-cannot-live-inside-a-kernel)).
Every transaction takes a command and answers `(tid, status)`: a write has no return path, and a refused
read would otherwise look like a quiet stream. [Block diagram](diagram.html).

| transaction | access case | cost |
|---|---|---|
| `WRITE` | a timed transfer into the memory | 1 access an element, II=1 |
| `COMPUTE` | in place, no transfer | 2 accesses an element, II=2 |
| `READ` | a timed transfer out of the memory | 1 access an element, II=1 |

![Two tasks, BramWriteCmd and BramReadCmd, inside the bram_access Vitis kernel; the bram_t2p memory beside the kernel but inside the bram_access_top wrapper, reached over buf_w and buf_r bram ports; six streams on the left carrying commands, payload and responses.](figures/bram_access_topology.svg)

## The files

| file | what to copy from it |
|---|---|
| `examples/bram_access/bram_access.py` | the schemas, the two tasks' pysim bodies, the `BramIF` ports with `add_rtl_if`, the memory as an `rtl_module` |
| `examples/bram_access/src/bram_write_compute_task.h` | one task, one read-write port: `WRITE` at II=1, `COMPUTE` in place at II=2 |
| `examples/bram_access/src/bram_read_cmd_task.h` | the reader: a read-only port, a word a cycle after the fill |
| `examples/bram_access/src/bram_cmd_range.h` | the range check a refused command answers with, safe at a narrow word |
| `waveflow/build/rtl/bram_t2p.v` | the memory: true dual port, its `READ_LATENCY` the single source of the fill |
| `examples/bram_access/bram_access_system_build.py` | the system flow, the traced RTL run, the collision scenario |
| `examples/bram_access/bram_access_figures.py` | the activity diagrams of the trace |

## The trap

**A hazard nothing reports.** The design permits a read and a write to overlap; keeping ranges disjoint
is the caller's job. The memory's `$error` guard prints nothing in the XSI shared-library flow (Vivado
2025.1), so a gate that checks the log for a collision message always passes. The condition is checked
from the waveform instead (`waveflow.utils.bram_trace.find_read_during_write`), and an empty scan
counts only because `test_a_deliberate_hazard_is_detected` drives a collision the scan must find.

**A second port that is not wired.** Declared `ram_1wnr`, the compute loop reaches II=1 by reading on
port B, which the wrapper leaves unconnected; nothing says so until RTL. The port's `access` derives
`ram_1p` ([the BRAM interface](../../guide/interface/primitive/bram.md#accessreadwrite-and-the-storage_type-that-follows));
`test_the_kernel_really_got_bram_ports_and_exactly_the_halves_it_declared` checks what Vitis emitted.

## Checked by

- pysim: `tests/examples/test_bram_access.py` -- the witness values, refused writes, reads and computes,
  generated headers and status enums, the fill from the Verilog; `tests/examples/test_bram_access_system.py`.
- RTL: `tests/examples/test_bram_access_xsi.py` (`-m xsi`, Vitis and Vivado 2025.1) -- the real
  `bram_t2p.v` in the run, the II of each loop, both tasks live at once, the hazard scan and its
  positive control.

## The pages

| page | answers |
|---|---|
| [Python model](python.md) | the three transactions, the schemas, the two task bodies, the top with the memory beside it |
| [Python simulation](pysim.md) | running it, the test vectors, recording the timing |
| [Code generation](codegen.md) | the kernel, `bram_t2p.v`, and the wrapper that joins them |
| [RTL simulation](rtlsim.md) | the XSI run and its trace |
| [Reading the trace](timing.md) | the activity diagram, the hazard scan, the in-place cost, pysim against RTL |

The interface itself is [BRAM -- memory between modules](../../guide/interface/primitive/bram.md); the
[RF shot buffer](../../guide/rf/rfshotbuf/) is built on the same structure.

## Run it

```bash
pytest tests/examples/test_bram_access.py tests/examples/test_bram_access_system.py
python -m examples.bram_access.bram_access_system_build      # csynth and the traced RTL run (Vitis, Vivado)
pytest -m xsi tests/examples/test_bram_access_xsi.py
```
