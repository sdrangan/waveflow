---
title: Block Diagrams
parent: AI Tooling
nav_order: 2.8
has_children: false
summary: "`waveflow diagram` draws a design as a self-contained HTML page you can drill into: a built module, an HwSystem or a Simulation, or a sketch -- an architecture an agent writes as a short YAML before any code exists. Roles (DUT, testbench, environment, software) are coloured, composites open on a double click, hover shows parameters. The sketch format, its checks, and the MCP tools waveflow_diagram and waveflow_diagram_kinds."
---

# Block Diagrams

`waveflow diagram` draws a design as one HTML page: blocks, their ports and the links between them,
laid out left to right. A block with insides opens on a double click (or a double tap); the breadcrumb
goes back up. Hovering over a block or a link shows what it is and its parameters; a click pins the card.
Blocks are coloured by role -- **DUT**, **testbench**, **environment** (an RF source, a channel),
**software** -- and the legend hides a role. The page needs no network: the layout engine (ELK, under
EPL-2.0, see `THIRD_PARTY_NOTICES.md`) is embedded in it.

It draws two kinds of thing from one graph format:

- **A built design**: `waveflow diagram module.path:factory` or `waveflow diagram file.py:factory`, where
  the factory returns an `HwModule`, an `HwSystem` or a `Simulation` (a module class that takes `sim`
  gets a fresh `Simulation`). Submodules, interfaces, boundaries, crossbars and the testbench around an
  `HwSystem` come from the objects themselves.
- **A sketch**: `waveflow diagram radar.yaml`. An architecture written down as data, before any kernel
  exists -- what an agent proposes with the `waveflow-architecture` skill, drawn so the person can see it.

```bash
waveflow diagram radar.yaml                    # writes radar_diagram.html
waveflow diagram radar.yaml --text             # the outline, warnings, and where the page went
waveflow diagram examples.ring_stub.ring_stub:RingStub -o ring.html
waveflow diagram radar.yaml -o radar.json      # the graph itself, as JSON (drawable again later)
```

## The sketch format

A sketch follows the shape of an architecture answer: a DUT of devices, each device a few blocks, the
memories and the crossbar beside them; the testbench and the environment around the DUT; the links last.

```yaml
title: Radar range-Doppler
dut:
  devices:
    dev1:
      blocks:
        rfdc: Rfdc
        range_fft: {lib: SsrFft, L: 1024}
        wr: MemWStream
    dev2:
      blocks:
        rd: MemRStream
        dop_fft: {lib: SsrFft, L: 256}
        power_cfar: {kind: kernel, note: "|x|^2 and CFAR fused"}
        q: {kind: host_view, note: QueueOut of detections, an interrupt per frame}
  memories: [ct_buf]
  crossbar: xbar
testbench:
  host: {kind: host}
environment:
  target: {kind: rf_source, note: two point targets}
  air: {kind: rf_channel}
links:
  - target -> air : rf_samples
  - air -> rfdc : rf_samples
  - rfdc -> range_fft : Samples
  - range_fft -> wr : Spectrum
  - wr -> xbar
  - xbar -> ct_buf
  - rd -> xbar
  - rd -> dop_fft : Columns
  - dop_fft -> power_cfar : Spectrum
  - power_cfar -> q : Detections
  - q -> xbar
  - host -> xbar
```

**Sections.** `title`, `dut`, `testbench`, `environment`, `software`, `links`; the section a block is in
gives its role. Under `dut`: `devices` (each with `blocks` and optionally `links` and `note`), `blocks`
outside any device, `memories` (a list of names, or a mapping of names to blocks, such as
`{ct_buf: {kind: memory, estimate: ...}}`), `crossbar` (a name or a list), and `name` (default
`dut`).

**Blocks.** A block is one word or a mapping:

| Written | Means |
| --- | --- |
| `SsrFft`, `{lib: SsrFft, L: 1024}` | a library class; its other keys are parameters, checked against the class's fields |
| `kernel`, `{kind: kernel, note: ...}` | any node kind: `kernel`, `mem_adaptor`, `host_view`, `rf_adaptor`, `memory`, `host`, `driver`, `sink`, `rf_source`, `rf_channel`, `processor`... |
| `{kind: kernel, children: {...}, links: [...]}` | a composite: more blocks inside, opened on a double click |

