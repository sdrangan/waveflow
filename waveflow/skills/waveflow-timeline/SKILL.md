---
name: waveflow-timeline
description: Show what a Waveflow design did over time -- record a pysim run's activity (sim.record_activity, ActivityTrace.from_sim) with no annotation of the model, capture an RTL waveform (the trace steps for a free-running kernel, xsim_vcd for cosim) and read it (load_trace, BoundTrace), put the pysim and RTL lanes side by side by instance path, and draw them -- activity diagrams for the whole run (ActivityDiagram, bands or beats, a FIFO occupancy panel), waveforms for a few dozen cycles (TimingDiagram). Use whenever someone asks to see, plot, draw or compare the timing or activity of a run, a timing or waveform diagram, a VCD, when each stage was busy, where a pipeline stalls, or why pysim and RTL disagree in time.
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

## RTL: capture the waveform, then read the same lanes

1. **Capture a VCD.** A free-running (`hls::task`) top: the four trace steps on its build DAG,
   `python <example>_build.py --through extract_bursts` (`timing/trace_steps.md`). A host-launched
   (`ap_ctrl_hs`) kernel under cosim: `xsim_vcd` (`timing/vcd.md`). Both need Vivado; say so if it is
   absent rather than inventing a trace.
2. **Bind it:** `bt = load_trace(manifest, vcd)` (`waveflow.utils.trace`), then read lanes named as their
   pysim twins:

   ```python
   rtl = ActivityTrace.from_bound_trace(
       bt, transfers={"top.dut.s_in": ("port", "s_in", "TVALID", "TREADY"),
                      "top.dut.data": ("chan", "data", "read")},
       firings={"top.dut.firing": "dut_task_U0"}, clock_hz=250e6)
   rtl = rtl.shifted(-reset_cycles)      # RTL starts after reset; pysim at 0
   ```
3. Read `timing/trace_pitfalls.md` before trusting a number: the sampling phase, `ap_done` (not the
   last output beat) as a firing's end, and occupancy counters (not the write enable) for a full FIFO.

## Drawing

```python
from waveflow.utils.timing import ActivityDiagram

lanes = (tr.lanes_for([("s_in pysim", "dut.s_in", C_IN), ("fire pysim", "dut.firing", C_K)])
         + rtl.lanes_for([("s_in RTL", "dut.s_in", C_IN), ("fire RTL", "dut.firing", C_K)]))
fig, ax, _ = ActivityDiagram(lanes).plot(mode="band", trange=(0, 400), title="...")
```

- **One colour per stage**, the same in every figure (`timing/activity.md`, *Choosing colours*); pysim
  and RTL lanes of one stage share it, and the label says which is which.
- **Band** for the whole run, **beat** (`mode="beat"`, a narrow `trange`) for one job.
- A FIFO's occupancy is RTL-only: `ActivityDiagram.occupancy_from_trace(bt, channel)` then
  `set_occupancy(level, cap, colour)`.
- **Waveforms** (a handful of signals, values visible): `VcdParser(...).get_td_signals()` into a
  `TimingDiagram`, or `SigTimingInfo` / `ClkSig` built by hand for teaching (`timing/timing.md`).
- A figure committed to the docs: render to SVG with `matplotlib.use("svg")` and a fixed
  `rcParams["svg.hashsalt"]`, so it diffs only when the figure changed (the `*_figures.py` scripts of
  `examples/mem_copy` and `examples/fft_corr`).

## Reading a comparison

When the pysim and RTL lanes part, the gap names something unmodelled, and that is the finding -- report
it, do not tune pysim to hide it. Known, expected differences: a buffered burst a sequential body reads
takes no time in pysim unless a declared phase starts at that read (the RTL reads it a word a cycle);
an RTL transfer lane splits a message wherever it stalled, a pysim one does not. A firing that is
longer at RTL with the same transfers is the body's own cost: that is what a timed phase models.
