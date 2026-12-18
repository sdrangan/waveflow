---
name: waveflow-example
description: Write a Waveflow example and its pages -- decide what kind it is (a showcase design someone would want to build, a pattern an agent copies to write its own kernel or device, or a block in a harness that shows how to drive a library block or a copyable template and what it costs), lay out its folder, build it step by step with the matching skill for each step, write its pages in the fixed shape for its kind (theory, workload, golden, architecture with its diagram, interfaces, pysim with a timeline, RTL, calibration, results), register it (the catalog, the gallery, the diagrams) and check it. Use whenever someone asks to write, add, document, restructure or review an example, a reference design, a demo or a worked case in Waveflow, or to write up a design of their own the same way.
---

# Waveflow examples: what kind, which steps, which pages

An example is code that runs, tests that count, and pages in a fixed shape. The shape is what lets a
reader (or an agent) find the same thing in the same place in every example: the brief in the theory
page, the block diagram in the architecture page, a timeline in the pysim page, every measured number in
the results page with its tool version.

**Read first:** `examples/index.md` (the gallery and the reference examples as they stand), and the
closest existing example of the same kind. `chest_kr/index.md` is the showcase the shape below was cut
from; `systems/flow.md` is the design flow every step follows.

## 1. Decide the kind (or that it is not an example)

| it is | when | its pages |
|---|---|---|
| **showcase** | a design someone would want to build: a real algorithm, a result worth a picture | the full set (section 4) |
| **pattern** | the smallest checked design that shows one construct an agent would copy to write its own kernel or device (a pipeline, state across firings, a bus slave, credits, a feedback cycle) | one page |
| **block**, *library* | a library block (`SsrFft`, `SystolicEngine`, `VecUnit`, ...) in a harness: how to configure and drive it, how its costs in the platform ledger were measured | one page |
| **block**, *template* | a one-off datapath with no library block (a complex vector multiply), measured at a few points so an agent can estimate a similar block before synthesis; copied and changed, not imported | one page, and a **records.json** |

Not an example, so no catalog entry and no page: code a guide page quotes (a **snippet**), an RTL gate
for a plan (it lives beside its test), a research **study**. Ask: would a user want to build it
(showcase); would an agent copy its construct (pattern); would an agent drive or price it (block)? If
none, it is not an example.

The host-launched path (`ap_start`, a register map, a sequential testbench) has one example,
`stream_inband`, kept as the legacy reference. Do not write another: new examples are free-running.

## 2. Lay out the folder

Code in `examples/<name>/`; the tests in `tests/examples/test_<name>*.py`; the pages in
`docs/examples/<name>/`. A showcase has all of these; a pattern or a block only what it needs.

| file | holds | written at step |
|---|---|---|
| **brief.md** | the question, the parameters (a table: value and why), the metric and its target, what the host computes, what is still open | 3a |
| `<name>_sketch.yaml` | the architecture before any code, as `waveflow diagram` reads it (if it was sketched) | 3b |
| `workload.py` | seeded scenarios every later step reuses; data under `data/`, small enough to commit | 3c |
| `golden.py` | floating point, then the bit-exact fixed-point golden | 3d |
| `<name>.py` | the schemas and modules (pysim) | 3e-3f |
| `<name>_build.py` | the build DAG: codegen, csynth, RTL, compare, figures | 3g |
| `src/` | the HLS bodies | 3g |
| `timeline.py`, `calib/` | the timeline of a run; the calibration records | 3h |
| `figures/` | figures, each written by a build step or script, never by hand | any |

## 3. Build it, a step at a time, with the skill for each step

Each step ends with something checked. Do them in order; a later step that changes an earlier decision
goes back and changes the earlier page too (the brief records it, with the date).

| step | what | load |
|---|---|---|
| 3a | **the brief**: parameters, metric, target, what the host does | `waveflow-architecture` |
| 3b | **the sketch** and its diagram; a rate check against the part | `waveflow-architecture`, `waveflow-diagram`, `waveflow-performance` (the first budget) |
| 3c | **the workload**: seeded scenarios (ray-traced channels with `waveflow.rfenv` where the design meets the air) | `waveflow-start` (look the API up) |
| 3d | **the golden**: floating point, the metric's curves, then fixed point bit-exact; the metric may change the algorithm | `waveflow-fixed-point` |
| 3e | **the interfaces**: schemas per port, the command-response contract, the error cases | `waveflow-schema`, `waveflow-kernel` |
| 3f | **pysim**: each module in its harness, then the whole; timed; counts asserted | `waveflow-kernel`, `waveflow-pipeline`, `waveflow-device`, `waveflow-shared-kernel` |
| 3g | **RTL**: HLS bodies, csynth, the system at RTL word for word against pysim | `waveflow-kernel-hls`, `waveflow-system` |
| 3h | **calibration and timelines**: each stage's timing calibrated alone, pysim against RTL side by side | `waveflow-performance`, `waveflow-timeline` |

A design without Vitis stops after 3f and says so in its results; its RTL pages wait.

## 4. Write the pages in the shape for the kind

**Who reads which.** A reference example (a pattern or a block) is written for an agent: the construct and
the Waveflow names it shows up front, the files to copy, the trap, the tests. A showcase is written for a
person and an agent both: why the design matters first, then the detail an agent needs to reuse it.

**Learning objectives**, on every example's first page (its `index`): two to four clear, testable skills -- each
something the reader can do afterwards, and where it can, the test, gate or number that shows it was done
("hold state across firings, so a block's tail carries into the next: `test_firblock_state`"). A
showcase's objectives are what is particular to the design or to the evaluation of the full system, not
what every example teaches. They also carry the words an agent searches for.


### A showcase: these pages, these sections

