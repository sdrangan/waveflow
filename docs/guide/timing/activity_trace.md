---
title: Activity from pysim and RTL
parent: Timing Analysis Tools
nav_order: 11
has_children: false
summary: "One activity format for both levels of a design. A pysim run records with one call (sim.record_activity) and annotates nothing; an RTL run is read off its traced waveform. Every lane is something the framework measures the same way at both levels -- an endpoint's transfers, a leaf kernel's firings (first input transfer to run_iter's return, or to ap_done), a declared timed phase's spans -- named by a unique instance path, so the two traces line up lane for lane and draw with ActivityDiagram."
---

# Activity from pysim and RTL

An [activity diagram](./activity.md) draws when each part of a design was busy. This page is about
where its lanes come from: an `ActivityTrace` (`waveflow.utils.activity`) holds the lanes of one
run, from pysim or from RTL, in one format, on one cycle axis.

## What a lane is

Every lane is defined by the framework, not by the model's author, so a pysim lane and an RTL lane
with the same path measure the same thing:

| kind | pysim | RTL |
|---|---|---|
| `transfer` (an endpoint) | the endpoint's transfer log: a span per message, its first beat to its last | the cycles its handshake fired, a span per run of consecutive beats |
| `firing` (a leaf kernel) | its own first input transfer to the moment `run_iter` returned | its first input handshake after the previous `ap_done`, to its `ap_done` |
| `phase` (a declared [timed phase](../timing_model/index.md)) | the phase's own records: each span between its two endpoint events | not yet read (the calibration flow joins the same two events) |

There is no way to log an arbitrary "busy" interval from a body. Such an interval exists only in
Python, has nothing at RTL to be checked against, and a figure that drew it beside measurements
would show a model's opinion as if it were one. A module that wants its compute drawn declares a
timed phase, whose spans are endpoint events and so are measurable at RTL; its records are drawn as
they are, with no second log.

A firing is one call of `run_iter`, the pysim stand-in for one firing of the `hls::task`. Both
levels apply one rule, `firing_windows`: a firing starts at its own first input transfer and ends
where it completes; a firing with no input of its own starts a cycle after the previous one. The
only difference is how each finds a firing's own transfers. RTL assigns a handshake to the next
`ap_done` after it, which is exact because a cycle always separates `ap_done` from the next read
(`BoundTrace.component_firings`). pysim knows which transfers each `run_iter` made, which it must
use: in pysim the next firing can read in the very instant the previous one returned.

## Names

A lane's path is the instance path of its module, from the root: `top.dev1.fft.firing`,
`top.dev1.fft.s_in` (an endpoint's name loses its module's `<name>_` prefix). A bare module name is
not unique -- two instances of one class under different parents share it -- but a path is, and two
lanes with one path are refused rather than written over one another. `trace.lane("fft.s_in")`
finds a lane by a unique suffix.

## Recording a pysim run

```python
from waveflow.utils.activity import ActivityTrace

sim = Simulation()
sim.record_activity()               # before the run; the model is not touched
... build the design, run it ...
tr = ActivityTrace.from_sim(sim)    # cycles of the kernels' clock (or pass clock_hz)
tr.save("results/run.activity.json")
```

Recording moves no event: a recorded run delivers every word when an unrecorded one does
(`tests/utils/test_activity.py` holds this). It turns on each endpoint's transfer log and each leaf
kernel's firing ends, on the objects built so far and on any built later.

One modelling difference shows in the transfer lanes: a sequential body's read of a burst that sat in
its buffer takes no time in pysim unless a declared phase starts at that read, while the RTL reads it
a word a cycle (`plans/pipelined_ops.md`, decision 6).

## Reading an RTL run

From a traced run ([Tracing a kernel run](./trace_steps.md)), name each lane with its pysim twin's
path:

```python
from waveflow.utils.trace import load_trace

bt = load_trace(manifest, vcd)
rtl = ActivityTrace.from_bound_trace(
    bt,
    transfers={"top.dut.s_in": ("port", "s_in", "TVALID", "TREADY"),
               "top.dut.data": ("chan", "data", "read")},
    firings={"top.dut.firing": "dut_task_U0"},
    clock_hz=250e6)
```

The sources are those of `ActivityDiagram.from_trace`. An RTL run starts after reset, so line it up
with `rtl.shifted(-offset)`.

## Drawing

`lanes_for` turns a trace into the `(label, event_cycles, colour)` lanes `ActivityDiagram` draws;
put a pysim lane above its RTL twin to see where the model and the hardware part:

```python
from waveflow.utils.timing import ActivityDiagram

lanes = (tr.lanes_for([("s_in (pysim)", "dut.s_in", "#4C78A8"),
                       ("firing (pysim)", "dut.firing", "#E45756")])
         + rtl.lanes_for([("s_in (RTL)", "dut.s_in", "#4C78A8"),
                          ("firing (RTL)", "dut.firing", "#E45756")]))
fig, ax, _ = ActivityDiagram(lanes).plot(mode="band", trange=(0, 400))
```

With no spec, `lanes_for()` draws every lane, labelled by path.

## The file

`save` writes JSON: `{"format": "waveflow-activity", "version": 1, "source", "clock_hz", "lanes"}`,
a lane being `{"path", "kind", "source", "spans": [[first, last], ...], "info": [...]}` with
inclusive spans in cycles and, per span, what the source knows about it (a transfer's `index`,
`nwords`, `stalled`; a phase's `features`, `predicted`, `actual`). `ActivityTrace.load` reads it
back.
