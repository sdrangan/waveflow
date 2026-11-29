---
title: One optimizer, two arms
parent: Emitter detection and AoA
nav_order: 10
summary: "The same black-box optimizer (Optuna's TPE, constrained) searches the 432 designs for the lowest p99 under a resource level and 1% loss, once measuring each design at RTL and once in pysim, on a simulated clock of measured tool time. Synthesis is the same 2.5 hours in both. RTL on the full trace finds the optimum in 83 to 100% of runs, in 5.5 to 8 hours a level; short RTL traces are cheaper and miss; pysim with TPE takes 3.2 hours but inherits the uncalibrated systolic unit's error. pysim of the whole space, then five designs confirmed at RTL, finds the optimum at every level in 3.4 to 3.8 hours, one sweep for all levels."
---

# One optimizer, two arms

**Status: first results, replayed.** The metrics come from the cached sweeps (v2), with RTL stood in for by
pysim with biases; the clock is the measured tool time of each step. `examples/aoa_detect/dse/replay.py`.

## The experiment

Both arms start with **nothing synthesized or calibrated**, and run **the same optimizer**: Optuna's TPE
(`TPESampler`, multivariate, constrained), minimizing p99 subject to a **resource level** $\le L$ (the
largest fraction of any resource type) and **at most 1% of the golden's detections missed**. It runs one
study per level, at levels $L$ of 40%, 50% and 100%. There are 30 seeds per arm and level, and 150 trials
per study.

Each trial is one design:

1. **Synthesis**: csynth and implementation of every block configuration the design needs that has not
   been built yet. A configuration is a capture variant, an engine size, the vector unit, a controller,
   a stream block or a crossbar. Both arms pay this, and it gives the design's resources.
2. **If the design does not fit under $L$**, the trial stops. The optimizer is told the trial is
   infeasible, and nothing is simulated.
3. **Otherwise, the design is measured**, which differs per arm:
   - **RTL**: the design's DUT top csynth, its system top, elaboration and xsim of the trace;
   - **pysim**: the calibration of each block configuration not yet calibrated (once), then pysim's
     seconds.

Each arm's optimizer sees its own measurements.

**An arm that explores with a model or a short trace ends with an RTL confirmation:**
- its five best designs, by its own measurements, are run at RTL on the full trace;
- designs it measured alike count once;
- the best of the five that meets both constraints at RTL is its pick.

The confirmations are charged.

**The clock.** Every step is charged its measured seconds (Vitis HLS / Vivado / xsim 2025.1, 8 cores; the
lab's `calib_cost.json`, Part E, [the flow's cost](flow_cost.md)). Steps run serially:

| Step | Seconds | Arm |
|---|---|---|
| csynth: capture variant / engine 8 × 8 / 16 × 16 / vector unit / controller | 22 / 68 / 511 / 36 / 18 | both |
| Implementation, a block / the crossbar with the ring's adaptor | 150 / 180 | both |
| Calibration: capture / engine 8 × 8 / 16 × 16 / vector unit / controller | 40 / 109 / 363 / 160 / 9 | pysim |
| A design at RTL: DUT csynth + system top + elaboration | 37 + 27 + 16 | RTL, confirmations |
| xsim, 200 blocks, 2 to 8 units | 44 to 70 | RTL, confirmations |
| pysim, 500 blocks | about 4.6 (measured per design) | pysim |

**The score** is the pick's true p99 over the best true p99 at the level, among the designs that meet
both constraints.

**The arms:**

| Arm | Explores with | Then |
|---|---|---|
| RTL, 500 blocks | TPE, RTL of the full trace | -- |
| RTL, 200 / 100 / 50 blocks | TPE, RTL of the trace's first $N$ blocks | confirms five |
| pysim, TPE | TPE, pysim of the full trace | confirms five |
| **pysim, the whole space** | no optimizer: every block configuration built and calibrated, every design that fits simulated | confirms five |
| RTL, random | random designs, RTL of the full trace | -- |

## The RTL stand-in

RTL is pysim with biases (`oracle.py`). There are two stand-ins:

| Stand-in | Biased |
|---|---|
| `truth` (v2) | every block: the systolic unit 15% slower and at 8 lanes, the vector unit's tail +40%, the controller +2 cycles a message, the crossbar at 512 bits |
| `truth_meas` | only what no RTL run has measured: **the systolic unit** (15% slower, 8 lanes) |

