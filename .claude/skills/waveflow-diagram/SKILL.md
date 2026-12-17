---
name: waveflow-diagram
description: Draw a Waveflow design as an interactive HTML block diagram -- a proposed architecture written as a short YAML sketch before any code, a built module, HwSystem or Simulation, or the two compared (what the build added, dropped or renamed) -- with roles coloured (DUT, testbench, environment), composites opened by double-click, and each block's resources on a calibration platform in its hover card. Use whenever someone asks to see, draw, visualize, diagram or picture a Waveflow design or architecture, to show the blocks and how they connect, or to compare what was built with what was proposed.
---

# Waveflow diagrams: a picture of a design, proposed or built

`waveflow diagram` draws one self-contained HTML page: blocks with their ports, links between them, a
block with insides opened by a double click (or a double tap), roles coloured, a hover card per block
and link. It draws three things:

| asked for | draw | command |
|---|---|---|
| an architecture not built yet (a proposal, a map from `waveflow-architecture`) | a **sketch** you write | `waveflow diagram sketch.yaml --no-price` |
| a design that exists | the **built** objects | `waveflow diagram module.path:factory` |
| how a build differs from what was proposed | the build **against** the sketch | `waveflow diagram module.path:factory --against sketch.yaml` |

The MCP tools do the same: `waveflow_diagram` (`sketch` as text or a file, or `target`, with `out`,
`against`, `platform` and `price`), and `waveflow_diagram_kinds` for the names a sketch may use. Read
`ai_tooling/diagrams.md` for the whole format before writing a sketch longer than the one below.

## A sketch: the architecture as data

Write the map the way the architecture answer gives it: the DUT's devices and their blocks, the memories
and the crossbar, then the testbench and the environment around it, then the links.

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
        q: {kind: host_view, note: QueueOut of detections}
  memories: [ct_buf]
  crossbar: xbar
testbench:
  host: {kind: host}
environment:
  target: {kind: rf_source}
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

- **A block** is a library class (`SsrFft`, `MemRStream`, `MemWStream`, `Rfdc`, `StreamBroadcast`...)
  with its parameters, or a kind (`kernel` for one of your own, `host_view`, `memory`, `host`,
  `rf_source`, `rf_channel`, `driver`, `sink`, `processor`). A `note` says what an unwritten kernel
  does. A block with `children:` (and its own `links:`) is a composite.
- **A link** is `a -> b : Label`. A label that is a link kind (`axi_mm`, `rf_samples`, `irq`, `bram`,
  `credit`, `sob`) sets the link's kind; any other label is the message type the stream carries. A
  link to the crossbar needs no label. Where two blocks share a name, give enough of the path
  (`dev2/rd`).
- **Resources wait until asked.** Early in a design, draw the blocks and links only: no estimates,
  and pricing off (`--no-price`; the MCP tool leaves a sketch unpriced unless `price: true`). Once the
  user asks what it costs, whether it fits, or for resources on the diagram, see
  *Resources, when the user asks* below.
- **Use the names Waveflow has.** `QueueOut` and `RegBank` are not classes: write
  `{kind: host_view, note: ...}`. When unsure, call `waveflow_diagram_kinds` rather than guessing.

## The loop

1. Write the sketch to a file in the user's working folder (`<design>_sketch.yaml`).
2. Run `waveflow diagram <file> --no-price --text` (with resources only once the user asks for them).
3. **Errors**: the sketch is refused with every problem at once, each unknown name with the closest
   ones. Fix them all and run it again. Never drop a block to make an error go away.
4. **Warnings** are design feedback, not noise. *"k is a kernel but its link to m is axi_mm"* means
   a missing adaptor: a kernel works on streams only, so put a memory reader or writer, a host view
   or the converters between them (`waveflow-device`), and redraw. A parameter the class does not have
   is a typo or a wrong class. Fix the warning, or tell the user why it stands.
5. Hand over the page (below).

## A built design

