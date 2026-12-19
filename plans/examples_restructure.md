# Examples: a showcase for users, references for agents

**Status:** proposed, 2026-12-18; decisions of the same day folded in (`stream_inband` kept as the one
legacy example, the skill shipped everywhere, template records in their example's folder, `vmac` dropped).
Nothing moved yet. This replaces the reading-order ladder of
`plans/examples_order.md` (2026-10-18), which organised the examples as a course.

## Why

`examples/` holds 55 folders. 32 have a page under `docs/examples/`, listed in four groups in reading
order. The other 23 have no page. Two problems:

1. **The site opens on the dullest material.** The Examples page starts with *Basic vector arithmetic*
   and a polynomial. The designs that show what Waveflow is for (`aoa_detect`, `chest_kr`,
   `os_filterbank`, `rt_sounder`) come 11th to 16th, mixed in with measurement reports. `rt_sounder`
   has a page but is missing from the index list.
2. **The ladder is a course, and neither reader reads it as one.** It grew out of teaching. A user
   browsing the site wants to see something worth building and start. An agent with a task wants the
   smallest working, checked design that does X. Agents get the course's gist fast; they need lookup,
   not a sequence.

Meanwhile some of the best agent references (`state_toy`, `ring_stub`, `bram_ring`, `rf_blk_delay`) have
no page at all, and `docs/guide/` cites examples heavily (181 guide pages link into `examples/`;
`stream_inband` 65 times, `regmap` 48, `markov` 35, `dse_cg` 29 with no page of its own).

## The structure

Two sections on the site, one per reader.

### 1. Examples (the showcase, for users)

A gallery of a few designs someone would want to build. Each is a card with a picture (diagram or
timeline) and a one-line result. Each page leads with the problem and the result, not the API, and ends
with how it was built (the prompts and steps, as Get started does).

Beside the gallery, an **Ideas** page: designs Waveflow suits but that are not built yet, each with a
sentence on why its timing depends on the data. Start from the two already specified in
`plans/examples_order.md` (peak detect, packet capture).

### 2. Reference examples (for agents)

A top-level section, not under one guide chapter: the guide cites these from many places. Two kinds.

- **Patterns**: how to write *your own* kernel or device. The smallest checked design that shows one
  construct, and the trap it guards against.
- **Blocks**: a block in a harness: how to configure and drive it, what it costs, and how that was
  measured. Two flavours, which differ only in how you get the block:

  | | **library** | **template** |
  |---|---|---|
  | how you get it | `import` it (`SsrFft`, `SystolicEngine`, `VecUnit`, ...) | copy the example's code and change it (a complex vector multiply, ...) |
  | where its cost lives | the package ledger (`waveflow/calib/platforms/...`), with a model where one was fitted | a record of a few measured points and a scaling note, kept with the example (see *Template records*) |
  | changes with | the library block | the shared generated parts it uses (array utils, streams, the `ap_fixed` mapping) |
  | found from | its row in the block table of `docs/guide/systems/library.md` | *What no block covers* and *Pricing a point without building it* in `library.md` |

  A template copied often is the candidate to promote into the library (the extension rule in
  `AGENTS.md`); the catalog's *cited by* count shows when.

Library block datasheets stay where they are, on the guide's block pages, linked from `library.md`.
What changes is the wiring: every row of `library.md`'s block table links to its block example, and every
block example links back to its ledger records.

## Where every folder goes

### Showcase (6 cards)

| example | page | why |
|---|---|---|
| `aoa_detect` | `aoa_detect/` | the flagship: timing set by data, shared hardware, queueing |
| `chest_kr` | `chest_kr/` | a chat to calibrated RTL; it backs Get started |
| `os_filterbank` | `os_filterbank/` | one FFT shared by every channel |
| `fft_corr` | `fft_corr/` | a correlator from library FFTs |
| `rt_sounder` | `rt_sounder/` | a channel sounder in a ray-traced street |
| `vecunit_cg`, `vecunit_mf` | one card, two pages | algorithms as programs on the vector unit, against a dedicated kernel |

`mimo_cg` joins when it is past "under construction"; until then it is a study (below).

### Reference examples: patterns (12)

| pattern | example | page today |
|---|---|---|
| one kernel on streams, command-response | `stream_kernel` | `stream_kernel/` |
| the host-launched form (`ap_start`, an `s_axilite` map, a sequential testbench): **the one legacy example**, the flow Vitis itself pushes toward; marked as not the default | `stream_inband` | `stream_inband/` |
| a kernel behind the bus, a software host on interrupts | `stream_kernel` (`stream_kernel_mm.py`) | `stream_kernel_mm/` |
| a composite: stages, `StreamBroadcast`, internal links | `block_eq` | `block_eq/` |
| on-chip blocks between stages, a custom timing fit | `interleaver` | `interleaver/` (13 pages; collapse) |
| state across firings, fixed point, two bodies for one spec | `fir_block` | `firblock/` |
| state surviving between firings at RTL (minimal) | `state_toy` | none: write one |
| hand-written Verilog joined by a wrapper, a dual-port BRAM shared by two tasks | `bram_access` | `bram_access/` |
| a BRAM window's port B, a banked ring read over the crossbar | `bram_ring` | none: write one |
| a register bank and queues, a config ordered against its data | `mm_fir` | `mm_fir/` |
| a credit stream across the crossbar, several bus masters | `markov` | `markov/` |
| RF: a sample buffer at each end of the user's logic (the default pattern) | `rf_blk_delay` | none: write one; fold `rf_loopback` in as the counterexample (pattern A, the 72 dropped words) |
| the smallest cycle: one unit used twice a job, its output fed back, a tag beside it, credit on the loop | `ring_stub` | none: write one |

### Reference examples: blocks

| block | example | flavour | page today |
|---|---|---|---|
| `SsrFft` | `ssr_fft` | library | `ssr_fft/` |
| `SystolicEngine` | `systolic` | library | `systolic/` |
| `VecUnit` (writing a program) | `vecunit` | library | `vecunit/` |
| `VitisFft` (wrapping vendor IP) | `vitis_fft` | library | `vitis_fft/` |
| `MemRStream` / `MemWStream` (also the pattern for a kernel that masters memory) | `mem_copy` | library | `memcpy/` |
| the AXI crossbar (a census of vendor IP) | `xbar_profile` | library | `xbar_profile/` |
| `StreamDispatch`, a pool of workers | `cg_pool` | library | none: write one |
| the RF shot buffers: play, capture, a delay read as an address | `rf_shot_tx`, `rf_shot_rx`, `rf_shot_loopback` | library | three pages |
| `Processor` running `SwFunction`s | `cpu_sched` | library | `cpu_sched/` |
| a vector multiply, swept and fitted | `vecmult` | template | `vecmult/` |
| a complex vector multiply (new) | to write | template | - |

Showcase designs can also contribute template records as a by-product: `chest_kr`'s csynth at P = 8
(Vitis 2025.1) is a design point for anyone planning a channel estimator.

### Out of `examples/`

| what | folders | to |
|---|---|---|
| code the guide quotes | `toy`, `interface`, `memory`, `schemas`, `timing`, `block_scale` (a host-activated hook, `SeqTB`; backs `docs/guide/custom_hooks/block.md`) | `examples/snippets/` (or `docs/_src/`), no catalog entry |
| RTL gates from plans | `rf_samp_buf_rx`, `rf_samp_buf_tx`, `rf_repeat_play`, `rf_relayout` | next to their tests (e.g. `tests/gates/`) |
| research studies | `dse_cg`, `ltbf_cg_mem_dse`, `mimo_cg` (until ready), `data/` | `studies/` |
| blind-test specs | `mcp_test` | `evaluation/` |
| delete | `regmap`, `shared_mem`, `basic_vec`, `simdcore`, `simdcore_cg`, `simdcore_mf`, `vmac`, `rf_loopback` (after folding into `rf_blk_delay`) | - |

`board_support.py` at the top of `examples/`: find its users before moving anything.

The legacy group (`regmap`, `stream_inband`, `shared_mem`) leaves the Examples navigation.
`stream_inband` stays as **the one legacy example** of the host-activated path, beside `stream_kernel`
(the same polynomial, free-running). It goes only if the whole host-activated path is dropped, which is
a separate decision for later; until then it keeps its pages and its URL (the course's
command-response lab follows it).

## The catalog

One file, `examples/catalog.yaml`, is the source of truth for the reference section. The docs page and
`waveflow kb` read it.

```yaml
- name: ring_stub
  kind: block                  # showcase | pattern | block
  source: library              # block only: library | template
  dir: examples/ring_stub
  page: docs/reference/ring_stub.md   # optional: the table row is enough when nothing needs explaining
  patterns: [shared-kernel, credits, feedback-cycle]
  uses: [StreamArbiter, StreamDemux]   # checked against the code by a test
  checked: [pysim, csynth, xsi]
  tool: vitis-2025.1
  records: [stream_arbiter-..., ...]   # library: ledger keys; template: a file in its own folder
  summary: "the smallest cycle with a tag beside the unit and credit on the loop"
  trap: "a deadlock on a cycle looks like success: assert the counts"
```

Generated from it:

- **The reference page**: a table by kind and pattern, each row linking code, tests and page.
- **Cited by**: the guide pages that link each entry, computed from `docs/guide/`. It shows which
  entries carry weight and which nothing uses.
- **`waveflow kb examples --pattern <p>` / `--uses <Symbol>`**: a filter on the existing command.
  Today `waveflow kb` finds examples by the `example_dir:` front-matter key
  (`waveflow/mcp/knowledge/corpus.py`); the catalog adds pattern and symbol lookup and covers entries
  that have no page.

Each `waveflow-*` skill names its reference entries, so the agent need not search. For example,
`waveflow-shared-kernel` points at `ring_stub`, `cg_pool` and `os_filterbank`; `waveflow-device` at
`mem_copy`, `mm_fir`, `markov`, `bram_ring`.

## Template records

A template is a one-off: no library block, no pysim model, no harness beyond what measures it. It is
kept running, cheaply, because its number depends on shared generated parts (array utils, stream reads
and writes, the `ap_fixed` mapping of the fixed-point helpers, an adaptor) that can change cost under
it. A frozen number would stay true of the past and stop predicting the present, silently.

- **Default tests**: the module builds and its code generates. Catches API drift in seconds.
- **`-m vitis`**: csynth reruns and is compared with the record within a tolerance. Catches drift in
  shared parts. csynth only: minutes.
- **Where the record lives**: in the template's own folder, `examples/<name>/records.json`, as
  `examples/systolic/measured.json` does today. One file per template: every measured point with its
  parameters, part, clock, tool version, source (`hls_estimate`, `vivado_synth`, `vivado_impl`) and the
  Waveflow commit it was measured at, plus the scaling note. The platform ledger
  (`waveflow/calib/platforms/...`) stays for library blocks only. The catalog's `records:` field points
  at the file, so `waveflow-performance` finds both kinds through one lookup: the ledger for library
  blocks, the catalog for templates.
- **A scaling note** with its range: two or three points along the obvious axis (lanes, width, taps),
  and a one-line rule where the trend is clear.

## Page shapes

| kind | pages |
|---|---|
| **showcase** | `index.md` (problem, result table, diagram and timeline links, front matter `example_dir`, `summary`, `kind`); `theory.md` (the algorithm and the brief: parameters, metric, targets); `workload.md` (seeded scenarios, Sionna channels where relevant); `golden.md` (floating then bit-exact fixed point, the metric that chose the algorithm); `architecture.md` (the built design's diagram; the sketch YAML and its diagram if the design had one, and what changed from it); `interfaces.md` (schemas, the command-response contract per port); `pysim.md` (each module in its harness, the system, timed, a timeline); `rtl.md` (HLS bodies, csynth, RTL word for word against pysim); `calibration.md` (pysim and RTL timelines side by side); `results.md` (every number with its part, clock and tool version); a *how it was built* section with the prompts |
| **pattern** | one page: the pattern, the files to copy, the trap, the gates it passes; a second page only where a decision needs explaining |
| **block** | one page: what it computes and its parameters; the harness (how to configure and drive it); the measured points (part, clock, tool version); how to estimate an untried configuration (model, formula or scaling rule); how to use it ("import `X`" or "copy these files; these lines change") |

Every number a page quotes goes under `tests/docs/test_documented_numbers.py`, which is why
`rf_loopback`'s page never went stale (`plans/rf_example_restructure.md`).

## The skill: `waveflow-example`

Source `waveflow/skills/waveflow-example/SKILL.md`, made as available as the other skills: copied to
`.claude/skills/` and `.agents/skills/`, listed by `waveflow skills list`, and installed into a user's
project by `waveflow init`. Users write up their own designs with it the same way; the steps that
register an entry in this repository (step 5) apply only inside it, and in a user's project become
"add it to your project's own index". Outline:

1. **Decide the kind.** Showcase, pattern or block (library or template)? Or none: a guide snippet
   (`examples/snippets/`), an RTL gate (next to the tests) or a study (`studies/`). The test: would a
   user want to build it (showcase); would an agent copy its construct (pattern); would an agent use or
   price it (block).
2. **Lay out the folder**: `brief.md`, `sketch.yaml`, the schemas, `golden.py`, `workload.py`,
   `<name>.py`, `<name>_build.py`, `src/`; tests in `tests/examples/` that assert counts.
3. **Follow the steps for the kind**, loading the skill for each: `waveflow-architecture` and
   `waveflow-diagram` (sketch), `waveflow-schema`, `waveflow-fixed-point` (golden),
   `waveflow-kernel` / `waveflow-pipeline` / `waveflow-device` / `waveflow-shared-kernel` (pysim),
   `waveflow-kernel-hls`, `waveflow-system` (RTL), `waveflow-timeline` (timelines),
   `waveflow-performance` (records, calibration, estimates).
4. **Write the pages** in the shape for the kind (above).
5. **Register it**: the catalog entry, `docs/examples/diagrams.yaml` (or the reference section's
   equivalent), the gallery card for a showcase, `test_documented_numbers.py` for quoted numbers, the
   row in `library.md` for a block, the links from the skills that should point to it.
6. **Check**: the tests, the diagram staleness test (`tests/viz/test_gallery.py`), the catalog's own
   test, and the tool version next to every measured number.

## Using the examples: no separate skill

Finding a reference is a step of almost every task, so it belongs in the skills that do the tasks, not
in a skill of its own:

- **`waveflow-start`** gains a step, *find the reference*: before writing a module, look up the closest
  catalog entry (`waveflow kb --text examples --pattern <p>` or `--uses <Symbol>`) and copy its
  patterns, as `AGENTS.md` already asks.
- **Each `waveflow-*` skill** names its entries (above), so the lookup is often unnecessary.
- **`waveflow-performance`** prices a plan from the ledger (library blocks) and the catalog's
  `records:` (templates), and says which it used.
- **The MCP server** gets the same filters as `waveflow kb` (`waveflow_examples` with `pattern` and
  `uses`).

## Dependencies outside the repository

The course site (`hwdesign`, Fall 2026) uses three examples. Its paths will be updated by hand; this
list is what to tell it.

| example | course material | how |
|---|---|---|
| `stream_inband` | the command-response lab (`labs/cmdresp`: `index.md`, `pattern.md`, `inclass.md`, `takehome.md`, `partial/prompt.md`) | the reference design students tell their agent to follow, by URL and through the MCP tools |
| `systolic` | `demos/systolic` | imports `examples.systolic.engine_harness`, reads `examples/systolic/measured.json` |
| `xbar_profile` | `demos/xbar` | reads `examples/xbar_profile/results/7z020_xbar_100mhz/xbar_profile.json`, runs `python -m examples.xbar_profile...` |

The course also links guide pages (schema, serialization, array utils, build, `tcl`) and uses
`waveflow.utils.timing`; a guide rename in this work should keep those URLs or redirect them. Moved
pages get a redirect (`jekyll-redirect-from`, if the site's Jekyll setup allows it).

## Stages

**Stage 1 done (2026-12-18).** `examples/catalog.yaml` (31 entries: 7 showcase, 12 pattern, 12 block)
and `tests/examples/test_catalog.py`. The test checks each entry's shape and tags, that its paths exist
and its record globs match, that every `uses` symbol is defined in `waveflow/` and appears in the
entry's code, that every level in `checked` beyond pysim has a listed test carrying the marker, and that
every folder in `examples/` is catalogued or named in the test's `NOT_CATALOGUED` with its reason.
What writing it corrected in this plan:

- `ring_stub` is a **pattern**, not a library block example: it builds its own mux and post stage and
  uses no `StreamArbiter` / `StreamDemux`. The library example for those two is `os_filterbank`
  (showcase); for `StreamDispatch` and `StreamArbiter`, `cg_pool`.
- `block_scale` is a host-activated hook (`SeqTB`, `MemoryMod`), so it is a **guide snippet**, not a
  pattern.
- `stream_inband` is checked to csim and cosim (`-m vitis`), not by an XSI gate.
- Gaps the catalog now shows: `xbar_profile` has **no test** (and its `results/` is git-ignored, though
  the course's crossbar demo reads `results/7z020_xbar_100mhz/xbar_profile.json`); `memcpy`, `xbar_profile`
  and the three `rf_shot_*` blocks have **no records** in the ledger (`records: []`); `vecunit_cg`,
  `vecunit_mf`, `rf_shot_loopback`, `cpu_sched` and `vecmult` are checked by pysim tests only in the
  files listed.


1. **Catalog.** Write `examples/catalog.yaml` for every folder that stays, with its kind, patterns
   and `uses`; a test that every `uses` symbol appears in the code and every `dir` exists. No moves.
2. **Gallery. Done (2026-12-18).** `docs/examples/index.md` is the gallery: six cards (the two
   vector programs share one), each a picture, what the design is, a result line with its tool version,
   and links to the diagram (and timeline where there is one); then the reference examples, listed by
   hand from the catalog until stage 5 generates the list. `docs/examples/ideas.md`: six designs not
   built yet, each with why its timing depends on the data and the blocks it would start from. Card CSS
   in `_includes/head_custom.html`. Nav orders: the showcase 1-6.5, Ideas 7, every other example its old
   order plus 10, Legacy 40. Pictures: `aoa_detect`'s architecture figure, `chest_kr`'s SNDR-loss plot,
   `fft_corr`'s RTL activity; `os_filterbank`, `rt_sounder` and the vector programs have no figure yet, so
   their cards show the block diagram exported by `docs/examples/cards/snapshot.js` (the page's own SVG
   button, driven by Playwright) until stage 4 gives them a result or a timeline. Failing before this
   stage and unchanged by it: `test_kb_bundle::test_the_wheel_carries_the_bundle_and_no_examples_package`,
   `test_retrieval_eval::test_generated_code_is_excluded_by_default`,
   `test_usage_index::test_generated_files_are_excluded_from_usage_by_default`,
   `test_gallery[chest_kr]` (a stale diagram).
3. **The `waveflow-example` skill. Done (2026-12-18).** `waveflow/skills/waveflow-example/SKILL.md`,
   with its copies in `.claude/skills/` and `.agents/skills/` (so `waveflow skills install` and
   `waveflow init` ship it), a row in `docs/guide/ai_tooling/skills.md` and a mention in `AGENTS.md`. The
   showcase shape it fixes: index (problem, results, design, pages, run it, how it was built), theory,
   workload, golden, architecture (the built diagram, the sketch's if any), interfaces, pysim (a pysim timeline), rtl,
   calibration (pysim and RTL timelines), results. Written before any page is rewritten, so every rewrite follows it:
   the kinds, the folder layout, the page shape for each kind (made concrete: the section headings of
   each page, which pages carry the block diagram and which a timeline), the steps and the skills each
   loads, registration, checks. Shipped by `waveflow init`.
4. **Showcase pages.** Each design rewritten to the showcase shape with the skill, one design a commit:
   problem and result first, `theory`, `workload`, `golden`, `architecture` with the built diagram (and
   the sketch, if any), `interfaces`, `pysim` with a timeline, `rtl`, `calibration`, `results`,
   how it was built. What exists today:

   | design | pages today | diagram | timeline |
   |---|---|---|---|
   | `chest_kr` | `index.md` (its steps are in Get started) | yes | yes (pysim and RTL) |
   | `aoa_detect` | 13 pages (problem, algo, workload, arch, timing, dse, results, ...) | yes | no |
   | `fft_corr` | 8 pages (architecture, model, precision, timing, calibration, ...) | yes | no |
   | `os_filterbank` | `index.md` | yes | no |
   | `rt_sounder` | `index.md` | yes | no |
   | `vecunit_cg`, `vecunit_mf` | `index.md`, `timing.md` each | yes | no |

   Start with `chest_kr` (closest to the shape: map its Get started steps onto the pages) as the
   skill's first test; `aoa_detect` and `fft_corr` mostly need re-cutting; the single-page designs need
   writing. Timelines are new for all but `chest_kr` (`waveflow-timeline`).

   Done: `chest_kr` (2026-12-18), the ten pages, awaiting review. What it showed:
   - the gallery spec takes a `sketch:` per page, drawn unpriced to `sketch.html` and tested like the
     diagrams;
   - the architecture page's sketch is optional (most designs had none before their code); where there
     is one, what changed from it is a table on the page, not `--against`;
   - ten pages a design push the knowledge index's build past its 3 s budget in this container
     (3.03-3.09 s; the base 2.9 s). The usage index's Python parse is half of it; stage 7's removals
     cut that. Decide before more designs land: the budget, or a faster usage index.

   Done (2026-12-18): `aoa_detect` and `fft_corr` re-cut (each with a `history.md`), then
   `os_filterbank`, `rt_sounder`, `vecunit_cg` and `vecunit_mf` written to the shape. New timelines:
   `os_filterbank` (`examples/os_filterbank/timeline.py`, calibrated pysim, now its gallery card) and
   `vecunit_mf` (`examples/vecunit_mf/mf_timeline.py`); `vecunit_cg`'s is open. `rt_sounder` has no
   interfaces or calibration page (no kernel of its own), and its documented-numbers test now reads
   all its pages. No page has *How it was built* except `chest_kr`: the prompts were not recorded.
   Open from these pages: cycle counts that only `measured.json` holds (`vecunit_cg`, `vecunit_mf`) have
   no gate; tool versions not recorded for `rt_sounder`'s RTL replay.
5. **Reference section.** Every pattern and block page opens with *Learning objectives* (the skill, 2026-12-18). The generated table, the cited-by counts, pages in the pattern and block
   shapes of the skill for the entries that have none (`state_toy`, `bram_ring`, `ring_stub`,
   `cg_pool`, `rf_blk_delay`); collapse the long walkthroughs (`interleaver`, `markov`, `firblock`,
   `memcpy`) to those shapes; move pages, with redirects.

   Done (2026-12-18): every pattern and block index (20) rewritten in its shape, learning objectives
   first, each citing its page and a test that exists; five new pages (`state_toy`, `bram_ring`,
   `ring_stub`, `rf_blk_delay`, `cg_pool`) with their diagrams, catalog `page:` entries and
   `TOC_EXAMPLES` (state_toy no longer kept out of the corpus); the reference index's tables generated
   from the catalog (`python -m examples.catalog_index`, checked by
   `test_the_reference_index_is_generated_from_the_catalog`). The long walkthroughs were not collapsed:
   their index is the one page in the shape, and the sub-pages stay as the detail behind it, so no page
   moved and no redirect was needed. Not done: the cited-by counts. Pages that name no tool version
   (mm_fir, firblock's resource sweep, vitis_fft's and vecmult's records) say so rather than assume
   2025.1. rf_shot_tx's `rtl.md` was stale against its test constants (273 / 502, writes `0..63`, no
   collision) and is corrected.
6. **`library.md` wiring.** Each block row links its block example; each block example links its
   ledger records; templates listed under *What no block covers*.

   Done (2026-12-18): `library.md`'s table has an *example* column (each block's harness, and the
   showcase designs that use it), and two new rows: the RF shot buffers (`RfShotTx`, `RfShotRx`) and the
   AXI crossbar (measured on `xczu7ev`, the part the no-cost Vivado synthesizes; no records committed).
   Each block page carries a *Records* line generated from its catalog entry's `records`
   (`python -m examples.catalog_index`, checked by `test_a_block_page_links_its_records`); a block with
   none says so. The template (`vecmult`) is listed under *What no block covers*, and the worked designs
   point at the reference index. `StreamFramer` has no example.
7. **Moves out.** Snippets, gates, studies, evaluation; delete the retired folders. Each move updates
   the imports in `tests/`, the guide's links and `docs/examples/diagrams.yaml`. The guide's
   `regmap` links (48) go to `stream_inband` (the host-activated path) or the guide's own pages;
   `stream_inband` links that teach the command-response contract go to `stream_kernel`, those about the
   host-activated path stay. Dropping `vmac` also touches `tests/examples/test_vmac_*.py`,
   `tests/hw/test_extract_vmac.py` (the extractor test needs another fixture),
   `docs/guide/comp_codegen/templating.md` and `tests/mcp/test_knowledge_corpus.py`.

   Done (2026-12-18): the moves. Snippets in `examples/snippets/` (7a); the four RF gates in
   `tests/gates/` (7b); `dse_cg`, `ltbf_cg_mem_dse` and `mimo_cg` in a top-level `studies/` (installed
   by an editable install beside `examples`), `mcp_test` in `evaluation/` (7c). `examples/data` stays:
   it is the Denver scene `aoa_detect` traces, and a showcase should not read from `studies/`.
   `mimo_cg`'s docs pages keep their URL. The system-top digests key on the module's last two parts, so
   the gates kept their recorded keys.

   **The deletions are held for a decision**: every retired folder still carries something.
   - `rf_loopback`: `rt_sounder`'s source mode replays through its RTL; `waveflow/hw/rfdc.py`,
     `waveflow/simulation/rf_tb.py`, the system-top digests and `rf_dut` tests use it.
   - `regmap`: the board-packaging, codegen-check, host-activated and register-map tests (about 15
     files) and `pyproject.toml`'s package data; 17 guide pages link it.
   - `simdcore`, `simdcore_cg`, `simdcore_mf`: `tests/simdcore/` (the frozen SIMD core's own tests).
   - `shared_mem`: deleted (2026-12-19) with its `hist` tests; `timing/aximm.md` now works on memcpy's
     two bundles (`gmem0` reads, `gmem1` writes) through `BoundTrace.aximm_bursts`, and Get started's
     next steps lists memcpy in its place. The host-launched memory-array lowering (`MMArrayReadStmt`)
     lost its only test with it.
   - `vmac`: deleted (2026-12-19) with its tests, including its extractor fixture (the `AXIMMQueue`
     consumer style is superseded by `mm_views`; `test_extract_poly.py` and `test_aximm_queue_stmt.py`
     still cover the extractor). `custom_hooks/complex.md` was rewritten on fir_block's framer (a
     runtime address sent to a `MemRStream`) and fft_corr's conjugate multiply (the complex datapath).
   - `basic_vec`: done (2026-12-19), as a snippet rather than a deletion: the code is the guide's
     vectorization chapter's worked MAC, now `examples/snippets/basic_vec/`; its four docs pages are gone.
   Each needs its dependents re-pointed (a replacement fixture, a page rewritten) or retired with it.
8. **kb and the other skills.** `waveflow kb examples --pattern / --uses` and the MCP equivalent,
   reading the catalog. `tests/mcp/test_knowledge_corpus.py` today keeps `state_toy` *out* of the
   examples list on purpose; it becomes a catalog entry, so that test changes. Each `waveflow-*` skill
   names its entries; `waveflow-start`'s *find the reference* step.
9. **Templates.** The `records.json` format and its test (it loads; under `-m vitis`, csynth agrees
   within the tolerance); `vecmult`'s records moved into it; the complex vector multiply as the first
   new template, written with the skill.

Each stage leaves the tests green (`pytest -m "not vitis and not xsi and not gem5 and not sionna"`) and
the gallery diagrams fresh.

## Open questions

- The tolerance for a template's csynth recheck, and whether post-implementation numbers are required or
  optional.
- Whether to drop the host-activated path (and with it `stream_inband`): later, separately.