`note`, `label` and `role` may go on any block. `estimate` may go on any block that is not a composite
(memories included) -- the resources the agent or designer expects, used where no record prices the
block (see [Agent estimates](#agent-estimates)):

```yaml
zc_mult:
  kind: kernel
  estimate: {dsp: 12, lut: 6000, ff: 8000, bram: 4, from: guess,
             basis: "4 lanes x 1 complex multiply (3 DSP each); ZC ROM 839 x 32 bit"}
```

Its counts (`lut`, `ff`, `dsp`, `bram` in 18 Kb blocks, `uram`) are whole numbers, at least one given.
`from` says where they came from -- `measured` (a number read off a csynth or a record, perhaps of a
neighbouring configuration), `model` (a fitted model's prediction or an extrapolation), `guess` (a count
by hand) -- and `basis` says how, in a line. Both are required. The MCP tool `waveflow_diagram_kinds` (or
`waveflow.viz.node_kinds()`) lists every kind and the library classes each covers.

**Links.** `a -> b : label`, or `{from: a, to: b, kind: ..., label: ...}`. A block is named by its name
or, where two share one, by enough of its path (`dev1/rd`); `a.port` names a port, otherwise each end
gets a port named after the block at the other end. A label that is an edge kind -- `axi_mm`,
`rf_samples`, `irq`, `bram`, `credit`, `sob` -- sets the link's kind; any other label is the message type
a stream carries. A link to a crossbar with no label is a crossbar link.

## What is checked

A sketch that cannot be drawn is refused with **every** problem at once: an unknown section or key, an
unknown class or kind (with the closest names: `unknown block 'SsrFt'; did you mean 'SsrFft'?`), a link
to a block that is not there, an ambiguous name. What can be drawn but breaks a rule of the architecture
is a **warning**, printed and shown in the page's side panel:

- a kernel on a link that is not a stream -- a kernel works on streams only, so memory, a host's bus or
  the converters are reached through an adaptor (`waveflow-device`);
- a parameter the library class does not have (`SsrFft has no parameter 'Lx'; did you mean L?`).

An estimate's mistakes are errors, reported with the rest: an unknown key, a count that is not a whole
number at least 0, no counts, a `from` that is not `measured`, `model` or `guess`, no `basis`, or an
estimate on a composite (its total is the sum of its blocks).

## Resources in the hover card

Blocks are priced on a calibration platform, `xczu48dr_250mhz_vitis2025_1` unless `--platform` names
another one. Hover over a block to see the result. `--no-price` turns this off: early in a design, an
agent draws a sketch with no estimates and no pricing, and adds them when the user asks about cost or
fit. The MCP tool `waveflow_diagram` takes `price` (default: off for a sketch, on for a built design).

- **A library block** in a sketch is built from its parameters and looked up. `{lib: SsrFft, L: 1024}`
  shows its measured LUT, FF, DSP, BRAM (18 Kb blocks) and csynth clock, marked **EXACT**. A
  configuration the platform has not measured (`L: 4096`) is **UNPRICED**, with the command that
  measures it. A configuration the class refuses (`L: 1000`) is also UNPRICED, and the card says why.
  Nothing is interpolated.
- **A built module** is priced the same way, each module with its own resource model and confidence.
  A module with no measurement reads **UNCALIBRATED** and has no number, never a zero.
- **A block with an `estimate`** and no record is priced from it, marked **AGENT ESTIMATE** (purple).
  The card shows the agent's `from` and `basis`, and why no record priced the block. Where a record
  does price the block, the record is the price and the estimate is shown in a second table beside it.
- **A composite** (a device, the DUT) shows the sum of what inside it is priced, its weakest
  confidence, how many blocks were priced, and the names of those that were not. A total missing
  parts says so. Where some of the sum is agent estimates, the card names them and adds a
  **measured** line: the records' part alone.
- **An `HwSystem`** also gets `estimate_system`'s estimate: the total on the DUT, and each row on the
  block or link that owns it (an adaptor's leaves, a routed channel's writers, the crossbar).

Every number names its platform, part, clock and tool version. Before a build, most blocks of a new
design are unpriced: their numbers come from the records a build files (see
[System resources](../resource/systems.md) and the `waveflow-performance` skill).

### Agent estimates

The confidence levels, best first: **EXACT**, **INTERPOLATED**, **EXTRAPOLATED** (Waveflow's records
and fitted models), **AGENT ESTIMATE** (numbers written in the sketch, not checked by Waveflow),
**UNCALIBRATED**, **UNPRICED**. A composite reads its weakest part, so a device with one unpriced block
reads UNPRICED even when the rest are estimated; its total still includes the estimates, and names them.
An agent estimate is never shown or quoted as a measurement.

## The sketch against the build

Once something is built, compare it with what was proposed:

```bash
waveflow diagram examples.ring_stub.ring_stub:RingStub --against ring.yaml --text
```

```text
the build differs from the sketch
blocks: 2 same, 1 renamed
links: 4 same, 1 added
  renamed: block mux (sketch name arb)
  only in the build: link mux -> post (stream)
```

The page (`<name>_diff.html`) is the build, coloured against the sketch. Its side panel counts each
status.

| Colour | Means |
| --- | --- |
| green | only in the build: a block or link the sketch did not have |
| red, dashed | only in the sketch: drawn into the build where it would have been |
| amber | renamed (the sketch's name shown under the block), or changed (another kind or class) |

Blocks match by name first. A block left over matches a built block of a compatible kind whose
neighbours overlap most, which is reported as a rename. Links match by the blocks at their two ends;
ports are not compared, because a sketch names them after the other block. Matching is lenient where a
sketch is vaguer than a build: `kernel` matches any kernel class, and a sketch block with no insides
does not judge the built block's insides. A built **module** is compared with the sketch's DUT. Two
**systems**, or a system and a simulation, are compared from the top. `waveflow_diagram` takes the
same comparison as `against`.

## Many diagrams on one site

A page carries the layout engine (1.6 MB) so it opens anywhere, alone. Pages published together can share
one copy: `render_html(graph, elk_src="../../assets/diagram/elk.bundled.js")` loads it from that URL, and
`waveflow.viz.render.write_elk(folder)` writes it there with its licence. The
[examples' diagrams](../../examples/index.md) are drawn this way by `waveflow.viz.gallery` from
`docs/examples/diagrams.yaml`, which names each example's system or top (or why it has none);
`tests/viz/test_gallery.py` fails when one is stale, and
`python -m waveflow.viz.gallery docs/examples/diagrams.yaml` redraws them all.

## For agents

The `waveflow-diagram` skill holds this for agents, and the `waveflow-architecture` skill points to it.
When the person asks to see a design, write the sketch, run `waveflow diagram` (or the MCP tool
`waveflow_diagram`, which takes the sketch's text), fix what it reports, and hand over the page. In a claude.ai chat, publish the page as an artifact;
it is one self-contained file.

| MCP tool | Does |
| --- | --- |
| `waveflow_diagram_kinds` | the sketch format, the node kinds with their library classes, the edge kinds |
| `waveflow_diagram` | draws a sketch (text or file) or a target; returns the page's path, the outline, warnings, and classes drawn as generic boxes; with `against`, the comparison with a sketch |

## Extending it

What a block or a link looks like is a **kind** in a registry, matched by class (most specific first)
and named by dotted path, so registering one imports nothing:

```python
from waveflow.viz import NodeKind, register_node_kind

register_node_kind(NodeKind(name="beamformer", match="mylab.bf.Beamformer", role="dut",
                            library=True, description="Our 64-element beamformer."))
```

A class no kind matches is drawn as a generic box and listed (`Graph.unregistered`, and a note in the
page). The design of the whole is in `plans/block_diagram.md`.
