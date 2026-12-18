---
title: Composite kernel interleaver
parent: Reference examples
nav_order: 4
has_children: true
example_dir: examples/interleaver
summary: "A gather accelerator, Y[i] = X[P[i]]: a free-running composite of six hls::task stages that reads P and X from memory through the framework's MemRStream, holds X in block RAM on a stream of blocks so the index-driven reads are single-cycle, and writes Y through MemWStream with a done timed at the commit. Two reads a job through one reader, framed by an in-band descriptor that paces the pipeline (one job in flight). Its own compute stage, il_compute, has a loop timing model latency + ii*(n-1) fitted from RTL runs at several sizes and stored in the example's calib directory, while the m_axi bus law is loaded from the platform; pysim and RTL agree on the period to 0.7%. A twelve-job RTL gate guards against the m_axi pointer-FIFO deadlock (Vitis/Vivado 2025.1, xc7z020, 100 MHz)."
---
# Interleaver: a gather accelerator with a custom compute stage

## Learning objectives

1. **Give a compute stage random access to a buffer on chip** with a stream of blocks, overlapping the
   next job's load with this job's compute ([module overview](interleaver.md#why-a-stream-of-blocks);
   `test_inband_pysim_golden`, `test_inband_variable_length`).
2. **Frame two reads through one `MemRStream` with an in-band descriptor** that paces the free-running
   pipeline and returns a done timed at the commit ([Python](python.md); `test_inband_uses_framework_mem_streams`,
   `test_twelve_jobs_past_the_pointer_fifo_wall`).
3. **Declare and fit a custom stage's timing model**, `latency + ii·(n − 1)`, from RTL runs at several sizes,
   and store the fit where a build loads it ([the timing model](timing_model.md),
   [fitting it](timing_fit.md); `test_fit_load_predict_roundtrip`, `test_fit_needs_two_sizes`).
4. **Compare pysim's timing with the RTL's** stage by stage from a trace
   ([RTL timing](rtltiming.md); `test_compare_joins_by_stage_and_scores_the_period`).

## What it shows

A gather, `Y[i] = X[P[i]]`: the [memory copy](../memcpy/index.md) plus the two things copying never
needs, a real compute stage and on-chip random access. Six `hls::task` stages in a free-running
composite, wired by internal streams and a stream of blocks, driven by a command stream and reporting on
a done stream. The reader and writer are the framework's calibrated `MemRStream` / `MemWStream`; the
compute stage `il_compute` is the example's own, so its timing is fitted here. [Block diagram](diagram.html).

## The files

| file | what to copy from it |
|---|---|
| `examples/interleaver/interleaver_inband.py` | `InterleaverCmd` (the boundary command), `IlDesc` (the framed internal descriptor), the composite `InterleaverInband` on the framework's mem streams |
| `examples/interleaver/include/il_*_task.h` | the hand-written bodies: command receiver, load, compute (the gather on the stream of blocks), store |
| `examples/interleaver/interleaver_inband_sim.py`, `interleaver_sim.py` | the testbench graph, the arena layout, the `Y = X[P]` check |
| `examples/interleaver/interleaver_inband_system_build.py` | the system cut at the kernel, the twelve-job RTL gate (`WANT_LAST_DONE_CYCLE`) |
| `examples/interleaver/calibrate_compute.py` | `fit_compute_model` and `calibrate`: the direct fit of `il_compute`, written to `calib/zynq7020_bfm_100mhz/` |
| `examples/interleaver/interleaver_figures.py` | the pysim activity diagram of the six stages |

## The trap

**A test of one or two jobs cannot see a deadlock that starts at the seventh.** The reader reads twice a
job and the writer once; when the generated top passed its `m_axi` pointers `offset=slave`, each
pointer-owning task got a small FIFO of pointers refilled in lockstep, the writer's filled, and the
pipeline stopped after six jobs, bit-exact until then. The generator now emits `offset=off` with
`stable`. `test_twelve_jobs_past_the_pointer_fifo_wall` runs twelve jobs and pins the last done at cycle
1,326; fewer than twelve completions means the deadlock is back.

## Checked by

- pysim: `test_inband_pysim_golden`, `test_inband_variable_length`, `test_inband_uses_framework_mem_streams`,
  `test_inband_tb_pysim_golden`, `test_the_system_runs_the_same_golden`; codegen: `test_inband_codegen_shape`,
  `test_inband_tb_codegen`; the fit: `tests/examples/test_interleaver_compute_calib.py`.
- RTL (`-m xsi`): `test_twelve_jobs_past_the_pointer_fifo_wall` (98 cycles a job at n = 64, the last done
  at 1,326), `test_rtl_recordings_match_pysim`.
- Vitis HLS and Vivado 2025.1, `xc7z020` at 100 MHz (Fmax about 111 MHz from csynth). pysim and RTL
  agree on the period to 0.7% (RTL 302, pysim 300 cycles a job at the size `rtltiming.md` measures).

## The pages

| page | answers |
|---|---|
| [Module overview](interleaver.md) | the gather, the six stages, why a stream of blocks, the in-band descriptor |
| [Python](python.md) | the descriptor split, the two-reads forwarding chain, the leaves, the composite |
| [Testbench (Python)](testbench.md) | the graph around the design, the arena layout, the golden check |
| [DUT codegen](codegen_dut.md) | the `ap_ctrl_none` `hls::task` top, why every body is hand-written, csynth |
| [The system](system.md) | the testbench graph cut at the kernel; the top, harness and scenario derived |
| [RTL simulation](rtlsim.md) | the harness in xsim, the twelve-job gate |
| [The timing model](timing_model.md) | `il_compute`'s loop model and its parameters |
| [Timing in pysim](pytiming.md) | what pysim measures, the six-stage activity plot |
| [RTL timing and the comparison](rtltiming.md) | the RTL cadence from a trace, the table against pysim, the reader residual |
| [Fitting the timing model](timing_fit.md) | the direct fit of `il_compute` and where the fit is stored |

## Run it

```bash
python -m pytest tests/examples/test_interleaver_inband.py tests/examples/test_interleaver_compute_calib.py
python -m pytest tests/examples/test_interleaver_inband_xsi.py -m xsi     # needs Vitis, Vivado
python examples/interleaver/calibrate_compute.py --platform zynq7020_bfm_100mhz
```
