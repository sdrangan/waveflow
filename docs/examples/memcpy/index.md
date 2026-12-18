---
title: Free-running memory copy
parent: Reference examples
nav_order: 15
has_children: true
example_dir: examples/mem_copy
summary: "MemRStream and MemWStream, the memory adaptors, in a copy kernel -- also the pattern for a kernel that masters memory. A composite of free-running hls::tasks (Sequencer -> MemRStream -> MemWStream) copies a run of words between memory regions over two m_axi bundles, each command forwarded in-band with its data. Vitis cannot co-simulate a free-running kernel, so it is stated as HwSystem(sim, dut) and its RTL is driven through XSI: 16 jobs of 128 64-bit words finish at cycle 3000 (Vitis/Vivado 2025.1, 100 MHz), a job every 187 cycles, the writer the bottleneck. The adaptors' and the bus's timing models ship pre-fit for the platform, so pysim reproduces the RTL's period with no calibration of its own."
---

# Free-running memory copy

## Learning objectives

1. **Make a kernel master memory through `MemRStream` / `MemWStream`**: two `m_axi` bundles, each
   command forwarded in-band with its data, no memory logic of the kernel's own
   ([module overview](memcpy.md), [Python model](python.md); `test_mem_copy_pysim_golden`,
   `test_mem_copy_framed_desync_proof`).
2. **State a memory-mastering kernel as `HwSystem(sim, dut)`** with a `MemoryMod` in the testbench, and
   check the golden on the words the RTL wrote into it ([the system](system.md),
   [RTL simulation](rtlsim.md); `test_mem_copy_system_recordings_match_pysim`,
   `test_mem_copy_system_golden_and_cycles`).
3. **Find the bottleneck of a pipeline from a traced RTL run**: per-firing spans split into own work and
   waiting ([visualizing timing](timing.md); `test_timing_page_embeds_them`).
4. **Reuse the platform's pre-fit timing** of the adaptors and the bus, so pysim matches the RTL's
   period with no calibration of your own ([visualizing timing](timing.md#and-the-pysim-matches--for-free);
   `test_calibrated_pysim_reproduces_the_rtl_period`, `test_without_calibration_the_period_is_short`).

## What it computes

`MemCopy` (`examples/mem_copy/mem_copy.py`) copies a run of words from one memory region to another. A
`CopyCmd` on `s_cmd` names the source offset, the destination offset and the word count; a `CopyResp`
on `s_done` echoes its `tx_id` once the writes are done. Inside, three free-running tasks:

| task | what it does |
|---|---|
| `Sequencer` | splits a `CopyCmd` into a read command and a write command, in-band |
| `MemRStream` (library) | reads the words over `m_in` (`gmem0`) and relays the writer's descriptor with them |
| `MemWStream` (library) | takes its command welded to its data, writes over `m_out` (`gmem1`), answers `CopyResp` |

Parameters: `mem_dwidth` (64 by default), the clock (100 MHz), and `platform_dir` to attach the
platform's timing models. The [block diagram](diagram.html) is drawn from `mem_copy_system()`.

## Driving it

`mem_copy_system()` (`examples/mem_copy/mem_copy_sim.py`) wires a command driver, a completion sink and
one `MemoryMod` arena both bundles share, and cuts the kernel out as the DUT
(`DutTop.of("mem_copy_dut", sim, comps=[parts.dut])`). Jobs are `CopyJob(src_off, dst_off, n_words)`;
`copy_arena(jobs)` builds the arena and its golden. The generated top declares each `m_axi` port with
`offset=off` and `stable` ([DUT codegen](codegen_dut.md)).

## Measured

| scenario | result | part, clock | tool | source |
|---|---|---|---|---|
| 16 jobs of 128 words, 64-bit | last `CopyResp` at cycle 3000 | `zynq7020_bfm_100mhz`, 100 MHz | Vitis / Vivado 2025.1 | xsim; `test_mem_copy_system_golden_and_cycles`, `test_the_rtl_copies_and_finishes_at_the_kernel_gate` |
| the same, steady state | a job every 187 cycles; the writer busy all 187, the reader 153 plus 34 waiting | `zynq7020_bfm_100mhz`, 100 MHz | Vitis / Vivado 2025.1 | traced xsim run ([visualizing timing](timing.md)) |
| pysim with the platform's models | the 187-cycle period, 0.0% off | `zynq7020_bfm_100mhz` | pysim | `test_calibrated_pysim_reproduces_the_rtl_period` |
| pysim with no platform | the 16 jobs end at about 2,361 cycles: a lower bound | -- | pysim | `test_without_calibration_the_period_is_short` |

Resources are not measured on these pages.

<!-- records:begin -->
**Records:** none in the ledger yet: the numbers above are on these pages only, and an estimate starts from them.
<!-- records:end -->

## Estimating a configuration not measured

The period is set by one direction, `max(read, write)`, not their sum; here the writer. Run pysim with
`platform_dir` set: the adaptors' and the bus's models are a property of (component, platform), keyed by
the configuration (so a 64-bit writer's model is not handed to a 32-bit one), and predict the period for
other word counts and job mixes. `examples/mem_copy/mem_copy_sweep.py` builds larger scenarios with
non-overlapping regions and a run bound that scales with them. Without a platform, pysim gives the right
shape and a lower bound, not a prediction.

## Using it

Import the adaptors, `from waveflow.hw.mem_stream import MemRStream, MemWStream`, and put them in your
own composite as `MemCopy.__post_init__` does (`inband=True` on the reader to relay the writer's
descriptor). For your own memory-mastering kernel, copy `mem_copy_sim.py`'s system: the driver, the
sink, one `MemoryMod`, the cut.

## The pages

| page | answers |
|---|---|
| [Module overview](memcpy.md) | the three-stage design, the in-band forwarding protocol, the wiring |
| [Python model](python.md) | the schemas, the three `FreeRunMod` leaves and the composite |
| [Testbench (Python)](testbench.md) | the graph (`wire_mem_copy`), `MemCopySim`, the pysim step |
| [DUT codegen](codegen_dut.md) | what an `hls::task` is; the graph becomes the `ap_ctrl_none` top |
| [The system](system.md) | `mem_copy_system()`, the cut, what the system flow derives |
| [RTL simulation](rtlsim.md) | the system flow end to end, RTL against pysim, the golden at 3000 cycles |
| [Visualizing timing](timing.md) | the traced run: pipeline overlap, the bottleneck, where every cycle of the period goes |

## Run it

```bash
python examples/mem_copy/mem_copy_build.py --through pysim       # pysim
python -m examples.mem_copy.mem_copy_system_build                # csynth, the RTL under XSI, compared (Vitis, Vivado)
pytest -m xsi tests/examples/test_mem_copy_system_xsi.py tests/examples/test_mem_copy_unit_xsi.py
```
