# Plan: block diagrams -- one graph format, drawn from a sketch or from the built design

Written 2026-12-17. Status: phases 1-6 done (2026-12-17). Later work is listed after the phases.

## Goal

An interactive block diagram (one self-contained HTML page) of any Waveflow design, at any stage:

1. **Proposed.** While an agent proposes an architecture (the `waveflow-architecture` skill: a chat
   answer, no code), the user asks "show me". The agent writes a short **sketch** of the
   architecture and draws it in seconds, before any kernel exists. A user's answer to one of the
   skill's open questions changes the sketch, and the diagram is drawn again.
2. **Built.** The same page, drawn from the real objects: a module, an `HwSystem`, or a whole
   `Simulation`.
3. **Proposed against built.** The two graphs compared: which blocks and links the build is missing,
   added or renamed.

The diagram covers the whole picture, not only the DUT: a DUT inside its testbench, with signal
sources, ray-traced channels, drivers, sinks, memory models and a host. Each part can be shown or
hidden.

Interaction: double-click a block to open its insides, with a breadcrumb to go back up. Hovering
shows the parameters first and, later, resources, timing and the calibration record's confidence.

**Extensible** is a requirement, not a nicety. A new block, a new kind of edge or a new testbench
object must be drawable by registering one entry, without changing the core. An object nobody
registered is still drawn, as a generic box, never dropped.

Not goals: editing the design in the diagram (it is read-only); a schematic-quality layout of the RTL;
replacing the hand-drawn SVGs in `docs/examples/*/make_diagrams.py` (they may move over later, but
that is their decision).

## What exists today (checked 2026-12-17)

- **The structure is introspectable.** `HwModule` keeps `sub_comps` (in `add_comp` order),
  `interfaces` (internal edges, `add_if`) and `endpoints` (`waveflow/hw/hw_module.py:375`, `:476`,
  `:873`). An `Interface` has `endpoints["master"/"slave"]`, and each endpoint's `.comp` is its owner
  (`waveflow/hw/interface.py:288`). A 15-line walk over `examples/ring_stub` printed every edge,
  feedback and credit loops included, without a `Simulation` being run.
- **A composite's own `endpoints` is empty.** Its external ports are `boundary`, derived from the
  children (`waveflow/hw/hw_freerun.py:112`): `(name, child endpoint)` pairs. A leaf derives
  `boundary` from `kernel_task()`.
- **Composite edges.** `AckedStreamIF` and the credit streams are several physical streams
  (`Interface.physical_interfaces()`, `InterfaceEndpoint.physical_endpoints()`).
  `LockedT2pMemIF` spans the wrapper seam (`rtl_interfaces()`).
- **Systems.** `HwSystem(sim, dut)` names the DUT. `participants()` is the testbench, derived: every
  root `SimObj` outside the DUT (`waveflow/hw/hw_system.py:186`). `DutTop` is the DUT's root, whose
  children are devices and memories (`:50`). `GraphSystem` builds its graph as a composite.
- **Testbench and environment objects are `HwModule`s with endpoints.** `RtChannel` has `rf_in` /
  `rf_out` and `RtSignalSource` has a transmit endpoint, both on `RFSampIF` edges
  (`waveflow/rfenv/nodes.py:132`, `:280`). `StreamDriver`, `StreamSink` and `MemoryMod` are modules too.
- **But a testbench is often itself a composite, with no DUT named.** `examples/rt_sounder`'s
  `RtSounderTB` is a `FreeRunMod` whose children are `Rfdc`, `RtChannel`, `StreamDriver` and
  `StreamSink` (`examples/rt_sounder/rt_sounder.py:177`). A node's role (DUT, testbench, environment)
  therefore cannot come from the tree alone. It needs a classifier (below).
- **Software.** `Processor` is a plain `SimObj` (`waveflow/cpu/processor.py:126`), with no endpoints.
  `SwHost` reaches a device over the bus.
- **Parameters** for hover: `build_params(module)` (`hw_module.py:123`), `discover_hw_const`,
  `discover_dyn_params`. **Resources**: `get_rm(platform)` / `resource_model()` (`hw_module.py:612`,
  `:692`), `waveflow/build/system_estimate.py`, and the record store in
  `waveflow/calib/record_store.py`.
- **No graph or diagram code exists in `waveflow/`.** The two `make_diagrams.py` scripts in
  `docs/examples/` hand-place SVG primitives.