| page | sections | figure |
|---|---|---|
| **index.md** | front matter (`title`, `parent: Examples`, `nav_order`, `has_children: true`, `example_dir`, `summary`); a lead that says **why the example matters** (its significance), for a user (what it shows a designer can do) and for an agent (what it is the reference for), and what it computes; *What you will learn* (the learning objectives, after the lead); whether its timing depends on the data -- say so plainly when it does not; *Results* (a table: metric, value, part, clock, tool version); *The design* (the picture); *The pages* (a table: page, what it answers); *Run it* (the commands); *How it was built* (the prompts, quoted as typed, and what came back) | the card picture |
| **theory.md** | *The algorithm* (the math); *The brief* (the parameter table from brief.md, the metric and its target, what the host computes); *Assumptions* | |
| **workload.md** | *Scenarios* (what each tests, its seed); *Where the data comes from* (and how to regenerate it); *What a scenario exercises* (the error cases among them) | the channels or the traffic |
| **golden.md** | *Floating point*; *The metric* (the curves the algorithm is chosen on, and what they changed); *Fixed point* (the formats table, the loss against floating point) | the metric's curves |
| **architecture.md** | *The sketch*, if the design was sketched before code (the YAML, the diagram drawn from it); *The rate check*; *The built design* (the diagram of the build, and what changed from the sketch and why) | the built diagram; the sketch's, if any |
| **interfaces.md** | *Messages* (each schema, per port); *The protocol* (command-response, per port); *Errors* (what is fatal and what is reported) | |
| **pysim.md** | *The modules* (each in its harness); *The system*; *Timing* (the timed phases); *A run* (the timeline of one scenario, pysim lanes); *Sweeps* | a pysim timeline |
| **rtl.md** | *The HLS bodies* (links into `src/`); *Synthesis* (resources and II, with the tool version); *RTL against pysim* (word for word, per scenario); *What only RTL found* | |
| **calibration.md** | *What was calibrated* (each stage alone, in its harness); *pysim against RTL* (the timelines side by side, the residual in cycles) | pysim and RTL timelines |
| **results.md** | every number the example quotes, each with its part, clock and tool version; what is open | |

Write the pages as exposition, the design as it stands, not a diary of how it got there:

- **The current state only.** No status banners that go stale, no crossed-out items, no "what changed on"
  paragraphs, no model versions a reader must decode. A history worth keeping goes on a back page
  (a page `history`, last in the example's pages, as in `aoa_detect/history.md`), and the results page links it.
- **No text diagrams.** A state machine, a flow or a block layout is a figure: Mermaid in the page, or
  better an SVG drawn by a script in the example (`make_diagrams.py`); never ASCII art in a code block.
- **Reuse a figure that exists**: a slide of a talk, a map of the scene, exported by a script that writes
  it into the example's `images/`, not copied by hand.
- **The design diagram** is linked from the architecture page; a hand-drawn overview there links to it
  (click the drawing for the design as built).

A page may be split when it grows (the emitter detector's study has several); keep the names above as
the first page of each topic so they stay findable. The diagram comes from `waveflow diagram` (an entry
in `docs/examples/diagrams.yaml`); a timeline from `write_timeline` (`timing/activity.md`). Both are
generated: redraw them, never edit them.

### A pattern: one page

*Learning objectives* (first); *What it shows* (the construct, in two sentences); *The files* (a table: file, what to copy from it);
*The trap* (what goes wrong without the pattern, and the test that catches it); *Checked by* (the tests
and the gates, with the tool version).

### A block: one page

*Learning objectives* (first); *What it computes* (and its parameters); *Driving it* (the harness: how to configure it and feed it);
*Measured* (a table of points: parameters, resources, II or latency, part, clock, tool version, source --
csynth, synthesis or implementation); *Estimating a configuration not measured* (the model, the formula
or the scaling rule, and its range); *Using it* ("import `X`" for a library block; for a template, "copy
these files; these lines change").

A template's records go in `examples/<name>/records.json`: every point with its parameters, part,
clock, tool version, source and the Waveflow commit it was measured at, and the scaling note. Its code
keeps running: the default tests build it and generate its code; under `-m vitis` csynth reruns and is
compared with the record, because the shared parts it uses (array utils, streams) can change its cost.

## 5. Register it

Inside the Waveflow repository:

- **the catalog**: an entry in `examples/catalog.yaml` (kind, source for a block, patterns from its
  vocabulary, the Waveflow names it shows in `uses`, its tests, what they reach in `checked`, records
  for a block); `tests/examples/test_catalog.py` checks every claim against the code;
- **the diagram**: an entry in `docs/examples/diagrams.yaml` (with `sketch:` for a sketch), drawn with
  `python -m waveflow.viz.gallery docs/examples/diagrams.yaml`;
- **a showcase**: a card in `examples/index.md` (a picture, what it is, one result line with its tool
  version) and its `nav_order` among the showcase;
- **a library block**: its row in `systems/library.md` links the block page; a **template**: listed
  under *What no block covers* there;
- **numbers**: each number a page quotes, under `tests/docs/test_documented_numbers.py`;
- **the skills**: the `waveflow-*` skill for the construct names the entry.

In a project of your own: the same pages, and a list of your examples in your project's own index.

## 6. Check it

- the tests assert counts (words, messages, statuses), so a deadlock or a dropped word cannot pass
  (`systems/verification.md`);
- the catalog test, the diagram test (`tests/viz/test_gallery.py`) and the markdown checks pass;
- every measured number names its part, clock and tool version (Vitis 2025.1 is the supported one);
- every figure is written by a step or a script in the example, and rerunning it reproduces it;
- the pages answer in the places the shape says: a reader who has seen one example finds the brief, the
  diagram, the timeline and the results of another without searching.