The two give the same conclusions to within a few percent. The gap between pysim and the stand-in is the
systolic unit's.

## Results (`truth_meas`)

![Share of runs that would pick a design within 5% of the best, against tool hours, for each arm at three resource levels](images/replay_truth_meas.png)

*The share of 30 runs that, stopped at that time and confirmed, would pick a design within 5% of the best
at RTL. The dot is each arm's median end. The table is below.*

| Arm | Level | Hours | Synthesis | Simulation, calibration, confirmation | Optimum found | Failed pick |
|---|---|---|---|---|---|---|
| RTL, 500 blocks | 40 / 50 / 100% | 5.8 / 5.5 / 8.2 | 2.5 | 3.3 / 3.1 / 5.7 | 83 / 93 / 100% | 13 / 0 / 0% |
| RTL, 200 blocks | | 4.9 / 4.7 / 6.5 | 2.5 | 2.4 / 2.2 / 4.0 | 20 / 80 / 7% | 73 / 17 / 0% |
| RTL, 100 blocks | | 4.5 / 4.4 / 5.6 | 2.5 | 2.1 / 2.0 / 3.1 | 10 / 53 / 0% | 87 / 40 / 0% |
| RTL, 50 blocks | | 4.3 / 4.2 / 5.3 | 2.5 | 1.9 / 1.8 / 2.8 | 23 / 50 / 0% | 73 / 40 / 0% |
| pysim, TPE | | 3.2 / 3.2 / 3.4 | 2.5 | 0.7 / 0.7 / 0.9 | 60 / 83 / 47% | 17 / 0 / 0% |
| **pysim, the whole space** | | **3.4 / 3.4 / 3.8** | 2.5 | 0.9 / 0.9 / 1.3 | **100 / 100 / 100%** | 0 |
| RTL, random | | 5.8 / 6.1 / 9.7 | 2.5 | 3.3 / 3.6 / 7.2 | 43 / 23 / 23% | 33 / 20 / 0% |

1. **Synthesis is the floor, and both arms pay it.** All 54 block configurations are built in every arm
   within about 50 trials: 2.5 hours, two-thirds of it the capture's 24 variants and the 16 × 16
   engine. Under this protocol, the most a model can save is the simulation.
2. **RTL on the full trace is reliable and slow**: 3 to 6 hours of simulation on top of synthesis, for
   each level separately.
3. **Short RTL traces are cheaper and mislead**: the losses of 50 to 200 blocks rank catch-up-off designs
   as lossless that miss 1.2 to 4% on the full trace. The shortlist often holds no design that passes.
4. **pysim with TPE is the fastest arm, and inherits the model's error.** pysim ranks designs by the
   systolic unit's analytic time, and the stand-in's unit is 15% slower and at 8 lanes. Near the 1% line
   that flips which designs pass: at 100%, pysim's top three pass in pysim and miss 1.2 to 2.2% at RTL,
   and the optimum is its fifth. TPE never measures the designs that would correct it.
5. **pysim of the whole space wins on both axes.** Once each block is calibrated, simulating every
   design costs 0.3 to 0.6 hours. The confirmation then picks the optimum at every level, because the
   shortlist is drawn from the whole space, not from what an optimizer happened to visit. **One sweep
   answers every level**: 3.8 hours for the front, against 5.5 to 8 hours a level for RTL with TPE.

## What this does and does not show

- **It is about cost, with the search held fixed.** The same optimizer and the same seeds run in both
  arms; only what a measurement costs, and how exact it is, differs.
- **The stand-in's error is a hypothesis.** It is the systolic unit, which the lab is measuring now
  (`plans/systolic_engine_fed.md`). Once it is calibrated, pysim's ranking should follow RTL as closely as
  the whole DUT already does (0.2% of p99, [the flow's cost](flow_cost.md)). The pysim-with-TPE arm's
  misses should then fall to the shortlist's few, and the replay will be rerun on a table measured at RTL.
- **The clock is serial.** Synthesis and RTL runs parallelize across machines; pysim sweeps across cores.
  The proportions hold, the hours do not.
- **The shortlist of five is a choice.** A longer one costs more RTL time and catches more of a model's
  misranking.

Rerun:

```bash
pip install -e ".[dse]"
python -m examples.aoa_detect.dse.replay --rtl truth_meas
```