- **Entry points to extend:** the `waveflow` CLI (`waveflow/cli.py:182`, argparse subcommands) and the
  MCP tool registry (`waveflow/mcp/registry.py`).

## Design

### 1. The graph: a small, generic core

`waveflow/viz/graph.py`. Plain dataclasses that serialize to JSON, with a `"version"` key. The core
knows nothing about kernels, channels or hosts:

```text
Graph   { version, title, source: "sketch" | "module" | "system" | "simulation", root: Node }
Node    { id, label, kind, role, attrs{}, ports[Port], children[Node], edges[Edge], ref? }
Port    { id, label, kind, direction: "in" | "out" | "inout", attrs{} }
Edge    { id, label, kind, src: PortRef, dst: PortRef, attrs{}, parts[Edge]? }
Group   { id, label, role, members[node id] }      -- a boundary drawn round nodes, e.g. "DUT"
```

- **Ids are paths of local names.** For example, `tb/rfdc/tx_rf` is a port, and `tb/dac_if` is an
  edge. A local name is the attribute name where one exists (`mux`, `m_k`), and otherwise the object's
  name with its parent's name prefix stripped (`ring_stub0_mux_m_k` becomes `m_k`). Paths are stable
  across runs and readable in a diff, and the sketch writes the same names.
- **Edges live on the lowest node that contains both ends**, as `add_if` puts them. An edge to a
  composite's boundary port joins the parent's port to the child's port.
- **`parts`**: a composite edge (`AckedStreamIF`, a credit stream) is one edge, with its physical
  streams as `parts`. It is drawn as one wire that can be expanded.
- **`attrs`** is open: parameters, width, depth, message type, and resources later. The renderer shows
  whatever the kind's hover provider puts there.
- **`ref`** (not serialized) points to the Python object, for hover providers that compute lazily.

### 2. Roles

Every node has a `role`. Its default is that of its parent:

| role | what | examples |
|---|---|---|
| `dut` | what is synthesized | kernels, adaptors, devices, on-chip memories, `DutTop` |
| `testbench` | stand-ins around the DUT | `StreamDriver`, `StreamSink`, memory models, `SwHost` |
| `environment` | the physical world | `RtSignalSource`, `RtChannel`, antennas, an ADC model |
| `software` | processors and their code | `Processor`, `SwFunction` |
| `other` | anything unclassified | a golden reference, a probe |

The role is decided in this order:

1. what the source says (`HwSystem.dut()` and `participants()`; the sketch's sections);
2. the kind registry's default for the class (`RtChannel` is `environment`);
3. the parent's role;
4. `other`.

The renderer styles each role and has a toggle per role. So one page answers both "just the DUT" and
"the DUT in its testbench", and the DUT gets a dashed `Group` boundary.

### 3. The kind registry: where extension happens

`waveflow/viz/kinds.py`. A **node kind** is one entry:

```python
register_node_kind(NodeKind(
    name="rf_channel",
    match=RtChannel,                    # a class (isinstance), or a predicate (obj) -> bool
    role="environment",
    style=Style(shape="cloud", color="environment"),
    hover=lambda node, obj: {"paths": obj.pathset.n_paths, "gain_db": obj.gain_db},
    expand=None,                        # None: children come from sub_comps; or a custom walker
))
```

- **Edge kinds** work the same way, matched on the `Interface` class: `stream`, `axi_mm`,
  `crossbar`, `rf_samples` (`RFSampIF`), `credit`, `bram`, `sob`. Each has a line style and a hover.
- **Port kinds** come from the edge kind, or from the endpoint class when the port is unbound.
- **Most specific match wins.** The registry goes through the MRO, so a subclass entry beats its base.
  A predicate entry has a priority.
- **Built-in entries** live beside the core (`waveflow/viz/kinds_builtin.py`): kernel (leaf,
  composite), device, adaptor (`MemRStream`, `MemWStream`, `QueueIn`, `QueueOut`, `RegBank`, `Rfdc`),
  memory, crossbar, library kernels (`SsrFft`, `SystolicEngine`, `StreamBroadcast`, ...), driver,
  sink, host, processor, RF source, RF channel.
- **Fallback.** An object no entry matches is drawn as a generic box labelled with its class. Its
  role comes from the parent. The extractor records it in `graph.unregistered`, and a test keeps the
  curated examples free of them.
- **Packages outside `waveflow/` register their own kinds** by importing `register_node_kind`. A
  user's own design does the same. Lazily importing optional subsystems (`rfenv` needs nothing heavy
  for this) keeps `waveflow.viz` importable alone.
