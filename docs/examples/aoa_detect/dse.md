---
title: The design-space benchmark
parent: Emitter detection and AoA
nav_order: 8
summary: "A test of design methods that no single discovery wins: find the Pareto front of detection loss, decision latency and cost (the tightest resource on the xczu48dr) over 432 designs of seven parameters, with a budget of RTL-equivalent evaluations. RTL is stood in for by a truth oracle: pysim with the errors pysim is expected to make, including one it cannot see. Three methods are scored by the fraction of the true front's hypervolume they find for what they spend: a per-block analyst, a pysim-guided designer, and random RTL-only search."
---

# The design-space benchmark

**Status: under construction.** The method is fixed; the results come from the sweeps
(`examples/aoa_detect/dse/`).

## Why a front, not a point

[The first results](results.md) found one design that loses nothing. A test built on that is fragile:
whichever method finds the ring's bank width first wins, and once found, the rest matters little. A
real design is chosen against **cost**, and with cost the answer is not one point but a **Pareto front**
-- the designs no other beats on every objective at once -- and every parameter moves along it.

## The problem

**Seven parameters**, 432 designs (`dse/space.py`):

| Parameter | Values |
|---|---|
| The ring's banks | 1 of 512 bits, 4 of 128 |
| The systolic array's side $A$ | 8, 16 |
| Systolic units | 1, 2, 4 |
| Vector units | 1, 2, 4 |
| Ring slots $R$ | 4, 8, 16 |
| Notification credits | 4, 16 |
| Catch-up | off, on |

**Three objectives**, all minimized:

- **loss**: the fraction of the emitters the fixed-point golden detects that the system misses;
- **p99**: a search's decision time, 99th percentile, from its block's arrival;
- **util**: the utilization of the tightest resource on the xczu48dr, the largest of the fractions of
  its 4,272 DSPs, 80 URAM blocks and 425,280 LUTs. A design above 1 does not fit (24 of the 432).

**What costs what** (`resources()`; each number's source in `dse/space.py`):

- the systolic arrays' DSPs: 4 a complex multiply-accumulate. Two 16 × 16 arrays are 48% of the part;
- the ring's URAM: 32 blocks at $R = 8$, 64 at 16;
- the crossbar's LUTs, **measured** at 1,368 with 128-bit readers and 4,524 at 512 bits (4 masters).

On this part, then, the 512-bit bus is cheap (1% of the LUTs) and the DSPs and the ring's depth are
what bind: the cost axis moves with the array, the pools and $R$.

**The workload**: 500 blocks (4.2 ms) of the timing workload, seed 1, with its pulsing episodes. One
workload for now; others follow.

## The truth oracle: a stand-in for RTL

An RTL simulation of a 500-block trace is about a million cycles of the whole design, minutes to hours
in xsim, so the 432 designs cannot each be run at RTL. The benchmark stands in for it with a **truth
oracle**: the same pysim system with the **errors pysim is expected to make** (`dse/oracle.py`,
`TRUTH`). If it were pysim with random noise, pysim would be right by construction and the test would
prove nothing. So truth differs from the designer's pysim in kind as well as in size:

- **Biases per block type** on the analytic numbers: the systolic compute 15% slower, the vector unit's
  tail 40% longer, the controller 6 cycles a message instead of 4, the capture's end of block 32 cycles
  instead of 16.
- **A hidden effect the designer's model lacks**: `SystolicEngine` is characterized only up to 8 lanes,
  so truth runs a 16 × 16 array at 8 lanes, with its scan's tiles draining in 32 cycles rather than 16
  ([the proposal](../../../plans/aoa_search_engine.md)).
- **The crossbar at 512 bits**, measured only at 128: in truth 2 cycles more a request, 1 more a beat.

They are hypotheses, sized to what is known (pysim's reads within 0.3% of RTL; the units' compute not
yet measured). `plans/aoa_devices_rtl.md` measures each block and the whole design at RTL; the values
are then replaced by what was measured.

**What an evaluation costs.** A truth evaluation stands for an RTL simulation of the trace,
$500 \times 2{,}083$ cycles at an assumed 5,000 cycles a second of xsim: about 3.5 minutes. A pysim
evaluation costs its wall time, about 4 seconds. Both are to be replaced by measured numbers.

## The methods

Each proposes designs in its order of preference; each proposal is a truth evaluation
(`dse/bench.py`).

- **proxy**: the per-block analyst. From the golden's job rates and the per-block times it predicts,
  for each design, whether every pool and the ring's port stay under 100% busy; if so it predicts no
  loss and a decision time of a search alone, and proposes those designs by predicted latency, then cost.
  It sees no reason for catch-up, a deeper ring or more credits, so it takes the cheapest.
- **pysim**: sweeps the 408 designs that fit in the designer's pysim (its cost: the sweep's wall
  time), then proposes its own Pareto front, spread out by hypervolume contribution, then the next
  fronts.
- **random**: designs that fit, in random order (the mean of 50 orders): an RTL-only flow without a
  model.

**The score** after $k$ truth evaluations: the hypervolume of the Pareto front among the truth results
the method has, over the hypervolume of the true front (all 408 designs in truth), with the reference
point (loss 0.5, p99 30,000 cycles, util 1). 1 is the whole front found.

## Results

To come from `python -m examples.aoa_detect.dse.bench` once both sweeps are in.
