---
title: Timing Analysis Tools
parent: Reference
nav_order: 11
has_children: true
summary: "Getting time back out of a run. Two complementary views, each buildable by hand or from a trace — timing diagrams (waveforms, a value box per transition, for a 10 to 50 cycle zoom) and activity diagrams (activity bands plus an optional occupancy panel, for the whole run and stage overlap) — plus the build steps that dump a VCD of a free-running kernel's internal channels and bind its signals by exact name, protocol analysis for AXI-Lite, AXI-Stream and AXI-MM, and the three subtle ways such a measurement goes silently wrong."
---

# Waveflow Timing Analysis Tools

Waveflow provides some basic package for python processing of timing diagrams relevant for hardware workflows:

- Creating timing and plotting timing diagrams in matplotlib
- Running Xilinx RTL simulations to produce VCD outputs
- Extracting information from timing diagrams
- Python-based analysis for AXI protocols including AXI-Lite, AXI-Streaming, and AXI memory-mapped

The `waveflow.utils.timing` module renders two complementary views, each of which can be built by
hand or from a trace: [Timing Diagrams](./timing.md) (waveforms — value boxes per transition, for a
~10–50 cycle zoom) and [Activity Diagrams](./activity.md) (activity bands + an optional occupancy
panel, for the whole-run and stage-overlap view).
[Activity from pysim and RTL](./activity_trace.md) records those lanes from a pysim run with one
call, reads the same lanes off an RTL run, and lines the two up by instance path.

For a free-running (`ap_ctrl_none`) `hls::task` kernel, [Tracing a kernel run](./trace_steps.md)
covers the four build steps that dump a VCD of its internal channels and bind the signals by exact
name; [Trace pitfalls](./trace_pitfalls.md) collects the three subtle ways such a measurement goes
silently wrong (sampling phase, `ap_done` anchoring, occupancy vs write-enable). The
[memcpy timing](../../examples/memcpy/timing.md) example applies the whole flow to one kernel.