- **Sketches use the same names.** A sketch names a kind (`kind: rf_channel`) or a class
  (`lib: SsrFft`). The registry resolves both, so a sketch cannot name a block that does not exist.
  An unknown name is an error with the closest names suggested.

### 4. Sources: four producers, one format

`waveflow/viz/extract.py`:

- `from_module(mod)`: the module and its tree. Ports are `endpoints`, or `boundary` for a
  composite. Edges are `interfaces`.
- `from_system(sys: HwSystem)`: a synthetic root with the DUT (role `dut`, a `Group`) and
  `participants()` (role from the registry, else `testbench`). The edges between them are the
  interfaces bound to the DUT's boundary ports, found from the endpoints' `.interface`.
- `from_simulation(sim)`: every root `SimObj` in `sim._sim_objs` (as `participants()` filters them:
  no interfaces or endpoints), each walked by `from_module` when it is an `HwModule`. Edges are every
  `Interface` registered with the simulation that no node owns, placed on the root. This is the
  "everything" view: a sounder with its channel, a processor beside its device.
- `from_sketch(path_or_dict)`: §5.

An endpoint bound to an interface whose other side is outside the drawn tree becomes a **stub port**.
It is drawn with a short dangling wire and the peer's path on hover, so a module drawn alone still
shows where it connects.

Extraction never runs the simulation. It only reads structure, and constructing the objects is the
caller's job.

### 5. The sketch: the architecture as data

`waveflow/viz/sketch.py`. YAML or JSON (YAML for people and agents). It follows the shape of the
architecture skill's answer:

```yaml
title: Radar range-Doppler
dut:
  devices:
    dev1:
      blocks:
        rfdc:      {lib: Rfdc}
        range_fft: {lib: SsrFft, L: 1024}
        wr:        {lib: MemWStream}
    dev2:
      blocks:
        rd:         {lib: MemRStream}
        dop_fft:    {lib: SsrFft, L: 256}
        power_cfar: {kind: kernel, note: "|x|^2 and CFAR fused"}
        q:          {lib: QueueOut}
        regs:       {lib: RegBank}
  memories: [ct_buf]
  crossbar: xbar
testbench:
  host: {kind: host}
environment:
  target: {kind: rf_source, note: "two point targets"}
  air:    {kind: rf_channel}
links:
  - target -> air : rf_samples
  - air -> dev1/rfdc : rf_samples
  - dev1/rfdc -> dev1/range_fft : Samples
  - dev1/range_fft -> dev1/wr : Samples
  - dev1/wr -> xbar : axi_mm
  - xbar -> ct_buf : axi_mm
  - dev2/power_cfar -> dev2/q : Detections
  - host -> xbar : axi_mm
```

- **Sections set roles**: `dut`, `testbench`, `environment`, `software`. A `devices` entry is a
  device node. `blocks` holds its kernels and adaptors.
- **A block** is `lib:` (a registered library class, whose parameters are checked against its
  `HwParam`s where it has them) or `kind:` (a registered kind, free-form). Optional extras are `note`,
  `children:` (a composite), and `ports:` (when the default ports are not enough).
- **Links** are `a -> b : label`. The label is an edge kind (`axi_mm`, `rf_samples`) or a message
  type name (a `DataSchema` to be written, `Samples`). At sketch time a message type is only a name.
  If it resolves to a class, hover shows its fields. Ports are made implicitly per link unless named
  (`a.m_out -> b.s_in`).
- **Validation** runs on load: unknown kinds or classes, links to missing blocks, and a kernel with a
  non-stream link. That last one is the skill's own rule ("a kernel works on streams only"), reported
  as a warning that names the adaptor that is missing.

### 6. The renderer

`waveflow/viz/render.py` writes one self-contained HTML file (`render_html(graph, path)`), with the
graph JSON embedded and no network access needed.

- **Layout: ELK (elkjs), layered with ports.** It draws orthogonal wires, ports fixed to the sides
  (inputs on the west, outputs on the east), and nested graphs. Only the level being viewed is laid
  out, with its children collapsed. Double-click lays out the child's level. The renderer draws SVG
  itself from ELK's coordinates (no diagram framework).
- **Vendored.** One minified `elk.bundled.js` goes in `waveflow/viz/assets/`, as package data, with
  its version and license recorded. See *Open questions* on the license.
- **On the page:**
  - a breadcrumb;
  - a toggle per role (DUT, testbench, environment, software);
  - a legend generated from the registry entries in use;
  - a hover card;
  - a click that pins the card;
  - expanding a composite edge;
  - search by name;
  - download as SVG.
