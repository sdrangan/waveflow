# Activity traces: one format for what pysim and RTL did over time

Status: stages 1, 2 and 3 built (2026-12-17); schema-decoded hover cards are left for later.

## Why

Waveflow draws timelines in matplotlib (`TimingDiagram`, `ActivityDiagram`, `BeatDiagram` in
`waveflow/utils/timing.py`), and reads RTL activity off a traced waveform (`load_trace`, `BoundTrace`,
`ActivityDiagram.from_trace`). pysim had nothing to draw from. Its endpoints could log their transfers
(`xfer_log`), but only when a timed phase named them, and nothing turned the log into lanes. Nor could a
pysim lane and an RTL lane be put side by side, which is the figure that teaches the most: where the
model and the hardware part.

## Decisions

1. **The framework defines every lane, never the model's author.** An early draft had a user-declared
   `ActivityRecord` with `start()` / `stop()` in the body. Dropped: an interval that only Python defines
   has nothing at RTL to align with, and a figure that draws it beside measurements shows a model's
   opinion as a measurement. A module that wants its compute drawn declares a `TimedPhase`, whose spans
   are endpoint events.
2. **No new recording interval.** Transfers come from the endpoint transfer log that timed phases
   already use; phase spans from the phases' own records. The one addition is the time each `run_iter`
   returns (`FreeRunMod._firing_ends`), the pysim twin of `ap_done`.
3. **A firing is one call of `run_iter`, by RTL's rule.** `firing_windows` (`waveflow/utils/activity.py`)
   is the rule both use, and `BoundTrace.component_firings` now calls it: a firing starts at its own
   first input transfer and ends where it completes, with no fresh input it starts a step after the
   previous end. The two differ only in how a transfer is assigned to a firing. RTL assigns it by time,
   which is exact because a cycle separates `ap_done` from the next read. pysim must assign it
   exactly (the log lengths at each firing's end), because the next firing can read in the very instant
   the previous one returned: by time, that read lands in the wrong firing (found by
   `tests/utils/test_activity.py`).
4. **Names are instance paths.** `module_path` walks `parent` from the root, so two instances of a class
   under different parents differ. Two lanes with one path are refused, never written over each other.
   An endpoint drops its module's `<name>_` prefix (`top.dut.s_in`).
5. **One switch, zero cost when off.** `Simulation.record_activity()` turns the logs on for the objects
   built so far and any built later, and moves no event (tested). Off, the loop pays one `is None`
   check per firing.
6. **The file is JSON**, `{"format": "waveflow-activity", "version": 1, "source", "clock_hz", "lanes"}`,
   spans inclusive in cycles, with per-span info (a transfer's `nwords`, `stalled`; a phase's
   `features`, `predicted`, `actual`). Times are cycles of one clock: the kernels' own, or `clock_hz`.
7. **Removed:** `SimObj.action()`, `ActionRecord`, `ActionOverlap` and their fields: unused, and a
   second, unaligned way to log an interval.

## Stage 1 (built)

- `waveflow/utils/activity.py`: `Lane`, `ActivityTrace` (`from_sim`, `from_bound_trace`, `lanes_for`,
  `shifted`, `save` / `load`), `firing_windows`, `module_path`, `trace_events`.
- `Simulation.record_activity`; `FreeRunMod._firing_ends`; `_firing_ends` excluded from the structural
  fingerprint (`waveflow/build/elaborate.py`).
- `BoundTrace.component_firings` and `ActivityDiagram.from_trace` call the shared functions.
- Tests: `tests/utils/test_activity.py`. Guide: `docs/guide/timing/activity_trace.md`. Skill:
  `waveflow-timeline`.

## Stage 2 (built): RTL lanes named from the design

8. **RTL lanes are read the way calibration reads a phase**, not by a second reader:
   `waveflow.calib.phases` already decodes each endpoint's transfers off a waveform as pysim's rows,
   framed by pysim's word counts. `rtl_xfers` takes `ports=stream_ports(module)` (every stream port, not
   only the timed ones) and fills `beats` with every word's cycle. `ActivityTrace.from_rtl_rows` turns
   rows into transfer lanes and joins the phases (pysim pairs, the RTL times).
9. **A lane knows its beats** where the source saw them (`Lane.beats`). Without them a stalled RTL
   message drew as solid, which is wrong: poly's second header is six words over 35 cycles.
10. **The system step names nothing by hand.** `waveflow/build/activity_steps.py`: `kernel_rows` zips
    each task of a kernel (`kernel_tasks`) with its `TaskInst` in the top spec and each endpoint of the
    task's signature with the arg codegen wired it to -- an internal channel (`fifo_beats`, or
    `block_events` for a stream of blocks) or a boundary AXI-Stream port -- plus each task's firings
    (`component_firings`). A word total that differs from pysim's is drawn from its beats and not
    joined. `system_activity` runs the system fresh, reads every kernel (a host-launched one through
    `rtl_xfers`), and aligns the RTL on the first input transfer (`aligned_to`). `add_activity_step(dag,
    xsi)` adds `<prefix>activity` after a traced `system_xsi`, consuming its comparison; it writes
    `activity_pysim.json`, `activity_rtl.json` and `activity.svg`.
11. Paths drop a parent's name repeated as a child's prefix (`tb_copier.seq`, not
    `tb_copier.tb_copier_seq`), as endpoint names already did. A composite gets no firing lane.

Tested without a toolchain: `tests/utils/test_activity.py` on poly's committed cosim waveform (the
phases' RTL durations are calibration's: 4, 34, 7 and 5 cycles), `tests/build/test_activity_steps.py`
on mem_copy's real manifest with a stand-in waveform. **Not yet run:** `ActivityStep` on a real traced
XSI run (needs Vivado) -- the first such run is its check.

Left for later: the firing lane of a host-launched kernel (an `ap_start` to `ap_done` window).

## Stage 3 (built): an interactive timeline page

A self-contained offline HTML page, built like the block diagram (`waveflow/viz/`, `plans/block_diagram.md`):
`waveflow/viz/timeline.py` puts the lanes inline (`page_data`, `render_timeline`, `write_timeline`), and
`assets/timeline.js` / `timeline.css` draw them on a canvas with no third-party library. The
`waveflow timeline` command and the `waveflow_timeline` MCP tool draw saved activity files; the
`activity` step writes `activity.html`. Zoom and pan, drawn by zoom level (bars, then a tick per beat,
then labelled message boxes), a hover card per span with its twin's same occurrence, a phase's
predicted, pysim and RTL durations, shift-drag to measure, filters by name, kind and source. Tested in
`tests/viz/test_timeline.py` (headless Chromium on the poly pysim and RTL traces). Matplotlib
stays for committed docs figures.

Left for later: a transfer decoded through its `DataSchema` in the hover card (the trace would carry
the words, which it does not yet), and value boxes from a VCD's data signals (the waveform view).