The target is a callable that returns an `HwModule`, an `HwSystem` or a `Simulation`. A module class
that takes `sim` is called with a fresh `Simulation` (`examples.ring_stub.ring_stub:RingStub`). A top
that needs arguments needs a small factory, a function of no arguments that builds it, in a file the
user keeps (`waveflow diagram my_design.py:make_system`). Prefer the `HwSystem`: it draws the
testbench and the environment around the DUT. A module alone draws its ports that lead outside as
stubs.

Classes no kind is registered for are drawn as generic boxes and listed. Say which, and do not call
the picture complete. A new block of Waveflow's own gets a kind in `waveflow/viz/kinds_builtin.py`,
registered by dotted path.

## Against the build

`--against sketch.yaml` draws the build coloured against the proposal and prints a summary:

| page | summary says | means |
|---|---|---|
| green | only in the build | the build has a block or link the sketch did not |
| red, dashed | only in the sketch | proposed, not built (drawn where it would be) |
| amber | renamed / changed | the same block under another name, or another kind or class |

Report the differences as findings: each is either a sketch to update or a build to fix. Do not
quietly rewrite the sketch until it matches.

## Resources, when the user asks

When the user asks about cost, fit or resources, add them: drop `--no-price` (MCP: `price: true`), and
put an estimate on each kernel you proposed that no record prices:

```yaml
power_cfar:
  kind: kernel
  estimate: {dsp: 8, lut: 7000, ff: 9000, bram: 6, from: guess,
             basis: "|x|^2 on 4 lanes (2 DSP each); a 32-cell CFAR window in BRAM"}
```

Counts are whole numbers (`lut`, `ff`, `dsp`, `bram` in 18 Kb blocks, `uram`, any of them). `from` is
honest: `measured` (read off a record or csynth, perhaps of a neighbouring configuration), `model` (a
fitted model or an extrapolation) or `guess` (your own count); `basis` says how, in a line. Memories
take one in the mapping form `memories: {ct_buf: {kind: memory, estimate: ...}}`. Never put one on a
composite: estimate its blocks.

Blocks are priced on a calibration platform (`xczu48dr_250mhz_vitis2025_1` unless `--platform` says
otherwise). Read each card's confidence before quoting a number:

- **EXACT**: measured at this configuration. Quote it with its platform and tool version, which
  are on the card.
- **AGENT ESTIMATE**: the numbers written in the sketch, priced because no record did. Quote them as
  what they are, with their `from` ("my guess", "extrapolated from the L=512 record"), never as
  measured. Where a record does price the block, it wins and the estimate sits beside it.
- **UNCALIBRATED** or **UNPRICED**: no number, and the card says why (often the command that measures
  it). Most blocks of a design not built yet read this way.
- **A composite's total** counts only what is priced. The card says "2 of 8 blocks" and names the
  rest, so never quote it as the design's cost. Where estimates are in it, the card names them and
  gives a **measured** line, the records' part alone: quote the two apart. For a budget, follow `waveflow-performance`.

## Handing it over

- Give the page's path, a few lines on what it shows, and any warning still open.
- In a claude.ai chat or another chat that can show pages, publish the HTML as an artifact. It is one
  file, about 1.7 MB, and loads nothing from the network.
- Keep the sketch with the design, then redraw it as the design changes, and draw the build against
  it once one exists.

## Before you finish, check

- [ ] Every block is a library class or a kind that exists; no name was guessed.
- [ ] The command ran with no error, and each warning is fixed or explained to the user.
- [ ] No kernel touches memory, a bus or the converters except through an adaptor.
- [ ] Generic boxes (unregistered classes) are named, not passed over.
- [ ] Resources are on the page only if the user asked; then every kernel you proposed carries an
      estimate with an honest `from` and a basis.
- [ ] Every number you quote says its confidence (EXACT with its platform, or AGENT ESTIMATE with its
      `from`); an estimate is never called measured, and an unpriced total is not given as a cost.
- [ ] The user has the page: a path, or an artifact in a chat.
