---
name: waveflow-timeline
description: Show what a Waveflow design did over time -- record a pysim run's activity (sim.record_activity, ActivityTrace.from_sim) with no annotation of the model, read the same lanes off an RTL waveform (add_activity_step on a system's traced XSI run, rtl_xfers for one kernel under cosim, load_trace by hand), put the pysim and RTL lanes side by side by instance path, and draw them -- activity diagrams for the whole run (ActivityDiagram, bands or beats, a FIFO occupancy panel), waveforms for a few dozen cycles (TimingDiagram), or an interactive HTML timeline to zoom, pan and hover (write_timeline, waveflow timeline). Use whenever someone asks to see, plot, draw or compare the timing or activity of a run, a timing or waveform diagram, a VCD, when each stage was busy, where a pipeline stalls, or why pysim and RTL disagree in time.
---

# Waveflow timelines: what a run did, cycle by cycle

Two views, two sources, one format between them:

| question | view | span | API |
|---|---|---|---|
| when was each stage busy, how do stages overlap, where did a FIFO fill | **activity** | hundreds to thousands of cycles | `ActivityDiagram` (`mode="band"`, or `"beat"` zoomed) |
| what value did each signal hold | **waveform** | 10 to 50 cycles | `TimingDiagram` |

The lanes of an activity view come from a pysim run or an RTL run, as an `ActivityTrace`
(`waveflow.utils.activity`). **Read first:** `timing/activity_trace.md` (the lanes and the format),
then `timing/activity.md` (drawing) -- with `waveflow_get_doc` (MCP) or the checkout.

## The rule: lanes are the framework's, never the author's

Every lane is something measured the same way at both levels, so a pysim lane and an RTL lane with one
path can be compared:

- **transfer** -- an endpoint's messages (pysim: its transfer log; RTL: its handshakes);
- **firing** -- a leaf kernel's firings: one `run_iter` call, from its own first input transfer to its
  return; at RTL, the first input handshake after the previous `ap_done`, to its `ap_done`
  (`firing_windows` is the one rule);
- **phase** -- a declared `TimedPhase`'s spans, from the phase's own records.

**Do not add a "busy" log, a print with timestamps, or a counter to a body to get a lane.** An interval
only Python defines has nothing at RTL to check it against. If the user wants a compute stage drawn,
the answer is a timed phase (its spans are endpoint events): load `waveflow-performance` for that.

## pysim: one call, nothing annotated

```python
from waveflow.utils.activity import ActivityTrace

sim.record_activity()                  # before the run, after or before building the design
...                                    # run as usual (run_sim, or env.run)
tr = ActivityTrace.from_sim(sim)       # cycles of the kernels' clock; pass clock_hz if they differ
tr.save("results/run.activity.json")
print(tr.paths)                        # 'top.dev.fft.firing', 'top.dev.fft.s_in', ...
```

Recording moves no event. Paths are instance paths from the root (`module_path`), so two instances of
a class differ by their parents; two lanes with one path are refused -- give the instances distinct
names under their parent. `tr.lane("fft.s_in")` finds a lane by a unique suffix.

## RTL: the same lanes, named from the design

- **A system** (`HwSystem` on a build DAG): trace its XSI run and add the activity step -- nothing named
  by hand:

  ```python
  from waveflow.build.activity_steps import add_activity_step

  xsi = add_system_steps(dag, sysm, work_dir=WORK_DIR, top=TOP, trace=True)
  add_activity_step(dag, xsi)        # python <build>.py --through activity
  ```

  It writes `activity_pysim.json`, `activity_rtl.json` and `activity.svg` (pysim above RTL) to the
  system's work directory. Needs Vivado for the traced run; say so if it is absent rather than
  inventing a trace.
