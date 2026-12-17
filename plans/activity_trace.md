# Activity traces: one format for what pysim and RTL did over time

Status: stage 1 built (2026-12-17). Stages 2 and 3 are proposed.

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

## Stage 2 (proposed): RTL phases and the system DAG

- Phase lanes at RTL: each span is two endpoint events, joined on `(endpoint, index)` as calibration
  already does. RTL transfer lanes then need message boundaries (TLAST) rather than runs of beats.
- The system DAG's `pysim` step writes `<work>/pysim.activity.json`, and a traced XSI run writes its
  RTL twin with the lanes named from the manifest, so the overlay needs no hand-written spec.
- An offset found by the first transfer of a named lane, in place of a hand-given `shifted`.

## Stage 3 (proposed): an interactive timeline page

A self-contained offline HTML page, built like the block diagram (`waveflow/viz/`, `plans/block_diagram.md`):
the trace JSON inline, a small canvas renderer with no third-party library, a `waveflow timeline`
command and a `waveflow_timeline` MCP tool. Zoom and pan, drawn by zoom level (bands, then beats, then
value boxes, which joins the activity and waveform views), a hover card per span (a transfer decoded
through its `DataSchema`, a phase's predicted against its actual), pysim and RTL lanes paired. Matplotlib
stays for committed docs figures.
