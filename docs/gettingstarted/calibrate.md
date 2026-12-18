---
title: Calibration
parent: Get started
grand_parent: Waveflow
nav_order: 8
summary: "Step 8 of the Get started conversation: the timed model's assumed numbers replaced by measured ones. Each kernel was timed alone at RTL on a calibration workload and its delays fitted and filed; pysim loads them. From the last pilot to the estimate's last word: 108,124 cycles with the assumptions, 108,120 calibrated, 108,122 at RTL, the 3 cycles explained. The pysim and RTL timelines side by side, interactive. For this fixed-rate design one RTL run would have answered alone; calibration pays when the timing depends on the data."
---

# Calibration

The [timed model](pysim.md) ran on assumed numbers. Calibration replaces them with numbers measured from
the RTL, so the model's timing can be trusted beyond the runs that measured it.

## The prompt

It was part of the [plan](https://github.com/sdrangan/waveflow/blob/main/plans/chest_kr_rtl.md) the lab
machine followed, steps 5 and 6:

> [...] replace `SEEDS` with the fitted values from the records [...], rerun `timeline.py`, and check the latency
> against the RTL. [...] pysim and RTL lanes side by side for one slot.

## What came back

**Each kernel was timed alone at RTL**, in its own harness, on a calibration workload built so that every
input is, in some slot, the one that arrives last: a delay that never binds cannot be measured. Each
stage's delays were fitted and filed as a record under the kernel's identity
([`calib/`](https://github.com/sdrangan/waveflow/tree/main/examples/chest_kr/calib)), and the timed model now
loads them. An assumed number is kept only as the fallback for a configuration with no record (a P other
than 8).

| delay | assumed | measured |
|---|---|---|
| `rx`: a pilot's word in to its least squares out | 2 | 1 (4 before least squares lost its multipliers, [The RTL](rtl.md)) |
| `rx`: a data word in to out | 2 | 0 |
| `fir`: the last pilot in to the estimate's first word | 49 | 45 |
| `fir`: the estimate, first word to last | 108,075 | 108,075 |
| `fir`: the last pilot to the response; the estimate's last word to the status | 2, 2 | 1, 1 |

**The latency, from the last pilot to the estimate's last word:**

| | cycles |
|---|---|
| timed model, assumed numbers | 108,124 |
| timed model, calibrated | 108,120 |
| **RTL** | **108,122** |

The calibrated model is 3 cycles early, every slot, out of 108,000. Each of the 3 is hardware that a model's
link does not carry: a register slice on `rx`'s input, one on the filter's output, and the FIFO on the pilot
link between them.

## The two runs, side by side

Each pysim lane above its RTL twin, for the `test` scenario: the symbols in, the data out, the pilots
between the stages, the table, the estimate and the status. Live below: scroll to zoom, drag to pan, hover a
span for its times.

<iframe src="../examples/chest_kr/timeline_rtl.html" title="pysim and RTL, each lane above its twin" width="100%" height="600" loading="lazy" style="border: 1px solid #d0d7de; border-radius: 6px;"></iframe>

[Open it full screen](../examples/chest_kr/timeline_rtl.html). The RTL lanes are read from the RTL
simulation's waveform, the pysim lanes from the model's own record of the run; neither needed a counter
added to the design.

## What to notice

- **The assumptions were close, and now they are not assumptions.** The plan's latency was 4 cycles off in
  108,000. What changed is that every number in the model now has a source.
- **A residual is explained, not absorbed.** The 3 cycles are named hardware, not a constant added to make
  the model match.
- **For this design, one RTL run would have answered.** The latency is a formula, and the RTL confirms it.
  Calibration pays when the timing depends on the data: then the calibrated model answers in seconds what
  the RTL takes most of an hour to simulate, for every design you want to try
  ([Overview](../overview/)).

**Next:** [what next](next.md).
