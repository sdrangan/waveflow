---
title: Emitter detection and AoA
parent: Examples
nav_order: 1
has_children: true
example_dir: examples/aoa_detect
summary: "The case Waveflow's timed simulation is for: a design whose timing depends on its data. A receiver watches frequency channels for emitters that come and go; a cheap energy test runs every block, and the expensive angle search only when it fires, so the work arrives in bursts on search units and a memory the channels share, and whether an answer is lost or late depends on queueing. Throughput, delay and loss show only over long runs: pysim gives the RTL's answers on whole designs in seconds instead of most of an hour, so an optimizer finds the best design in 2.4 to 3.4 times less tool time. At equal memory a pool of buffers keeps its block error at 1.6% where a ring of slots reaches 9.1%."
---
# Emitter detection and AoA

Waveflow adds a Python model of the hardware, **pysim**: a fast, loosely-timed simulation whose timing is
calibrated against the RTL. It earns its keep on designs whose **timing depends on the data**. There,
throughput, delay and loss show only over long simulations, and RTL simulation is too slow to run them for
every design an exploration considers. This example is the simplest such design we could find, and the one
we use to test whether a calibrated simulator makes design-space exploration cheaper.

The receiver watches several frequency channels on an antenna array for emitters that come and go. Every
block, a cheap energy test runs on each channel; only when it fires does the expensive search for the
emitter's angle run, about 25 times the cost. So the work arrives when the emitters do, in bursts, on search
units and a memory that the channels share. Whether an answer is lost or late depends on queueing, which a
bit-exact model, with no notion of time, cannot see:

![In hardware, three sources of timing: buffers that overflow, units and a memory port the streams contend for, and searches that take about a block](../../overview/figures/talk_timing.png)

**Why it is worth reading.** For a designer, it shows what a calibrated simulator buys: the same answers as
RTL on whole designs, in seconds instead of most of an hour, so a design space can be explored on long
traces. For an agent, it is the reference for a design with shared units, queues and data-dependent timing:
a capture that never stalls, a controller dispatching jobs to pools of units, and two ways to hold the
blocks they read (a ring of slots, a pool of buffers).

## What you will learn

1. **Recognize when a design's timing depends on its data:** expensive work triggered by a test on the data,
   units and memory shared across streams, and buffers that can overflow or go stale.
2. **Score a design by its delay and loss statistics** over long workloads, against a bit-exact golden that
   has no delay ([the metric](site_study.md#the-metric-a-per-block-answer-and-when-it-is-final)).
3. **Sweep design parameters in pysim** and choose from the front of resources against delay, with RTL
   confirming only the finalists ([the front](site_study.md#the-front)).
4. **Calibrate each block once at RTL**, so pysim can stand in for RTL across the whole design space
   ([the timing](timing.md), [pysim against RTL](site_study.md#at-rtl-the-papers-designs-against-pysim)).

## What it found

pysim calibrated against Vitis HLS, Vivado and xsim 2025.1 on the `xczu48dr` at 250 MHz:

- **The memory design decides the error.** At equal memory, a pool of buffers keeps its block error at
  **1.6%** where a ring of slots reaches **9.1%**; the ring needs twice the memory to qualify.
- **pysim gives the RTL's answers.** On the paper's three designs, every count, decision and block-error rate
  is the RTL's, the 99th-percentile delay within 10 cycles; a design takes 10 to 16 s in pysim against about
  0.7 hours at RTL.
- **It makes exploration cheaper.** The same optimizer finds the best design in **2.4 to 3.4 times less tool
  time** with pysim than at RTL; on short RTL traces it never finds it at two of the three resource levels.

These pages describe the application. The design-space exploration built on it -- the optimizer, and agents
with and without the simulator -- is [Agentic design-space exploration](../../evaluation/agentic_dse/index.md).

## Pages

| Page | What it covers |
|---|---|
| [The problem](problem.md) | The signal model, the emitters' on/off process, what is measured, and what can be designed. |
| [The algorithm](algo.md) | The per-channel search / track state machine, each stage's maths and cost, and its thresholds. |
| [The architecture](arch.md) | The capture and power detector, the ring, the controller and the pools of search and check units, with a diagram. |
| [The workload](workload.md) | A cell site ray-traced with Sionna RT: three sectors, emitters switched on and off with bursts and pulsing. |
| [Results: ring and pool](site_study.md) | The two memory designs, the per-block metric, the front over 516 designs, the thresholds searched in pysim, pysim against RTL, and the optimizer replayed. |
| [The timing](timing.md) | The cycle model of every block and where each number comes from, measured at RTL. |
| [History](history.md) | How the models and the study's load got to where the results state them. |

**An earlier, smaller study** (one sector, the ring only) is kept for its records:
[the parameters](param.md), [first results](results.md), [the design-space benchmark](dse.md),
[the flow's cost and accuracy](flow_cost.md) and [one optimizer, two arms](optimizer.md).

## Code

In `examples/aoa_detect/`:

- `workload.py`, `rt_pool.py`: the workloads (the ray-traced site, and the earlier geometric one) and their
  truth logs; `golden.py`, the bit-exact golden; `score.py`, the event and per-block metrics;
- `capture.py`, `ring.py`: the capture and power detector, the ring and the pool of buffers
  (`ring.PoolLayout`); `controller.py`, `units.py`, `search_unit.py`: the controller and the units;
  `system.py`, `AoaSystem`, the whole design in pysim; `src/`, the HLS bodies;
- `dut_rtl.py`, `dut_v4.py`: the whole design at RTL against pysim;
- `dse/`: the design space (`space.py`), the sweeps and the cache (`oracle.py`, `sweep.py`, cache `v7` for the
  study), the selection rule (`scan.py`), the 10,000-block check (`top10.py`), the hold depth
  (`pool_holds.py`), the thresholds (`thresholds.py`), the figures (`plots_site.py`), and the earlier study's
  benchmark and replay.

Tests in `tests/examples/test_aoa_*.py`. The study's plan and record is `plans/aoa_buffer_pool.md`; the first
sketch of the idea is `idea.md` in the example's folder.
