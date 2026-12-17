---
title: Emitter detection and AoA
parent: Examples
nav_order: 13.5
has_children: true
example_dir: examples/aoa_detect
summary: "A multi-antenna receiver watches C channels for emitters that come and go: a capture stores each channel's blocks and flags energy crossings, shared search and check units decide arrivals and departures, and the delay depends on queueing. The study: a three-sector ray-traced site (C = 12), one ring of slots against one pool of buffers, scored per block in pysim over a 516-design space and checked at RTL. At equal memory the pool keeps its block error at 1.5% where the ring reaches 10%; the ring needs twice the memory to qualify. An earlier study at C = 8 (one sector, the ring only) is kept at the end."
---
# Emitter detection and AoA

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside, hover for its resources.

**Status: in progress.** The study's results are on [Results: ring and pool](site_study.md): the
three-sector ray-traced site at $C = 12$, one ring and one pool, in pysim and at RTL. An earlier study at
$C = 8$ (one sector, the ring only) is kept in its own section at the end.

A receiver with $n_{rx}$ antennas watches $C$ frequency channels. In each channel an emitter appears
from time to time, stays at a fixed angle of arrival (AoA) for a while, then stops. The receiver must
**detect each emitter, estimate its AoA and SNR, and notice when it stops**, with as little delay as
possible.

Each channel runs a small state machine on blocks of $B$ samples:

- **Searching:** a cheap energy gate on each block; if it fires, the block's spatial covariance (a
  Gram matrix) and a scan over candidate directions, both on a shared systolic unit.
- **Tracking:** a cheap check that the energy, and if needed the power in the emitter's direction,
  is still there.

All $C$ channels deliver a block at the same instant, so the controller dispatches several jobs at
once. A search costs several times a tracking check, and how many channels are searching follows the
emitters and the gate's false alarms. So the work arrives in bursts, on hardware and memory the
channels share, and the **delay from an emitter's onset to its detection** depends on queueing and
contention. That makes it a test of design-space exploration with a calibrated simulator (pysim)
against RTL simulation alone.

## Pages

**The study**

| Page | What it covers |
|---|---|
| [The problem](problem.md) | The signal model, the emitters' on/off process, what is measured, and what can be designed. |
| [The algorithm](algo.md) | The per-channel search / track state machine, each stage's maths and cost, and its thresholds. |
| [The architecture](arch.md) | The capture and power detector, the ring of blocks, the hardware controller, and the pools of search and check units, with a diagram (the pool of buffers is on the results page). |
| [The workload](workload.md) | How a test drives the receiver; the study's workload is [the ray-traced site](workload.md#the-ray-traced-site): three sectors of a Denver scene traced with Sionna RT, emitters switched on and off with bursts and pulsing. |
| [Results: ring and pool](site_study.md) | The paper's two designs, one ring and one pool; the data, the per-block metric (miss plus false-alarm rate against the golden, and the delay until each block's answer is final), the front over 516 designs, the 10,000-block check, the pool's hold depth, the thresholds searched in pysim, and pysim against RTL. |
| [The timing](timing.md) | The cycle model of every block and where each number comes from, measured at RTL; the study's are in [the three-sector site](timing.md#the-three-sector-site-c--12-two-words-a-cycle). |

**Earlier study (C = 8)**: one sector, eight channels, the geometric workload, the ring only (models v1 to v3).

| Page | What it covers |
|---|---|
| [The parameters](param.md) | Every parameter with a proposed value and whether it is explored. |
| [First results](results.md) | The whole design in pysim at eleven design points: the timing loss is the channels' blind time while their jobs run; four proxies for the decision time, none of which predicts a missed emitter without pysim. |
| [The design-space benchmark](dse.md) | A test of design methods on a Pareto front over 432 designs, with a truth oracle standing in for RTL. |
| [The flow's cost and accuracy](flow_cost.md) | What each tool step provides and costs, and how accurate pysim is against the RTL, block by block and for the whole design. |
| [One optimizer, two arms](optimizer.md) | The same optimizer (TPE) searching the space at RTL and in pysim, on a clock of measured tool time. |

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
