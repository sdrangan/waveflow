---
title: Micro-scheduler on a CPU
parent: Reference examples
nav_order: 20
example_dir: examples/cpu_sched
summary: "Software on a calibrated processor, beside hardware: a micro-scheduler runs on the Cortex-A53 platform model (Processor, SwFunction, CpuPlatform), keeps a ready list with the very algorithm the platform was calibrated on, and dispatches seeded Poisson jobs to SimpFun accelerators over AXI-Lite with interrupt completion. The CpuReport prices every scheduler operation -- latency, queueing, energy, footprint, how far from the calibration -- and the scheduler's trace replays on gem5 to check the model: 43.1% high on back-to-back calls (gem5 v25.1 HPI, Vitis 2025.1 gcc)."
---

# Micro-scheduler on a CPU

## Learning objectives

1. **Write software as `SwFunction` calls on a calibrated `Processor`**, each run on the real data and
   priced from the work counters it reports ([What it computes](#what-it-computes);
   `test_every_job_runs_once_and_returns_the_right_answer`).
2. **Make each decision inside the call that commits it**, so two processes waiting for a core cannot act
   on the same state ([Driving it](#driving-it); `run()` raises unless every job is dispatched exactly
   once, checked by `test_every_job_runs_once_and_returns_the_right_answer`).
3. **Read a `CpuReport`**: latency, queueing, energy, footprint, and how far each price is from the
   calibration (`INTERPOLATED`, `EXTRAPOLATED`) ([Measured](#measured);
   `test_the_report_prices_every_scheduler_operation`, `test_the_example_outcome_is_pinned`).
4. **Check the model against gem5** by replaying the run's trace, and state its error
   ([Measured](#measured); `test_the_trace_replays_to_the_same_counters`).

## What it computes

A scheduler that is *software*, on the calibrated Cortex-A53 of the
[processor model](../../guide/cpu/index.md), handing jobs to accelerators that are *hardware*
(`examples/cpu_sched/cpu_sched.py`):

- **Jobs** arrive as a seeded Poisson stream (0.6 µs mean inter-arrival by default), each with a priority.
- **The scheduler** keeps its ready list as a Python list sorted by `(priority, id)`. Every change is a
  call on the `Processor`: an arrival is an `add`, a dispatch removes the head (`delete`) and hands it
  over (`dispatch`), and a periodic aging pass promotes the least urgent waiting job (`reprio`). Each
  call runs the calibrated `sched_ops` algorithm on the real list and is priced by the platform's models
  from the counters it reports.
- **The accelerators** are two host-activated `SimpFun` kernels ([`accel.py`](../../../examples/cpu_sched/accel.py)) behind their own
  AXI-Lite links: a dispatcher writes `x`, `a`, `b`, launches, sleeps on the interrupt and reads `y`. The
  bus time is the bus model's; the core is free meanwhile.

The platform is `waveflow/calib/platforms/a53_hpi_1200mhz_gem5v25_1_vitis2025_1/` (`CpuPlatform`): gem5
v25.1's HPI core and McPAT at 22 nm, the kernels compiled by Vitis 2025.1's aarch64 gcc 13.3.0.

## Driving it

```bash
python -m examples.cpu_sched.cpu_sched --jobs 200 --accels 2
```

The trap is a decision taken outside the call that commits it. A call's body runs when it is granted a
core, so a dispatcher that reads the head of the list and *then* calls `delete` races another dispatcher
waiting for the core: both read the same head, one job runs twice, another is stranded, and the run never
ends. The aging pass has the same trap with its target. Both choices are made inside the call, and `run()`
raises unless every job is dispatched exactly once ([scheduling](../../guide/cpu/scheduling.md)).

A second, quieter trap: each `add` runs in a process of its own. If the arrival process made the call
itself, it would draw the next arrival only after the previous add finished, and a stream configured at
0.3 µs would arrive every 0.6 µs while the report looked healthy.

## Measured

The run above, on the Vitis 2025.1 platform's models (pinned by `test_the_example_outcome_is_pinned`):

```text
200 jobs in 209.7 us simulated; all correct: True
CPU utilization [0.793]; energy 26.329 uJ (dynamic 6.009, static 20.320)
  sched_ops.add      n  200  mean   1731.2 ns  wait  1335.5 ns    12994.8 pJ/call  EXTRAPOLATED {'EXTRAPOLATED': 26, 'INTERPOLATED': 174}  ws 736.0 l1  code 696 B
  sched_ops.delete   n  200  mean    687.5 ns  wait   401.3 ns    12944.2 pJ/call  INTERPOLATED {'INTERPOLATED': 200}  ws 744.0 l1  code 696 B
  dispatch           n  200  mean    561.3 ns  wait   461.0 ns     1917.7 pJ/call  INTERPOLATED {'INTERPOLATED': 200}  ws None None  code 112 B
  sched_ops.reprio   n   13  mean   3824.6 ns  wait  3066.7 ns    33704.8 pJ/call  INTERPOLATED {'INTERPOLATED': 13}  ws 744.0 l1  code 696 B
```

- `sched_ops.add` reads `EXTRAPOLATED` for exactly the 26 arrivals that found the list empty: the model
  was fitted on lists of 1 to 1,024 entries. The list peaks at 92 jobs.
- Static power dominates the energy although the core is busy four fifths of the time.
- At 0.3 µs mean inter-arrival the system cannot keep up: the list grows to 177 jobs and the run takes
  319 µs.

**Against gem5.** The scheduler's operations are recorded as a trace (`--trace`), and
[`sched_replay.c`](../../../examples/cpu_sched/sched_replay.c) replays them on gem5's HPI core with the
same list algorithm (`python -m examples.cpu_sched.replay`). The committed trace,
`tests/fixtures/cpu/cpu_sched_trace.jsonl`, is 410 operations and 200 dispatches; the replay sees exactly
its counters. In one measured region around all of them gem5 counts 63,124 cycles and the model predicts
90,347: **43.1% high**. The model was calibrated one isolated call at a time, and a scheduler running back
to back pays less per call: a documented limit of the shipped platform
([calibration](../../guide/cpu/calibration.md)). Pricing the trace through the model takes about 4 ms;
gem5, with a marker around every operation, 657 s
([what each fidelity costs](../../evaluation/sim_speed/cpu.md)).

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/a53_hpi_1200mhz_gem5v25_1_vitis2025_1/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/a53_hpi_1200mhz_gem5v25_1_vitis2025_1) (`*`).
<!-- records:end -->

## Estimating a configuration not measured

Every price comes from the platform's models, which report their own range: a call priced inside the
calibrated inputs is `INTERPOLATED`, outside it `EXTRAPOLATED`, so a new workload says where it leaves the
calibration. For a sequence of back-to-back calls, expect the model to price high, by about 43% on this
trace; replay the trace on gem5 (`-m gem5`) to measure the error for your own.

## Using it

Import `Processor` (`waveflow.cpu.processor`), `SwFunction` (`waveflow.cpu.task`), `CpuPlatform`
(`waveflow.cpu.platform`) and `CpuReport` (`waveflow.cpu.report`): load the platform, write each
software operation as a `SwFunction` that runs on the real data and reports its work counters, and put
the decisions inside the call. Copy `examples/cpu_sched/cpu_sched.py` for the arrival process, the
dispatchers and the accelerators on AXI-Lite with interrupts.