- **Style** uses colour tokens per role and kind, legible in light and dark (`dataviz` skill palette
  rules).
- **The proposed-against-built view (§8)** adds a fourth state to every element: added, removed,
  renamed, or the same.

### 7. Hover providers: in layers

The hover card shows `attrs`, grouped by provider. Each provider is a function
`(node, obj) -> dict` registered on a kind, or globally:

1. **Parameters** (phase 2): `HwParam` / `HwConst` / `DynParam` values, the class, and the module
   path. On an edge: the message type, width, depth, and the parts of a composite edge.
2. **Planning numbers** (phase 5): for a sketch's library blocks, the record store's resources and
   timing on a named platform (`xczu48dr_250mhz_vitis2025_1` by default). A block with no record is
   shown as unpriced, not guessed.
3. **Resources** (phase 5): for built modules, `get_rm(platform)` predictions with their
   `confidence`, and `estimate_system` totals on the DUT root.
4. **Run results** (later): after a pysim run, per-edge words and peak occupancy from `xfer_log`.

Every number names its platform and tool version (CLAUDE.md: "a measured number belongs to a tool
version").

### 8. Proposed against built

`waveflow/viz/diff.py`: `diff_graphs(sketch_graph, built_graph)` matches nodes by path, then by
kind with the same neighbours, and edges by their endpoint paths. It returns added / removed /
renamed / same for each element. The renderer colours them, and a text summary is printed. Matching
is lenient where the sketch is vaguer than the build: a sketch block with no ports matches any ports,
and a `kind: kernel` matches any kernel class.

### 9. Entry points

- **CLI**:
  - `waveflow diagram <target> [-o out.html] [--role dut,testbench,...] [--json]`
  - `<target>` is one of:
    - a sketch file (`.yaml` / `.json`);
    - `pkg.module:callable`, which returns an `HwModule`, an `HwSystem` or a `Simulation`;
    - `path/to/file.py:callable`.
  - `--against sketch.yaml` adds the diff view.
- **MCP**:
  - `waveflow_diagram(sketch=..., target=..., against=...)` writes the HTML and returns its path and
    a text outline (the agent can check its own sketch without a browser);
  - `waveflow_diagram_kinds()` lists the registered kinds and library classes a sketch may name.
- **Skill**: one paragraph in `waveflow-architecture`. When the user asks for a picture, write the
  map as a sketch (§5), run `waveflow diagram`, and give the page to the user. Then one line in
  `waveflow-system`: diagram the built system with `--against` the sketch. The skills are copied from
  `waveflow/skills/`, so edit the source there.
- **Guide**: `docs/guide/ai_tooling/diagrams.md` (or under `systems/`), covering the sketch format,
  the roles, registering a kind, and the CLI.

## Phases

Each phase ends green on `pytest -m "not vitis and not xsi and not gem5 and not sionna"`.

1. **Core and extraction.** `graph.py`, `kinds.py`, `kinds_builtin.py`, `extract.py`
   (`from_module`, `from_system`, `from_simulation`), and JSON output (`waveflow diagram --json`).
   Tests in `tests/viz/`:
   - `ring_stub`: 3 children, 5 internal edges with the right endpoint paths, and 3 boundary ports
     mapped to the right children;
   - `rt_sounder`'s `RtSounderTB`: `RtChannel` has role `environment`, the driver and sink have role
     `testbench`, and two `rf_samples` edges;
   - one `HwSystem` (a harness around a curated kernel): the DUT is grouped, and participants are
     outside it;
   - an unregistered class is drawn generic and listed in `unregistered`;
   - a composite edge has `parts`;
   - JSON round-trips.
2. **Renderer.** Vendored ELK, `render.py`, drill-down, breadcrumb, role toggles, a parameter hover,
   and SVG export. Tests:
   - the HTML embeds valid JSON and references no network URL;
   - a Playwright smoke test (Chromium is pre-installed) loads `ring_stub`'s page, double-clicks
     into a child, checks the breadcrumb, hovers a node and finds the card, and has zero console
     errors.
3. **Sketch and agent path.** `sketch.py` (load, validate, and `from_sketch`), the MCP tools, the
   `waveflow-architecture` skill paragraph, and the guide page. Tests:
   - the radar sketch above loads and draws;
   - an unknown `lib` gives an error naming close matches;
   - a kernel-to-memory link warns that an adaptor is missing;
   - every built-in kind name and library name in the guide page resolves.
4. **Proposed against built.** `diff.py`, `--against`, and diff colouring. Tests: a sketch of
   `ring_stub` written by hand matches its build exactly. Removing one link from the sketch reports it
   as added in the build, and renaming one block reports a rename.
5. **Hover: planning numbers and resources.** Record-store lookups for sketch blocks, and
   `get_rm` / `estimate_system` for built ones, each with platform, version and confidence. Tests on
   a library block with a record (`SsrFft`), one without (unpriced), and a built system's totals
   against `estimate_system`.

Later, not in this plan: run results on edges; sketch-to-scaffold (stubs from a sketch); moving the
`docs/examples/*/make_diagrams.py` figures over.

## Decisions (2026-12-17, with the owner)

1. **ELK is bundled.** An unmodified `elk.bundled.js` ships in `waveflow/viz/assets/`, with these
   beside it:
   - the EPL-2.0 text (`ELK_LICENSE`);
   - a `THIRD_PARTY_NOTICES` entry giving elkjs, the version, the license, and the source URL at
     that version.

   That file stays EPL-2.0 inside the package. The rest of Waveflow keeps its own license.
2. **Sketches are YAML** (JSON is also accepted). `pyyaml` becomes a declared dependency.
3. **Names.** The CLI command is `waveflow diagram`, and the package is `waveflow/viz/`.
4. **Where the page goes.** In Claude Code, the HTML is written into the project. In a claude.ai
   chat, the agent publishes the page as an artifact until a wheel with `waveflow` can run in the
   chat's sandbox (`plans/try_in_claude.md`).

## Phase 1 as built (2026-12-17)

`waveflow/viz/` (`graph.py`, `kinds.py`, `kinds_builtin.py`, `extract.py`, `target.py`), the
`waveflow diagram <target> [-o out.json] [--text]` command (JSON and a text outline; the HTML page is
phase 2), and `tests/viz/` (46 tests). Settled while building it:

- **Hub nodes.** An interface with more than two sides, or whose kind says `hub` (the crossbars), is a
  node with a port per side. It is placed on the module that registered it with `add_if` (so
  `DutTop`'s crossbar is drawn inside the DUT), with an edge per side.
- **Partly drawn interfaces are stubs.** An interface with an end outside the drawn tree (a module
  drawn alone) is not an edge: the port records `attrs["peer"]` and `attrs["link"]`. So do the
  host's one-sided queue views (`MmQueueInIF` / `MmQueueOutIF`), which are an API, not a wire.
- **Port names.** A port's name is the endpoint's name with its module's prefix stripped. When the
  name does not carry that prefix (`rf_samp_if_tx0`), it is the attribute that holds the endpoint
  (`rf_in`).
- **Boundary names in views.** A wire through a composite's boundary is labelled, from either side,
  by the composite's boundary name for its inner port (`s_in`), else by the inner port's path.
- **A routed credit stream** (`MmCreditStreamIF`) is its own kind, `routed_credit`: the logical link,
  drawn dashed. Its physical path through the bus writers and the crossbar is drawn as well.
- **A testbench built as a composite** (`RtSounderTB`): when the root's kind gives no role and
  something under it is a testbench or environment object, the root's role is `other`. Its children
  keep their own roles.
- **`from_simulation` draws** every `HwModule` root, and any other object only when a non-fallback
  kind is registered for it (a `Processor` yes, a helper `SimObj` no).
- **Hover failures do not fail the diagram.** A hover or a property that raises costs that detail
  only (`attrs["hover_error"]`).

## Phase 2 as built (2026-12-17)

`waveflow/viz/render.py` (`render_html`, `write_html`, `page_data`), `waveflow/viz/assets/`
(`diagram.js`, `diagram.css`, and elkjs 0.12.2 with `ELK_LICENSE.md` and `ELK_NOTICE.md`),
`THIRD_PARTY_NOTICES.md`, the package-data rule `"waveflow.viz" = ["assets/*"]`, and
`tests/viz/test_render.py` plus `tests/viz/browser_smoke.js`. `waveflow diagram` now writes the page:
`-o x.html` (default `<root>_diagram.html`), `-o x.json` for the graph, `--json` to print it.

- **Views are computed in Python, not JavaScript.** The page embeds `view()` of every level, so the
  projection the tests check is the one drawn. The script only lays out and draws.
- **Ports are placed by the page, and ELK routes the wires.** ELK's own port placement ignored the
  title band (`portsSurrounding`), so ports use `FIXED_POS`: inputs down the west side and outputs
  down the east, under the title, in the order the level lists them. ELK cannot reorder them to
  remove crossings. If that matters on bigger designs, order each side by the position of its
  peers.
- **Boundary terminals.** A wire leaving the viewed level ends on a small rounded terminal, named
  as in `view()`. A terminal that sends is constrained to the first layer, and one that receives to
  the last.
- **Arrowheads are drawn as paths, not SVG markers**, so each takes its wire's colour, and the SVG
  export (the level with the page's CSS inlined) renders standalone.
- **The page is about 1.7 MB**, almost all of it ELK. It loads nothing. The browser test fails on
  any request that leaves the page.
- **The browser test uses Node Playwright** (preinstalled in the cloud container; the Python
  package is not installed). It is skipped, saying why, where `node` with `playwright` is absent.
- **Wheel check.** The assets are copied into the wheel's build tree. The wheel build in this
  container stops later, at a pre-existing setuptools error (`install_layout`), the same one that
  fails `tests/mcp/test_kb_bundle.py`.

## Phase 3 as built (2026-12-17)

`waveflow/viz/sketch.py` (`load_sketch`, `from_sketch`, `SketchError`), `waveflow/mcp/diagram_tools.py`
(`waveflow_diagram`, `waveflow_diagram_kinds`, both profiles), a "When they ask to see it" section in
the `waveflow-architecture` skill, the guide page `docs/guide/ai_tooling/diagrams.md` (with a row in the
AI Tooling tools table and a line in the server's instructions), `pyyaml>=6.0` as a dependency, and
`tests/viz/test_sketch.py`. `waveflow diagram` takes a sketch file (`.yaml`, `.yml`, `.json`) or a graph
saved as `.json`; the page is named after the file.

- **The guide's sketch is the test's sketch.** The tests read the first YAML block of the guide page,
  so the example a reader copies is known to draw with no warning. Every kind named in the guide's
  table and every edge kind named in its link paragraph is resolved by a test.
- **`QueueOut` and `RegBank` are not library classes**: they are descriptors of `build_mm_device`. A
  sketch names them `{kind: host_view, note: ...}`. The registered host-view classes (`MemSlaveRStream`
  and the rest) are what a built design draws.
- **YAML reads `- a -> b : X` as a one-key mapping**, `{"a -> b": "X"}`. The loader accepts that
  form, so the natural spelling works unquoted.
- **A crossbar is a hub node** (`kind: crossbar`, `attrs.hub`), as in extraction. A link to it with no
  label takes its kind.
- **Composites get boundary maps.** A port a link leaves a device by is named by its own name (the
  block at the other end), or `<block>_<name>` where two clash (`rd_xbar`, `q_xbar`). The result is
  `air` on the DUT's edge, not `dev1/rfdc/air`.
- **Errors, then warnings.** Every problem is collected before `SketchError` is raised. A link to a
  block that already failed says nothing more. Warnings (a kernel on a link that is not a stream; a
  parameter the class's dataclass fields lack, with close names) go to `Graph.warnings`. The CLI
  prints them, and the page shows them in the side panel.
- **Library parameters are checked only where the class imports and is a dataclass.** An optional
  subsystem that is not installed skips the check rather than failing the sketch.
- **`test_kb_bundle`** compares the bundle with git-tracked files, so it fails while a new guide page
  is uncommitted, and passes once it is committed.

## Phase 4 as built (2026-12-17)

`waveflow/viz/diff.py` (`diff_graphs`, `GraphDiff`, `DiffItem`), `waveflow diagram <target> --against
<sketch>` (page `<name>_diff.html`, summary printed), `against` on the MCP tool `waveflow_diagram`, diff
colouring and a "Sketch vs build" legend in the page, a guide section, and `tests/viz/test_diff.py` with
`tests/viz/browser_diff.js`.

- **The merged graph is the build.** A copy of the built graph carries `attrs["diff"]` on what was
  compared. The sketch's missing blocks are added as ghost children, and its missing links as ghost
  edges on ghost ports (`kind: ghost`), so `view()` and the renderer draw them with no special case.
- **Alignment.** A built module is compared with the sketch's DUT (the sketch's testbench and
  environment are listed as not compared). Otherwise the comparison starts from both roots.
- **Renames match by neighbour overlap, not equality.** A rename usually comes with other edits (a
  dropped link, an extra block), so a pair is matched when its Jaccard overlap of matched neighbours
  is at least one half and each is the other's best. When exactly one compatible block is left on
  each side, they are matched too.
- **Links are compared once, at the highest level they appear.** A link crossing a boundary also
  appears in the lower view as a boundary wire. A sketch link already accounted for is skipped there,
  and so is a built link that already has a status.
- **A removed link is named by the sketch's ports when they say more** (`dev2.q_xbar -> xbar.q`).
  Its ghost ports keep those names, so it does not share the label of the link that remains.
- **Not done:** comparing parameters (a sketch's `L: 1024` against the build's), and ports. Both can
  be added once built nodes expose their parameters for the phase 5 hover.

## Phase 5 as built (2026-12-17)

`waveflow/viz/pricing.py` (`price_graph`, `load_platform`), pricing on by default in `waveflow diagram`
(`--platform`, `--no-price`) and in the MCP tool (`platform`, with the root's resources returned), a
Resources section and a System estimate section in the hover card (confidence coloured), a guide
section, and `tests/viz/test_pricing.py` with `tests/viz/browser_card.js`.

- **One price per block, each found alone.** A module is priced with its own model (`add_rm_self`,
  `predict`, `confidence`), not by `compose` over the whole tree. In the markov system one module
  whose ports were not bound yet made `compose` refuse the whole DUT; now it costs only that block
  its number, with the reason.
- **`SsrFft` is priced from its timing record.** Its csynth estimate is filed with the timing
  (`waveflow.dsp.ssr_fft.calib.csynth`), not in the resource store, where `compose` reads
  UNCALIBRATED. The record covers the FFT's tasks, so it is treated as **whole**: its insides are
  neither priced nor listed as unpriced. An unmeasured length keeps the lookup's own message, which
  names the command that measures it.
- **No number is invented.** UNCALIBRATED and UNPRICED blocks carry no counters, only the reason. A
  composite's total says how many of its blocks are in it and names the rest. Its confidence is the
  worst of its parts, with UNPRICED below UNCALIBRATED.
- **Only hardware is priced.** Testbench, environment and software blocks get nothing. A crossbar
  hub is left to `estimate_system`, which prices the generated IP.
- **`estimate_system` on an `HwSystem`.** `from_system` now keeps the system on the root node
  (`ref`). The estimate runs in milliseconds with no build. Before a build every row reads
  UNCALIBRATED, since its records are filed by the build's resource steps. A row is placed on the
  node, or the link, its owner names. A system the estimate cannot cut (markov with
  `link="direct"`: an on-chip memory on no crossbar) gets the error on the DUT instead.
- **Platforms are only found, never made.** `Platform.resolve` creates a platform it cannot find, so
  a mistyped `--platform` wrote an empty one into the package during development. `load_platform`
  now searches the known roots and refuses an unknown name with the list of known ones.
- **Not done:** the timing side of planning numbers (an FFT's interval and latency on the card), and
  comparing parameters in the sketch-against-build diff.


## Phase 6 (proposed 2026-12-17, built the same day): agent estimates in a sketch

**Why.** A proposed design is mostly blocks with no record: the kernels nobody has written yet. Today
their cards say UNPRICED and the total covers "1 of 8 blocks" (the PRACH sketch: only the forward
FFT). The agent that wrote the sketch usually has a reasonable estimate (a test run's chat answer:
"zc_mult + pdp_detect ~20 DSP, 10-20k LUT"). The page should carry it, labelled as the agent's,
never as a measurement.

**Sketch.** A block key `estimate:`, numbers plus a required `basis`:

```yaml
zc_mult:
  kind: kernel
  estimate: {dsp: 12, lut: 6000, ff: 8000, bram: 4, basis: "4 lanes x 1 complex multiply (3 DSP each); ZC ROM 839 x 32 bit"}
```

- Counters `lut`, `ff`, `dsp`, `bram` (18 Kb), `uram`; at least one. One central number each; the
  spread goes in `basis`.
- Errors (reported with the sketch's other errors): an unknown key (with the closest names), a value
  that is not a number >= 0, no `basis`, no numbers, an estimate on a block with children (estimate
  the children).

**Pricing** (`pricing.py`).

- New level `AGENT_ESTIMATE`, between the model levels and no number:
  `EXACT, INTERPOLATED, EXTRAPOLATED, AGENT_ESTIMATE, UNCALIBRATED, UNPRICED`.
- No record, an estimate: priced from it at `AGENT_ESTIMATE`; source "agent estimate, written in the
  sketch -- not measured"; the card shows `basis` and keeps why no record priced it (the inverse FFT's
  measure command).
- A record and an estimate: the record stays the price; the card shows the estimate in a second table,
  "Agent estimate (not used)", so estimates can be compared with measurements.
- A composite sums estimates in, names them (`agent_estimates: zc_mult, pdp_detect`), says "N of the
  priced blocks are agent estimates, not measurements", and takes the worst level as now. Unpriced
  blocks are still listed as missing, not zero.

**Page.** Its own badge colour (purple), shown "AGENT ESTIMATE"; the raw estimate kept out of the
card's generic attribute rows. Optional: a small marker on an estimated block.

**Docs and skill.** `docs/guide/ai_tooling/diagrams.md` (the key; the level in "Resources in the hover
card"); `waveflow-diagram` skill: estimate every kernel you propose, with a basis, and quote
`AGENT_ESTIMATE` as the agent's, never as measured; the `waveflow_diagram_kinds` format string. Edit
`waveflow/skills/` and refresh `.claude/skills/` and `.agents/skills/`.

**Tests** (`tests/viz/`). The key parses, and each error is reported; on a composite it is refused.
The inverse `SsrFft L=1024` (no record) takes the estimate at `AGENT_ESTIMATE` with its no-record
reason; the forward `L=1024` stays `EXACT` with the estimate beside it; a composite names its
estimates and reads `AGENT_ESTIMATE`. `browser_card.js`: the badge and the basis on the card, both
tables for a measured block.

**Test case.** The PRACH sketch (rfdc -> front -> SsrFft L=1024 -> zc_mult -> SsrFft L=1024 inverse ->
pdp_detect -> QueueOut; a RegBank; host; UE and channel), estimates on front, zc_mult, pdp_detect and
the inverse FFT. Expected: forward FFT EXACT (48 DSP, 60 BRAM18); four agent estimates; rfdc and the
host views unpriced; the device total AGENT_ESTIMATE naming the four.

**Out of scope.** Built designs (records and `estimate_system` decide). Carrying a sketch's estimates
onto a build in `--against` may come later.

## Phase 6 as built (2026-12-17)

Simplified with the owner: Waveflow does not try to predict the block itself (its learned resource
predictor may come later). The agent puts in the box what it has -- a measured number, an
extrapolation from a fitted model, or its own guess -- and says which.

- **`from:` is required**, one of `measured | model | guess`, beside the required `basis`. The card
  shows it ("agent estimate (guess)"), so a reader knows what kind of number it is. Counts are whole
  numbers >= 0 (a bool is refused).
- **`estimate` is a reserved block key** (`BLOCK_KEYS` in `sketch.py`), never passed to a library
  class's constructor. Memories take one in the mapping form `memories: {ct_buf: {kind: memory,
  estimate: ...}}`.
- **No disagreement warning** where a record and an estimate both exist: the record is the price and
  the estimate is shown beside it in "Agent estimate (not used: a record prices this block)".
- **A composite's card** keeps the worst level of its parts (a device with an unpriced block reads
  UNPRICED, not AGENT_ESTIMATE), and adds `measured` (the records' and models' part alone),
  `agent_estimates` (the names) and `agent_note`. A composite of records and estimates only reads
  AGENT_ESTIMATE.
- **Tests:** `tests/viz/test_estimates.py` with the PRACH sketch `tests/viz/prach_sketch.yaml`.
  Forward FFT EXACT (48 DSP, 60 BRAM18); the inverse at AGENT_ESTIMATE (`from: measured`, the
  forward record) with "no measured timing" as the reason; front, zc_mult and pdp_detect as guesses;
  rfdc and the host views unpriced; the device UNPRICED, 132 DSP with the estimates, its measured line
  the forward FFT alone, naming its four estimates. Two browser checks: the purple badge and the
  basis on an estimated block, both tables on a measured block with an estimate.
- The `waveflow-diagram` skill's own sketch now carries an estimate (on `power_cfar`), and its
  checklist asks for one on every proposed kernel.

**Follow-up (2026-12-17, with the owner): resources wait until asked.** Early in a design an agent may
not want estimates or resources at all. The `waveflow-diagram` skill now draws a sketch with no
estimates and `--no-price`, and adds both only when the user asks about cost, fit or resources. The
MCP tool `waveflow_diagram` takes `price` (default: off for a sketch, on for a built target); the
CLI's default is unchanged (priced, `--no-price` to turn it off).
