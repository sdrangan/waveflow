---
title: History of the site study
parent: Emitter detection and AoA
nav_order: 7
summary: "How the site study's models, load and numbers got to where the results page states them: the move to the systolic core v2 and the registered energy tree (2026-12-04), why the study runs at load 0.75, the whole DUT on the earlier HLS core, and how far pysim was trusted there. For anyone checking an old record against today's; the current numbers are on the results page."
---

# History of the site study

The [results](site_study.md) state where the study is now. This page keeps how it got there, taken
from earlier versions of that page: the models were renamed v1 to v10 as each correction landed, and
records made under the older ones are kept in `examples/aoa_detect/` for comparison
(`plans/aoa_buffer_pool.md` has the full record).

## What changed on 2026-12-04

The search unit's systolic engine is now an RTL array (the systolic core v2:
it closes 4 ns, a third of the LUTs, xsim 6.3 times faster), so every result was re-run (model v9). The
resource model now counts the rest of the design (capture, memory reader and writer, controller), measured in
Vivado; with it the 2- and 4-bank pools at $R = 2$ cost the same, full load's front has two steps, and the
rule, applied as written, moves the study from full load to load 0.75. Full load's numbers are kept where they
are the RTL's (*At RTL*, *How far pysim can be trusted*). The same day the capture's word energy became a
registered adder tree (to close 4 ns), one cycle more at every end of block; the space was re-run (model
v10): every delay one cycle longer, every error and every qualification the same, the rule's choice unchanged.

## Why the study moved from full load to load 0.75

Full load's front has two steps today. Under model v8 and the resource model before 2026-12-04 it had three (the 4-bank pool sat at
27.6%, the 2-bank at 28.0%); with the rest of the design counted, both cost 28.0% (DSP-bound), and the rule,
applied as written, moves to the next load.

## xsim on the HLS core

- **xsim is 6.3 to 6.5 times faster than on the HLS core** at full load (1,230 s against 7,711 s for the
  pool), three runs side by side on the lab's 8 cores.

## At RTL on the HLS core: the pool's whole design (model v7)

The lab ran the whole DUT with the pool at RTL (Vitis HLS, Vivado and xsim **2025.1**, `xczu48dr` at 4 ns;
`plans/aoa_buffer_pool.md`, *At RTL: the pool's whole DUT*; harness `examples/aoa_detect/dut_rtl.py`, which
takes any design of the space). For that, the search and check units gained a pool mode: they address a
block by its buffer and read no header. The ring's builds are unchanged, byte for byte over 1,282 generated
files, and the pool's units are 126 to 672 LUTs smaller.

Two designs: $R = 2$, two banks of 512 bits, 16 lanes, one search and one check unit, with and without
catch-up; 200 blocks of load 0.25, seed 1.

| | without catch-up | with catch-up |
|---|---|---|
| notifications and answers, RTL = pysim | 77 / 77 | 77 / 77 |
| decisions, RTL = pysim | 75, the same set | 75, the same set |
| miss and false-alarm rates against the golden, RTL = pysim | 0, 0.65% | 0, 0 |
| block delay p99, RTL / pysim (cycles) | 4,181 / 4,190 | 4,197 / 4,205 |
| xsim time for the run (458,660 cycles) | 395 s | 392 s |

**Every count, every decision and the metric's rates are exact**; the p99 is within 9 cycles as first measured, and within 1.2 cycles once the RTL's commit is taken where pysim stamps it (the controller's state message; the lab's re-pin under v7). Per job:

- **The check unit is 24 cycles faster at RTL** and the search 1: the header read the pool no longer makes.
  pysim had charged the pool the ring's time. From cache v7 the model charges the measured time.
- **A few jobs whose read overlapped the other unit's** finish 15 to 18 cycles sooner at RTL: the framework's
  model of two readers on one memory front, as found before for the ring.
- **4 of the 77 notifications arrive 1 or 2 cycles early** and are not explained; two are a cycle outside the
  gate's bar. They are recorded as residuals.

## Trust, on the HLS core (models v6 to v8)

**On the systolic core v2** (models v9 and v10; above): the paper's three designs at full load are exact at RTL in
every count, decision and block-error rate, with the p99 within 10 cycles. Before, on the HLS core:

| | designs | outcome (results, losses or block rates, counters) | p99, RTL against pysim |
|---|---|---|---|
| exact | 5 of 7 (ring 1 to 3, both pool; 500 or 200 blocks) | identical | within 13 cycles (about 0.1%) |
| a late search charged a whole search (ring, $R = 2$) | 1 | 86 missed in pysim against 47 | -- |
| three units reading at once (ring, two banks) | 1 | 31 missed against 29; 440 notifications against 444 | +3.6% |

- **The late search** was a modelling error: the unit skips the scan on a late read. With its measured time
  (from v6), pysim gives that design's RTL results exactly.
- **Three readers at once** is the framework's model of the shared memory front: with two readers it is
  within a few cycles, with three it finishes the last read about 200 cycles late. Framework code, not fixed;
  it matters most for designs with many units.
- **At full load on the HLS core** (models v7 and v8, 1,000 blocks; `plans/aoa_buffer_pool.md`, *At RTL: the
  paper's two designs* and *Model v8 at RTL*): five designs exact in every count, decision and block-error
  rate, the p99 within 10 cycles, two of them parting on a knife edge of one or two notifications in 900; the
  pool at $R = 1$ with two search units exact. On the core v2 the ring's knife edge falls on the same side in
  RTL and pysim.

## Timing at 4 ns: before the registered energy tree

**Timing at 4 ns** (the same runs): the pool closes (WNS +0.279 ns), the pool with two search units closes
(+0.137 ns), the ring missed by 69 ps -- four endpoints in its capture's word-energy sum (16 antennas'
re² + im² in one cycle). With that sum in a registered, balanced adder tree (the lab, 2026-12-04; values
bit-exact, one cycle more at each end of block): the pool **+0.206 ns**, the ring **+0.049 ns**, the pool with
two search units +0.137 ns (its worst path a search unit). The energy is on no DUT's top-10 paths; the ring's
worst paths are now its memory (a write strobe into a 7-deep cascade of block RAM). Accepted at +0.049 ns; a
synthesis option (`-max_bram_cascade_height 4`) is being tried by the lab.

## What was next on 2026-12-04

- **Deferred until publication** (the user's decision, 2026-12-04; `plans/prompts/aoa_lab_rtl_l075.txt`): the
  paper's designs and the front's fast end at RTL at load 0.75 against pysim, and xsim's speed at that load for
  the replay, run once on the Waveflow of the day.
- **The ring's memory at 4 ns**: the block-RAM cascade-height trial (above), deferred with the runs.
- **The agentic study on the site** (`plans/aoa_site_replay.md`, `docs/evaluation/agentic_dse/`): the tables
  are rebuilt at load 0.75 on model v10.
- **Records made before the corrections**: the C = 8 study (v3), the site's v4 to v8 records, and v9 (before the
  capture's registered energy tree), kept for the comparison.

The figures are made by `python -m examples.aoa_detect.dse.plots_site`; the rule by
