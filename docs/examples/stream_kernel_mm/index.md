---
title: The polynomial on a bus
parent: Reference examples
nav_order: 2
has_children: true
example_dir: examples/stream_kernel
summary: "A kernel put on a bus with a software host: the free-running polynomial of the stream example -- the same class, the same csynth'd RTL -- placed behind memory-mapped queues on an AXI-MM crossbar. The kernel's class declares its views (mm_views: a queue in front of its input, a queue behind each output) and build_mm_device builds them; the system is HwSystem(sim, dut) with the device and the crossbar as the DUT; the host is a two-thread SwHost -- a writer and a reader that sizes each result from its header -- that never polls, waiting on the queues' interrupts, with a C++ twin that runs the same scenario at RTL and leaves identical traces. The device also runs in its own harness, the host on a direct link with no crossbar. Composition: pysim's cycles, composed from the kernel's calibrated record and the queue and crossbar models with nothing fitted, land within 5% of the RTL (+1.8% behind the crossbar, +3.5% on the direct link; Vitis/Vivado 2025.1)."
---
# The polynomial on a bus

## Learning objectives

1. **Put a stream kernel on a bus without changing it**: declare its memory-mapped views in `mm_views`,
   build the device with `build_mm_device`, and place it on an AXI-MM crossbar as the DUT of
   `HwSystem(sim, dut)` ([the device](device.md), [the system](system.md);
   `test_pysim_matches_the_golden_through_the_bus`).
2. **Write a two-thread `SwHost` that waits on interrupts and never polls**, with a C++ twin whose traces
   at RTL equal pysim's ([the host](host.md); `test_the_host_never_polls`, `test_rtl_host_traces_match_pysim`).
3. **Run a device in its own harness**, the host on a direct link and no crossbar
   ([composition](composition.md#the-devices-own-harness); `test_the_device_harness_runs_without_a_crossbar`,
   `test_rtl_device_harness_traces_match_pysim`).
4. **Check that timing composes**: pysim's cycles from the kernel's calibrated record and the queue and
   crossbar models, nothing fitted, within 5% of the RTL ([composition](composition.md#the-composition-check);
   `test_composition_holds_without_fitting`, `test_device_composition_holds_without_fitting`).

## What it shows

The [free-running polynomial](../stream_kernel/index.md)'s `PolyKernel`, unchanged and with the same RTL,
behind memory-mapped queues on a crossbar and driven by a software host: the smallest bus system, one
kernel, one crossbar, one host. The kernel's timing is the record calibrated in its stream harness, loaded
unchanged, and the system's timing composes from it. [Block diagram](diagram.html).

## The files

| file | what to copy from it |
|---|---|
| `examples/stream_kernel/stream_kernel.py` | `PolyKernel.mm_views`: which stream becomes which view (a queue in, a queue behind each output) |
| `examples/stream_kernel/stream_kernel_mm.py` | `mm_system(cmds, direct)`: `build_mm_device`, the crossbar, the address map, an `IrqIF` per view, `HwSystem`; `PolyHost`, the two-thread `SwHost` |
| `examples/stream_kernel/poly_kernel_host.h` | the host's C++ twin on the generated endpoints |
| `examples/stream_kernel/stream_kernel_build.py` | the prefixed steps on the stream example's DAG: `mm_` (behind the crossbar), `dev_` (the device alone) |
| `tests/examples/test_stream_kernel_mm.py` | the gates, with the RTL cycle counts pinned |

## The trap

**A host that polls a queue's status spends bus cycles that compete with the data.** The host here waits
on each queue's interrupt instead; `test_the_host_never_polls` spies on its bus reads and fails on any
read of a queue's status half. A reader that does not size each result from its `Resp` header would read the wrong
number of words after the first command of a different length.

## Checked by

- pysim: `test_pysim_matches_the_golden_through_the_bus`, `test_the_host_never_polls`,
  `test_it_is_built_the_d12_way`, `test_the_device_harness_runs_without_a_crossbar`.
- RTL (`-m xsi`): `test_rtl_host_traces_match_pysim`, `test_rtl_device_harness_traces_match_pysim`,
  `test_composition_holds_without_fitting` (RTL 385 cycles, pysim within 5%),
  `test_device_composition_holds_without_fitting` (RTL 370 cycles).
- Vitis HLS and Vivado 2025.1, `xc7z020clg484-1` at 100 MHz.

## The pages

| page | answers |
|---|---|
| [The device](device.md) | `mm_views`, `build_mm_device`, the address layout, why the status is a queue |
| [The system](system.md) | the crossbar, the address map, the interrupt lines, `HwSystem(sim, dut)`, the `mm_` steps |
| [The host](host.md) | two threads, results sized from their header, interrupts and no polling, the C++ twin |
| [Composition](composition.md) | the device's own harness, the composition check against the RTL, one command on the bus |

The protocol, the golden and the kernel are the stream version's:
[the protocol](../stream_kernel/protocol.md), [the golden](../stream_kernel/golden.md),
[the kernel](../stream_kernel/kernel.md). A larger bus system, two kernels and a credit link, is
[Two kernels on a bus](../markov/index.md); a kernel reconfigured through a register bank is
[A memory-mapped FIR](../mm_fir/index.md).

## Run it

```bash
python -m examples.stream_kernel.stream_kernel_build --through mm_pysim       # pysim only
python -m examples.stream_kernel.stream_kernel_build --through mm_compare     # behind the crossbar (Vitis, Vivado)
python -m examples.stream_kernel.stream_kernel_build --through dev_compare    # the device alone, a direct link
```