- **One host-launched kernel under cosim** (`xsim_vcd`, `timing/vcd.md`): its stream ports, framed as
  pysim logged them --

  ```python
  from waveflow.calib.phases import rtl_xfers, stream_ports

  beats = {}
  rows = rtl_xfers(vcd, kernel, scope, ports=stream_ports(kernel), beats=beats)
  rtl = ActivityTrace.from_rtl_rows([kernel], rows, clock_hz=tr.clock_hz, beats=beats).aligned_to(tr)
  ```

  (`examples/snippets/timing/activity_overlay.py` is this on a committed waveform, no toolchain.)
- **By hand**, from a bound manifest (`load_trace`, the trace steps of `timing/trace_steps.md`):
  `ActivityTrace.from_bound_trace(bt, transfers={path: source}, firings={path: task_inst})`.

Before trusting a number read `timing/trace_pitfalls.md`: the sampling phase, `ap_done` (not the last
output beat) as a firing's end, occupancy counters (not the write enable) for a full FIFO.

## Drawing

```python
from waveflow.utils.timing import ActivityDiagram

from waveflow.utils.activity import pair_lanes

lanes = pair_lanes(tr, rtl, [("s_in", "dut.s_in", C_IN), ("firing", "dut.firing", C_K)])
fig, ax, _ = ActivityDiagram(lanes).plot(mode="band", trange=(0, 400), title="...")
```

- **One colour per stage**, the same in every figure (`timing/activity.md`, *Choosing colours*);
  `pair_lanes` gives a pysim lane and its RTL twin one colour and labels which is which.
- **Band** for the whole run, **beat** (`mode="beat"`, a narrow `trange`) for one job.
- A FIFO's occupancy is RTL-only: `ActivityDiagram.occupancy_from_trace(bt, channel)` then
  `set_occupancy(level, cap, colour)`.
- **Interactive** (to explore, teach, or hand the user something to zoom and hover):
  `write_timeline([tr, rtl], "run.html")` from `waveflow.viz.timeline`, or
  `waveflow timeline a.json b.json -o run.html` / the `waveflow_timeline` MCP tool on saved traces; the
  `activity` step writes `activity.html`. One offline page; in a claude.ai chat publish it as an artifact.
  Matplotlib remains the choice for a figure committed to the docs.
- **Waveforms** (a handful of signals, values visible): `VcdParser(...).get_td_signals()` into a
  `TimingDiagram`, or `SigTimingInfo` / `ClkSig` built by hand for teaching (`timing/timing.md`).
- A figure committed to the docs: render to SVG with `matplotlib.use("svg")` and a fixed
  `rcParams["svg.hashsalt"]`, so it diffs only when the figure changed (the `*_figures.py` scripts of
  `examples/mem_copy` and `examples/fft_corr`).

## A plan's run (before RTL)

A timed pysim made to size a design (`waveflow-performance`, *Timed before RTL*) is drawn the same way,
from its harness: `sysm = harness(Mod(..., knob=p), workload=kind)`, `sysm.sim.record_activity()`,
`sysm.run()`, `ActivityTrace.from_sim(sysm.sim)`. Put "timing: a plan" in every title. Read the
sweep's numbers from the lanes (`tr.lane("fir.m_out").spans`: when the result left, against when its
input arrived), never from a counter added to a body. The worked case is `chest_kr`
(`examples/chest_kr/index.md`, `timeline.py`).

## Reading a comparison

When the pysim and RTL lanes part, the gap names something unmodelled, and that is the finding -- report
it, do not tune pysim to hide it. Known, expected differences: a buffered burst a sequential body reads
takes no time in pysim unless a declared phase starts at that read (the RTL reads it a word a cycle);
an RTL lane draws each word where it moved (its beats), a pysim transfer a word a cycle; a cosim
testbench leaves idle cycles a pysim driver does not; an RTL kernel may take the first words of the
next message early and hold the rest (poly's second header, `timing/activity_trace.md`). A firing that is
longer at RTL with the same transfers is the body's own cost: that is what a timed phase models.
