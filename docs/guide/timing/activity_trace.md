---
title: Activity from pysim and RTL
parent: Timing Analysis Tools
nav_order: 11
has_children: false
summary: "One activity format for both levels of a design. A pysim run records with one call (sim.record_activity) and annotates nothing; an RTL run is read off its traced waveform into the same lanes, named from the kernel's own structure (add_activity_step on a system's build DAG, or rtl_xfers for one kernel). Every lane is something the framework measures the same way at both levels -- an endpoint's transfers, a leaf kernel's firings (first input transfer to run_iter's return, or to ap_done), a declared timed phase's spans -- named by a unique instance path, so the two traces line up lane for lane and draw with ActivityDiagram."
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
| `phase` (a declared [timed phase](../timing_model/index.md)) | the phase's own records: each span between its two endpoint events | the same two events, pysim naming which transfers they are and the RTL timing them -- the join calibration fits on |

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

An RTL lane is named by its pysim twin's path and read the way calibration reads a timed phase
(`waveflow.calib.phases`): each endpoint's transfers off the waveform, framed into the messages pysim
logged on it, as rows `(index, first, last, nwords, stalled)`, with the cycle of every word. Framing
by pysim's word counts is legal for the reason calibration is: the two runs carried the same words
(the system flow compares them first). Where the totals differ, the lane is drawn from its beats and
not joined.

**A system on its build DAG** -- nothing named by hand. After a traced XSI run:

```python
from waveflow.build.activity_steps import add_activity_step

xsi = add_system_steps(dag, sysm, work_dir=WORK_DIR, top=TOP, trace=True)
add_activity_step(dag, xsi)          # --through activity
```

The step (`ActivityStep`, named `<prefix>activity`) runs the system in pysim with activity recorded, reads every task of every kernel from
the waveform -- each task endpoint from the internal channel or boundary port codegen wired it to,
each task's firings, each declared phase -- and writes `activity_pysim.json`, `activity_rtl.json`
and `activity.svg` (each pysim lane above its RTL twin) to the system's work directory.

**One kernel under cosim**, its stream ports:

```python
from waveflow.calib.phases import rtl_xfers, stream_ports

beats = {}
rows = rtl_xfers(vcd, kernel, "apatb_poly_top.AESL_inst_poly", ports=stream_ports(kernel), beats=beats)
rtl = ActivityTrace.from_rtl_rows([kernel], rows, clock_hz=pysim.clock_hz, beats=beats)
rtl = rtl.aligned_to(pysim)          # RTL starts after reset: line up on the first input transfer
```

**By hand**, from a bound trace manifest, naming each lane:
`ActivityTrace.from_bound_trace(bt, transfers={path: source}, firings={path: task_inst})`, the sources
those of `ActivityDiagram.from_trace`.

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

With no spec, `lanes_for()` draws every lane, labelled by path.  `pair_lanes(pysim, rtl, spec)` interleaves the two
traces, a colour per pair.

The polynomial accelerator of `examples/stream_inband`, its pysim run beside its committed cosim
waveform (`python examples/snippets/timing/activity_overlay.py`):

![poly: pysim above RTL](../_static/timing/activity_overlay.png)

The phases agree to the cycle (the header's response 4 cycles after it, the first result 34 after
the first sample). The input does not: the cosim testbench leaves idle cycles between words, which
pysim's driver does not, and at RTL the kernel takes the first two words of the second header as soon
as the first command's samples are in, then holds the rest until it is ready -- 34 cycles for six
words. pysim's sequential body reads the whole header when it asks for it. The RTL lane draws each
word where it moved (its beats); a pysim transfer is a word a cycle.

### Interactive: a page to zoom and hover

For exploring rather than for a committed figure, draw the traces as one self-contained HTML page
(no network, no library; `waveflow/viz/timeline.py`):

```python
from waveflow.viz.timeline import write_timeline

write_timeline([tr, rtl], "poly_timeline.html", title="poly")
```

or, from saved files, `waveflow timeline run_pysim.json run_rtl.json -o run.html` (the MCP tool
`waveflow_timeline` does the same). The system flow's `activity` step writes `activity.html` beside
the JSON. In the page each pysim lane sits above its RTL twin in one colour. The wheel zooms around
the pointer, dragging pans, *Fit* (or `0`) shows the whole run; the drawing follows the zoom -- a bar
per message, then a tick per word, then each message as a labelled box. Hovering a span gives its card:
the message's cycles and words, whether it stalled, a phase's features and its predicted, pysim and
RTL durations, and the twin's same occurrence ("starts 3 cycles earlier, length the same").
Shift-drag measures cycles. Lanes filter by name, kind and source.

## The file

`save` writes JSON: `{"format": "waveflow-activity", "version": 1, "source", "clock_hz", "lanes"}`,
a lane being `{"path", "kind", "source", "spans": [[first, last], ...], "info": [...], "beats": [...]}`
with inclusive spans in cycles; per span, what the source knows about it (a transfer's `index`,
`nwords`, `stalled`; a phase's `features`, `predicted`, `pysim` and `actual` durations); and, where
the source saw them, the cycle of every word. `ActivityTrace.load` reads it
back.
