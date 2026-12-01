---
title: Emitter detection and AoA
parent: Examples
nav_order: 13.5
has_children: true
example_dir: examples/aoa_detect
summary: "Under construction. A multi-antenna receiver watches C channels for emitters that come and go. Each channel is in one of two modes: searching (an energy gate, then a spatial covariance and a scan over directions on a shared systolic unit) or tracking (a cheap check that the emitter is still there). Every channel's block arrives at the same instant, so the controller dispatches several jobs at once onto shared hardware, and the mix of expensive and cheap jobs follows the emitters. The result is a detection delay, which only a timed simulation gives. The problem is meant for exploring agentic design-space exploration with Waveflow."
---
# Emitter detection and AoA

**Status: under construction.** These pages state the problem, the algorithm, the architecture, the workload and the
parameters.
Sizes, formats and several policies are open, and nothing here is built.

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

| Page | What it covers |
|---|---|
| [The problem](problem.md) | The signal model, the emitters' on/off process, what is measured, and what can be designed. |
| [The algorithm](algo.md) | The per-channel search / track state machine, each stage's maths and cost, and its thresholds. |
| [The architecture](arch.md) | The capture and power detector, the ring of blocks in a dual-port BRAM, the hardware controller, and the pools of systolic and vector units, with a diagram. |
| [The workload](workload.md) | How a test drives the receiver: emitters placed on the ground in a sector with free-space path loss, switched on and off by a Gilbert–Elliott process with bursts, the samples and their truth log, and the scenarios. |
| [The parameters](param.md) | Every parameter with a proposed value and whether it is explored: algorithm, number formats, memory and queues, credits, units, policies, and the load they imply. |
| [The timing](timing.md) | The cycle model of every block for the timed simulation and where each number comes from (calibrated, measured elsewhere, analytic); the half-rate read port that shapes the design; the decision time with no contention. |
| [First results](results.md) | The whole design in pysim at eleven design points, scored against the truth: the timing loss is the channels' blind time while their jobs run, set by the search's length, the checks' queue and the ring's port; and four proxies for the decision time, none of which without pysim predicts a missed emitter. |
| [The design-space benchmark](dse.md) | A test of design methods on a Pareto front of loss, latency and cost over 432 designs, with a truth oracle standing in for RTL: how much of the front a per-block analyst, a pysim-guided designer and random RTL-only search find for what they spend. |
| [The flow's cost and accuracy](flow_cost.md) | What csynth, implementation, calibration, pysim and RTL simulation each provide and cost, per device and in total; how accurate pysim is against the RTL, block by block and for the whole design; and every design of the 16- and 32-antenna spaces as one point, resource level against delay and missed detections. |
| [The site study, ring and pool](site_study.md) | In progress: the three-sector ray-traced site at $C = 12$, the ring of slots and a pool of buffers, each with and without catch-up, scored per block (miss plus false-alarm rate against the golden; the delay until each block's answer is final). At full load the pool with catch-up holds the front's fast end, the ring with catch-up its lowest error, and no design without catch-up qualifies. |
| [One optimizer, two arms](optimizer.md) | The same black-box optimizer (TPE) searching the space once at RTL and once in pysim, on a clock of measured tool time: synthesis the same in both, short RTL traces misleading, and pysim of the whole space then five designs confirmed at RTL finding the optimum at every level from one sweep. |

## Code

In `examples/aoa_detect/`, so far the untimed half:

- `workload.py`: the synthetic workload (emitters, their on/off process, the quantized samples, the
  truth log) and the input-gain trade-off;
- `golden.py`: the bit-exact golden, a class whose fields are every programmable parameter;
- `score.py`: the accuracy metrics, result messages against the truth log;
- `schemas.py`: every message, as a `DataList`;
- `capture.py`: the capture and power detector in pysim, and a bench for it alone;
- `array.py`: the URA's steering vector and the sector element, shared by both.

Tests in `tests/examples/test_aoa_detect.py` and `tests/examples/test_aoa_capture.py`. The first sketch of the idea is `idea.md` in the same
folder.
