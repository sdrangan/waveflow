---
title: Free-running polynomial
parent: Reference examples
nav_order: 1
has_children: true
example_dir: examples/stream_kernel
summary: "The pattern most accelerators take: one free-running kernel (FreeRunMod) that answers commands on streams. A polynomial evaluator reads a command (tx_id, a sample count, four coefficients) and its samples on one AXI4-Stream, writes the results headed by a Resp on a second and a Status on a third; a burst that ends early is fatal: the kernel reports it and stops. Shows the command-response protocol, DataSchema messages, a golden from intent, run_iter with one firing a command, the hand-written HLS body with the generated lane routines, the kernel's generated harness and system flow (csynth, the RTL under XSI, compared word for word with pysim), and timed phases calibrated in that harness. Copy it to write any kernel on streams; the same kernel on a bus is The polynomial on a bus."
---
# Free-running polynomial

## Learning objectives

1. **Write a kernel on streams in the command-response shape**: a command and its data on one stream, the
   results headed by a `Resp` that echoes `tx_id` and `n` on a second, a `Status` a command on a third
   ([the protocol](protocol.md), [the kernel](kernel.md); `test_pysim_matches_the_golden`).
2. **Make an error fatal**: on a burst that ends early, close the output, report, and take no more input
   ([an error is fatal](protocol.md#an-error-is-fatal); `test_an_early_tlast_is_fatal`).
3. **Take one kernel through the system flow alone**: its harness generated from its boundary, csynth, the
   RTL under XSI, and the RTL compared word for word with pysim ([the system flow](system_flow.md);
   `test_the_harness_is_generated_from_the_boundary`, `test_rtl_recordings_match_pysim`).
4. **Calibrate a kernel's timed phases in its own harness**, from a workload the kernel declares
   ([timing](timing.md); `test_the_calibration_workload_comes_from_the_kernel`,
   `test_timed_phases_record_every_command_answered`).

## What it shows

A polynomial evaluator, $y = c_0 + c_1 x + c_2 x^2 + c_3 x^3$ on float32 samples, as a free-running kernel:
no `ap_start`, no register map; it fires once a command and runs until an error stops it. The arithmetic
is trivial on purpose, so everything in it is the shape every kernel on streams copies:
`PolyKernel`, a `FreeRunMod` with framed stream ports, and its HLS twin. [Block diagram](diagram.html).

## The files

| file | what to copy from it |
|---|---|
| `examples/stream_kernel/stream_kernel.py` | the schemas (`CmdHdr`, `Resp`, `Status`), the golden from intent, `PolyKernel` (ports, `run_iter` one firing a command, the timed phases), its workload and calibration workload |
| `examples/stream_kernel/src/poly_kernel_task.h` | the HLS body: a straight-line loop per message, the generated lane routines, the fatal error path |
| `examples/stream_kernel/stream_kernel_build.py` | the build DAG: `codegen`, `csynth`, the system's RTL run, `compare`, `calib_phases` |
| `examples/stream_kernel/stream_kernel_figures.py` | the figure of one command at RTL, from the traced run |
| `tests/examples/test_stream_kernel.py` | the gates: counts asserted, a golden mismatch must fail the DAG |

## The trap

**An error that is not fatal hangs the system or looks like success.** A kernel that drops a short burst
and waits for the next command leaves the host waiting on a `Resp` that never comes, or misaligns every
command after it. The kernel closes its output on the error, writes a `Status` that says why, and reads
nothing more. `test_an_early_tlast_is_fatal` checks it; `test_a_golden_mismatch_fails_the_dag` checks
that the comparison can fail at all.

## Checked by

- pysim: `test_pysim_matches_the_golden`, `test_one_command_of_one_sample`,
  `test_the_dag_checks_pysim_against_the_golden`, `test_a_golden_mismatch_fails_the_dag`.
- RTL (`-m xsi`): `test_rtl_recordings_match_pysim`, the RTL's recordings equal to pysim's.
- Vitis HLS and Vivado 2025.1, `xc7z020clg484-1` at 100 MHz.

## The pages

| page | answers |
|---|---|
| [The protocol](protocol.md) | three streams, one command at a time, why the status has its own stream, errors fatal |
| [The golden](golden.md) | the schemas, the reference arithmetic, expected outputs computed from intent |
| [The kernel](kernel.md) | the ports, `run_iter`, the HLS body, the generated top |
| [The system flow](system_flow.md) | the kernel's harness, the build steps, pysim against the golden and the RTL |
| [Timing](timing.md) | the timed phases, calibrated in the harness and filed under the kernel's identity; one command at RTL |

The general practice behind the last two is [Developing module by module](../../guide/flows/units.md).
The same kernel on a bus is [The polynomial on a bus](../stream_kernel_mm/index.md); its host-launched
legacy form is [Streaming polynomial](../stream_inband/index.md).

## Run it

```bash
python -m examples.stream_kernel.stream_kernel_build --through pysim          # pysim only
python -m examples.stream_kernel.stream_kernel_build                          # through compare (Vitis, Vivado)
python -m examples.stream_kernel.stream_kernel_build --through calib_phases   # calibrate the timing
python -m pytest tests/examples/test_stream_kernel.py -m "not xsi"
```
