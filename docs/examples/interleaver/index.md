---
title: Composite kernel interleaver
parent: Reference examples
nav_order: 4
has_children: true
example_dir: examples/interleaver
summary: "A gather accelerator — Y[i] = X[P[i]], reordering one vector under an index vector. It builds on the data mover by adding the two things copying never needs: a real compute stage, and on-chip random access, holding X in block RAM so the index-driven reads are single-cycle. Same free-running composite flow, and this is where fitting a custom component's own timing model is taken up rather than inherited."
---
# Interleaver — a gather accelerator with a custom compute stage

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside, hover for its resources.

This example builds on [`mem_copy`](../memcpy/). Where the data mover copies a buffer unchanged,
`interleaver` computes a **gather** — `Y[i] = X[P[i]]`, reordering `X` under an index vector `P` — so it
adds the two things a pure data mover never needs: a real **compute** stage, and **on-chip random
access** (holding `X` in block RAM so the index-driven reads are single-cycle). It is the same
[concurrent free-running flow](../../guide/systems/flow.md): a composite of `ap_ctrl_none`
`hls::task`s, wired by internal streams and stream-of-blocks, driven by a command stream and reporting on
a done stream.

`mem_copy` reuses only pre-calibrated *infrastructure* and so calibrates nothing itself. The interleaver
is the counterpart: its `il_compute` gather is the design's **own** kernel, whose timing does not ship —
so this is the example where you **fit a custom component's timing**, the half of the
[calibration story](../../guide/calib/) `mem_copy` has none of. It still *reuses* the shipped
infrastructure — the `m_axi` bus law is loaded from the platform exactly as before — and layers its own
compute model on top.

## Learning Objectives

What this adds to [Free-running memory copy](../memcpy/index.md#learning-objectives), in the order the
pages teach it:

1. Give a compute stage **random access** to a buffer (`X[P[i]]`) with a
   [**stream of blocks**](../../guide/interface/primitive/sob.md), and overlap the next job's load with
   this job's compute.
2. Frame **two reads** (`P` and `X`) through one `MemRStream` with an **in-band descriptor**, which also
   paces the free-running pipeline (one job in flight, no deadlock) and returns a done timed at the
   commit.
3. Write a custom **compute** stage (`il_compute`) and declare its own loop timing model,
   `latency + ii·(n − 1)`.
4. Draw the six-stage pipeline from pysim on an [activity diagram](../../guide/timing/activity.md), and
   compare pysim's timing with the RTL's, measured from a trace.
5. **Fit** the compute stage's two parameters from a size sweep of RTL runs (the
   [direct fit](../../guide/calib/example.md)), and store the fit in the platform library so a build
   loads it with no re-fit.

## In this example

The pages build the design up from Python, parallel to [`mem_copy`](../memcpy/):

- [Module overview](./interleaver.md) — the gather, the six stages, the stream-of-blocks for random
  access, and the per-job token forwarding.
- [Python](./python.md) — building the design in Python: the descriptor split, the two-reads forwarding
  chain, the stream-of-blocks, the hand-written leaves, and the composite.
- [Testbench (Python)](./testbench.md) — the graph that surrounds the design and drives it in pysim, and
  the `Y = X[P]` golden check.
- [DUT codegen](./codegen_dut.md) — how the graph becomes the `ap_ctrl_none` `hls::task` top, and why every
  task body is hand-written.
- [The system](./system.md) — the testbench graph cut at the kernel, and the top, harness and scenario the system flow derives from it.
- [RTL simulation](./rtlsim.md) — running the harness in `xsim`: no deadlock, and bit-exact through real
  RTL.
- [The timing model](./timing_model.md) — declaring `il_compute`'s own loop model: where it plugs into the
  stage, the `latency + ii·(n − 1)` formula, and what the parameters mean.
- [Timing in the pysim](./pytiming.md) — what the loosely-timed pysim measures and the six-stage pipeline
  activity plot it produces (from the pysim → figure build DAG).
- [RTL timing and the comparison](./rtltiming.md) — the RTL cadence measured from a trace, the generated
  RTL-vs-pysim table, and the ≈0.7% agreement (including the reader residual the interleaver forced into
  existence).
- [Fitting the timing model](./timing_fit.md) — the capstone: measure `il_compute`'s per-firing cost from a
  full-pipeline XSI run (the span, gated on no stall), fit the two parameters, and ship the fit to the
  platform library — a recipe for fitting a custom stage of your own.
