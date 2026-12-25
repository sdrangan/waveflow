---
title: Interference covariance by Newtonized OMP
parent: Examples
nav_order: 1.5
has_children: true
example_dir: examples/cov_nomp
summary: "A 5G NR base station sector estimates, slot by slot, the spatial covariance of the uplink interference on the resources its scheduler left unused: a few directions and powers per unused RB, from its 16 x 16 sample covariance, by a non-coherent Newtonized OMP (grid detection by a GLRT, Newton refinement on the direction, cyclic feedback). The work depends on the data three ways -- jobs per slot, directions per job, Newton steps per direction -- and every slot has a 0.5 ms deadline. Workloads on ray-traced Denver (near line of sight) and Munich (rich multipath) scenes; scored by regret against the best K-path fit, at the time each estimate is used."
---
# Interference covariance by Newtonized OMP

A base station sector listens, in each 0.5 ms slot, to the uplink resources its own scheduler left unused.
What it hears there is interference: uplink transmissions of UEs in neighbouring cells, on the same carrier,
switching on and off with those cells' schedulers. From each unused RB the sector estimates the
interference's spatial covariance as a few directions and powers -- what interference-rejection combining and
interference-aware scheduling need in the following slots. The estimator is a non-coherent Newtonized OMP:
directions found on a coarse grid by a likelihood-ratio test, refined by Newton steps on the continuous
direction, and re-refined against each other.

**Why it is worth reading.** Its timing depends on the data three ways at once: how many subbands are
unused in a slot (65 to 167 RBs here), how many directions each holds (0 to 3, sometimes more), and how many
Newton steps each direction takes. Every slot has a deadline, and an estimate that is late is used stale.
That is the case Waveflow's timed simulation is for: what a design loses to queueing shows only over long
runs across environments and loads, far longer than RTL simulation can cover for every design worth
considering. For an agent, it is the reference for a numerical kernel with data-dependent iterations whose
steering vectors come from the CORDIC block.

## What you will learn

- Estimate a few directions and powers from a spatial covariance by a GLRT on a grid and Newton steps on the
  continuous direction, and see what each step is worth: the golden's regret against its iteration budget
  ([theory](theory.md), [metric](metric.md)).
- Build a job stream from a standard setting -- the NR uplink grid, neighbouring cells' schedulers, ray-traced
  scenes -- whose load varies slot by slot, with an exact truth per job ([workload](workload.md)).
- Score a design by regret at the time its estimates are used, so delay and quality are one number per
  environment and load ([metric](metric.md)).

## The bench and the reference design

`examples/cov_nomp/bench/` is the **bench**, the part every design is judged by and given in full: the
workload (`workload.py`, with every RB's raw covariance and truth each slot), the float golden of the
algorithm (`golden.py`), the ray-traced pools, and the downstream task's score (`scorer.py`). With the
[architecture](architecture.md) and [interfaces](interfaces.md), that is the specification.

The rest of `examples/cov_nomp/` is **our reference design** on that architecture: the host's policy
(`policy.py`), the device in pysim (`solver.py`, `ring_sweep.py`) and the checks. It sets the knobs' ranges
and a baseline score; a design built from the specification does not start from it.

## The pages

| page | answers |
|---|---|
| [theory](theory.md) | the model, the likelihood, the algorithm, its parameters and its work |
| [workload](workload.md) | the carrier, the interferers, the schedulers, the jobs and the scenes |
| [metric](metric.md) | regret against the best K-path fit, at the time of use; the scenario matrix |
| [architecture](architecture.md) | the device as proposed -- command ring, averaging, the solver ring, scoring, in-order retire -- its [sketch](sketch.html), the rate check, and what the study varies in the device and the host's policy |
| [interfaces](interfaces.md) | the command ring and doorbell, the command, the records in memory, the statuses and the notification |
| [pysim](pysim.md) | the solver ring as timed pysim: each model the golden's exactly, the timing a plan, swept over slots in flight and MACs a cycle |

## Run it

```bash
python -m examples.cov_nomp.bench.workload --slots=200 --scene=munich    # the job stream's statistics
python -m examples.cov_nomp.bench.golden --slots=60 --scene=denver       # the golden on it, its quality and work
python -m examples.cov_nomp.figures                                # the pages' figures and numbers
python -m examples.cov_nomp.bench.munich_pool                            # retrace the Munich pool (Sionna RT)
pytest tests/examples/test_cov_nomp_golden.py
```
