---
title: "Results: ring and pool"
parent: Emitter detection and AoA
nav_order: 5
summary: "The study the paper reports, in progress. 648 designs (516 that fit) of the three-sector ray-traced site at C = 12, in pysim on the systolic core v2: the ring of slots and a pool of buffers, each with and without catch-up, scored per block -- whether each frequency is occupied in each block, against the golden, and when that answer can no longer change. The selection rule picks load 0.75 (full load's front has two steps). There 149 designs keep the block error within 5% at 80% of the part; the paper's pool at R = 2 has 1.64% at a p99 of 6,596 cycles at 28%, its ring at R = 4 1.73% at 6,672 at 39%; the front's fast end is two designs without catch-up just under the bar. pysim finds the best design in 2.4 to 3.4 times less tool time than the same optimizer at RTL; short RTL traces miss it at 65% and 80%."
---

# The site study: ring and pool on the per-block metric

**Status: in progress.** The design space is scanned on the systolic core v2 and the selection rule applied
(it picks **load 0.75**), the ten best designs checked at 10,000 blocks, and the paper's designs run as the
whole DUT at RTL against pysim at full load (below); at load 0.75 they are next at RTL
(`plans/aoa_buffer_pool.md`). Every number on this page is pysim, model v10 (cache `v10`), load 0.75, seeds 1
to 3, 2,000 blocks a seed, unless a row says otherwise. The cycle models it rests on were measured with
Vitis HLS, Vivado and xsim **2025.1** on the `xczu48dr` at 4 ns.

**What changed on 2026-12-04.** The search unit's systolic engine is now an RTL array (the systolic core v2:
it closes 4 ns, a third of the LUTs, xsim 6.3 times faster), so every result was re-run (model v9). The
resource model now counts the rest of the design (capture, memory reader and writer, controller), measured in
Vivado; with it the 2- and 4-bank pools at $R = 2$ cost the same, full load's front has two steps, and the
rule, applied as written, moves the study from full load to load 0.75. Full load's numbers are kept where they
are the RTL's (*At RTL*, *How far pysim can be trusted*). The same day the capture's word energy became a
registered adder tree (to close 4 ns), one cycle more at every end of block; the space was re-run (model
v10): every delay one cycle longer, every error and every qualification the same, the rule's choice unchanged.

This page gathers what the study reports, in four parts: the data, the two memory designs, the metric, and
the front.

## Key numbers

| | |
|---|---|
| **The two designs** (pysim, load 0.75) | pool, $R = 2$: block error **1.64%**, p99 **6,596** cycles, **28%** of the part; ring, $R = 4$: **1.73%**, **6,672**, **39%** |
| **At equal memory** ($R = 2$, 28%) | the pool **1.64%**, the ring **9.12%** (its reads come back late): the ring needs twice the memory to qualify |
| **pysim against RTL** (whole DUT, xsim 2025.1, full load, core v2) | the paper's three designs **exact** in every count, decision and block-error rate, p99 within 10 cycles; at load 0.75 next |
| **One design, 2,000 blocks** | pysim **10 to 16 s** (the cloud machine's speed varies); RTL **about 0.7 hours** (one search unit; 0.9 h with two), at full load's xsim speed |
| **Calibration**, the whole design | **52 minutes**, measured at C = 12 from empty roots (each device's harnesses, every point); a design search pays 3.2 to 5.1 hours of it, for the block configurations it touches |
| **Synthesis and implementation** | about **8 hours** of every design search, with or without pysim (a 16 × 16 search unit 17 min; a capture variant 8.5 to 14 min) |
| **The optimization replayed** (TPE, 30 runs; every cost measured) | the best design in **15 to 17 tool-hours** with pysim against **37 to 57** at RTL on the full trace (**2.4 to 3.4 times** less); RTL on 200- or 500-block traces misses it at 65% and 80% |
| **Thresholds searched in pysim** | 240 evaluations in about 15 minutes, no synthesis; the derived defaults are at the optimum |

## The paper's two designs

The paper compares **one ring and one pool**, both with catch-up and alike in everything but the memory
(the pool is on the front's small end; the ring is the same build with a ring, the smallest that qualifies): two 512-bit banks, 16 lanes, one search unit and one check unit;
the ring at $R = 4$, the pool at $R = 2$. Beside them, the pool with two search units (the fastest catch-up
design that keeps its error low).
The rest of the space is the exploration that finds them (the front, below); the variants without catch-up
are one result (none qualifies), and the pool's hold depth a note.

| | pool, $R = 2$ | ring, $R = 4$ | pool, $R = 2$, 2 search units |
|---|---|---|---|
| resource level | 28% | 39% | 53% |
| **block error against the golden** (miss + false alarm) | **1.64%** (1.57 + 0.07) | **1.73%** (0.47 + 1.26) | 1.20% (1.17 + 0.02) |
| its range over the three seeds | 1.31 to 2.08% | 1.23 to 2.20% | 0.91 to 1.46% |
| block error against the truth | 2.14% | 2.25% | 1.70% |
| azimuth error, median / p90 (degrees) | 0.96 / 1.75 | 0.96 / 1.75 | 0.96 / 1.75 |
| reported in a sector other than the home one | 0.17% | 0.28% | 0.12% |
| block delay median / p90 / p99 (cycles at 250 MHz) | 60 / 3,103 / **6,596** | 56 / 3,662 / **6,672** | 60 / 2,450 / 4,618 |
| p99's range over the seeds | 6,589 to 6,608 | 6,610 to 6,795 | 4,532 to 4,778 |
| at 10,000 blocks | 1.40%, 6,603 | 1.58%, 6,613 | 0.97%, 4,667 |

*pysim, model v10, load 0.75, seeds 1 to 3, 2,000 blocks each (the last row 10,000). The azimuth leaves out
one block of seed 3 whose reference has no azimuth.*

- **What the detector loses by itself**: the golden, with no hardware delay, against the truth -- 0.51% of the
  occupied blocks missed, none of the empty ones reported present (means of seeds 1 to 3). The rest of the
  error against the truth is what the hardware adds, which is what the error against the golden measures.
- **The two stores err in opposite directions** at almost the same total: the pool misses (a pulsing
  emitter's block it could not hold), the ring false-alarms (a stream it kept active). The pool does it with
  less memory (28% against 39% of the part) and the same delay.
- **The direction** is equally good in all three: a median error of 1 degree, the grid's resolution.
- **At equal memory the pool wins outright**: the ring at the pool's $R = 2$ (the same 28% of the part) has a
  block error of **9.12%** (4.40% missed + 4.72% false alarms; p99 4,210): its slots are overwritten while
  their jobs wait, its reads come back late, and each late read leaves its stream's answer stale. The ring
  needs twice the memory ($R = 4$) to qualify.
- **The fast end of the front is not a catch-up design** at this load (below): the pool with two search
  units and no catch-up, 4.70% at a p99 of 3,490 cycles, just under the bar. With catch-up the same build
  has a quarter of the error (1.20%) at a p99 of 4,618.

## The data: three sectors of a ray-traced site

The workload is the [ray-traced site](workload.md#the-ray-traced-site): the Denver scene traced with Sionna
RT into a pool of 6,422 positions an emitter can be heard from, three sectors of a 16-element array 40 m up,
and **four frequency channels**, so $C = 12$ streams (stream $j = 4s + f$, sector $s$, frequency $f$). One
emitter at a time occupies a frequency, anywhere on the site, and is heard in every sector it has a path to
(2.1 sectors on average); its samples carry each path's delay and its direction through that sector's
steering vector.

- **Traffic.** The timing workload's on/off process per frequency: activations, bursts (2 of the 4
  frequencies at once) and pulsing episodes, scaled by a **load** $s$ that scales the arrivals and keeps
  the durations (`dse.oracle.LOAD_SCAN`). The scan ran loads 1.0, 0.75 and 0.5; at those, **50%, 44% and
  35%** of the (frequency, block) pairs are occupied (seed 1). The study is at **load 0.75** (the rule's
  choice, below).
- **Sector gating** (the `siteg` workloads): an arrival is searched only in the sectors within 3 dB of the
  frequency's strongest. It halves the searches and loses no detection on 1,000 blocks.
- **The reference** is the bit-exact golden run on the same samples: it answers every block with no delay,
  so what a design loses against it is what the hardware loses.

## The two designs: a ring of slots and a pool of buffers

Both write the twelve streams' blocks at two 512-bit words a cycle into the same block RAMs (two banks of
512 bits or four of 256, `n_banks`), and both serve jobs from the same pools of search units (the
covariance and the angular scan, `n_search`, `A` lanes) and check units (`n_check`). They differ in what the
memory promises a job.

| | **The ring** ([architecture](arch.md#the-ring)) | **The pool** (`ring.PoolLayout`) |
|---|---|---|
| The memory | $R$ slots, each one block of every stream, overwritten in turn | the same memory cut into one-stream buffers: 16 / 32 / 64 at $R$ = 1 / 2 / 4 |
| A notified block | is safe for $R - 1$ block periods, then overwritten | holds its buffer until its job is answered |
| Overload shows as | a **late read**: the header no longer names the job's block; the job is lost | a **drop** at the front: no buffer free, the block is not kept, the stream's state unchanged |
| The credit | a separate count (`n_cred` 4 or 16) | the buffer itself |
| A header | written first, read last | none: a held buffer is never written |
| Its cost | the same block RAM at equal $R$ (`space.ring_ramb36`) | |

**Catch-up** is the same idea in both. While a stream's search is out, its later blocks are not searched
(the stream is *pending*). When the answer arrives, the result may already be stale: an emitter that left
during the search is still reported present. With catch-up, the capture looks back for the first block in
which the stream crossed the threshold the answer is watching, and notifies from there:

- **the ring** looks through its last $R$ slots;
- **the pool** holds that one block's buffer while the stream is pending, and frees it if the answer makes
  it irrelevant. A stream caught up at a block's end may hold that block too: it comes after the new job's
  block and is still in its buffer. (Without that, a pulsing emitter lost a block at each catch-up: the
  model v6 had this gap; it is traced in `plans/aoa_buffer_pool.md`.)

**The design space** is 432 ring designs and 216 pool designs, of which 336 and 180 fit the part (516 in
all):

- `n_banks` 2 or 4;
- `A` 8 or 16 lanes;
- `n_search` and `n_check` 1, 2 or 4 each;
- `R` 2, 4 or 8 for the ring and 1, 2 or 4 for the pool;
- `n_cred` 4 or 16 (the ring only);
- catch-up on or off.

A design's **resource level** is its largest fraction of any one resource of the `xczu48dr`. Here that is
DSPs (set by the search units) or block RAM (set by $R$).

**At RTL** so far (Vivado 2025.1, out of context at 4 ns; `plans/aoa_buffer_pool.md`, *At RTL*):

- The pool's capture closes at 4 ns at $R$ = 1 and 2, with and without catch-up (WNS +0.17 to +0.44 ns).
  Catch-up costs about 1,300 to 1,700 LUTs and no block RAM.
- The pool's end of block is 45 cycles, against the ring's 54 (with the capture's registered energy tree, a cycle more each).

## The metric: a per-block answer, and when it is final

The event metric of the earlier pages (an emitter detected or not, and its decision time) is replaced by
one that scores what the detector says about **every frequency in every block** (`score.py`:
`block_answers`, `block_truth`, `stream_commit_cycles`, `score_blocks`).

- **The answer.** For each frequency and block: is an emitter present? A stream is active from the block of
  its arrival decision to the block of its departure decision. A frequency is present if any of its three
  streams is, reported in the active sector with the largest SNR estimate, with that sector's azimuth plus
  its yaw (0, 120 or 240°).
- **Block error** = **miss rate** (over the occupied blocks) + **false-alarm rate** (over the empty ones),
  against the golden's answers. The two rates are summed rather than counted together, so the measure does
  not depend on how many blocks are occupied.
- **Block delay**, for each correctly present block: from the block's last sample to the moment its answer
  is **committed**, i.e. can no longer change. That is:
  - the block's end of block, if no job of its stream is out;
  - the answer of the job it waits on, if one is.

  A frequency commits with its last sector. The study ranks on the **p99**.

Both are computed against the truth as well (for the detector's own accuracy) and carry the azimuth error;
the hardware is ranked against the golden.

**The selection rule** (`dse.scan.RULE_V5`):

- A design **qualifies** if its block error is within **5%**, averaged over seeds 1 to 3.
- A load **passes** if at least 20 designs qualify at each resource level of 50%, 65% and 80%, and the
  front of resource level against block delay p99 has at least 3 steps. A step must be faster than the one
  before by at least half a cycle: two designs of one timing (an extra check unit) differ in the mean p99 by
  float rounding only, and the count had taken them for two steps (fixed 2026-12-04).
- The study takes the **heaviest load that passes**, ring and pool together.

## The front

| load | designs | qualifying at ≤ 50% / 65% / 80% | of those at 80%: ring / pool | front steps | best p99 at ≤ 65% (cycles) | passes |
|---|---|---|---|---|---|---|
| 1.0 | 516 | 30 / 87 / 117 | 72 / 45 | 2 | 4,424 | no |
| **0.75** | 516 | 30 / 109 / 149 | 92 / 57 | **3** | 2,847 | **yes** |
| 0.5 | 516 | 67 / 192 / 234 | 141 / 93 | 4 | 2,729 | yes |

**Load 0.75 is the study's load**: the heaviest that passes. Full load has enough qualifying designs but a
front of two steps -- the pool at $R = 2$ with one search unit (28%, 6,598 cycles) and the pool at $R = 1$ with
two (53%, 4,424). Under model v8 and the resource model before 2026-12-04 it had three (the 4-bank pool sat at
27.6%, the 2-bank at 28.0%); with the rest of the design counted, both cost 28.0% (DSP-bound), and the rule,
applied as written, moves to the next load.

![Resource level against block delay p99 at load 0.75, the qualifying designs coloured by store and catch-up](images/site_front.png)

*Load 0.75. Each point is one design (the mean of three seeds; x jittered by ±0.5 points to separate designs of one
cost). Coloured: block error within 5%; grey: above. Circles are ring designs, triangles pool designs. The
step line is the front of the qualifying designs.*

**By store and catch-up, at load 0.75:**

| store | catch-up | lowest block error (miss + false alarm) | at resource level | p99 there (cycles) | qualifying at ≤ 80% | fastest qualifying p99 |
|---|---|---|---|---|---|---|
| ring | no | 4.70% (0.01 + 4.69) | 55% | 3,505 | 20 | **2,847** |
| pool | no | 4.70% (0.01 + 4.69) | 53% | 3,490 | 12 | 3,490 |
| ring | yes | **0.65%** (0.02 + 0.63) | 76% | 13,474 | 72 | 5,926 |
| pool | yes | 1.20% (1.17 + 0.02) | 53% | 4,618 | 45 | 4,419 |

![Block error against resource level at load 0.75, by store and catch-up](images/site_error.png)

What the scan shows:

1. **Without catch-up a design qualifies only just.** Its error is stale false alarms (an emitter that left
   while its stream's search was out stays reported): 4.7% at best, the same in ring and pool, against 5.8% at
   full load, where none qualifies. But it is fast -- no stream waits on a catch-up -- so at this load these
   designs make the front's fast end, under the bar by 0.1 to 0.3 points.
2. **The ring with catch-up reaches the lowest error,** 0.65% at $R = 8$, but only with the memory that
   costs: with 2 search units it is block-RAM-bound at $R$ = 4 (55%) and 8 (76%), and slower -- its fastest
   qualifying design has a p99 of 5,926 cycles, its lowest-error design 13,474.
3. **The pool with catch-up is the small end and the safe fast design.** It qualifies at $R$ = 1 or 2, so
   with two search units it stays at 53% (DSP-bound): 1.20% error at a p99 of 4,618 cycles at $R = 2$, a
   quarter of the error of the fast end at a third more delay. Its errors are misses, not false alarms
   (below).
4. **The front's three steps:**

   | resource level | p99 (cycles) | block error | design |
   |---|---|---|---|
   | 28% | 6,596 | 1.64% | pool, catch-up, 2 banks, 1 search unit, $R = 2$ (the paper's) |
   | 53% | 3,490 | **4.70%** | pool, no catch-up, 2 search units, $R = 2$ |
   | 55% | 2,847 | **4.86%** | ring, no catch-up, 2 search units, $R = 4$, 4 credits |

   The two fast steps are within 0.3 points of the bar, and over it on some seeds at 10,000 blocks (below):
   the front's fast end is fragile. Without them the fast step is the pool with catch-up at $R = 1$ (53%,
   4,419, 3.73%).

## The ten best at 10,000 blocks

Five times longer, the same seeds, load 0.75 (`dse/top10.py`; block error against the golden, p99 in
cycles):

| design | resource level | 2,000 blocks | 10,000 blocks (miss + false alarm) | its range over the seeds |
|---|---|---|---|---|
| pool, catch-up, 1 search unit, $R = 2$ (the paper's) | 28% | 1.64%, 6,596 | 1.40% (1.36 + 0.04), 6,603 | 1.11 to 1.85% |
| pool, catch-up, 4 banks, 1 search unit, $R = 2$ | 28% | 1.85%, 7,787 | 1.59% (1.54 + 0.05), 8,070 | 1.24 to 2.04% |
| ring, catch-up, 1 search unit, $R = 4$ (the paper's) | 39% | 1.73%, 6,672 | 1.58% (0.51 + 1.07), 6,613 | 1.35 to 1.99% |
| pool, catch-up, 2 search units, $R = 2$ | 53% | 1.20%, 4,618 | 0.97% (0.95 + 0.02), 4,667 | 0.77 to 1.33% |
| pool, catch-up, 2 search units, $R = 1$ | 53% | 3.73%, 4,419 | 3.62% (1.24 + 2.38), 3,931 | 3.35 to 3.95% |
| pool, **no catch-up**, 2 search units, $R = 2$ | 53% | 4.70%, 3,490 | 4.46% (0.02 + 4.44), 3,597 | 4.11 to **5.02%** |
| ring, catch-up, 2 search units, $R = 4$ | 55% | 0.93%, 6,022 | 0.82% (0.02 + 0.80), 5,657 | 0.70 to 1.05% |
| ring, **no catch-up**, 2 search units, $R = 4$, 4 credits | 55% | 4.86%, 2,847 | 4.71% (0.19 + 4.52), 2,920 | 4.46 to **5.19%** |
| ring, catch-up, 2 search units, $R = 8$ | 76% | 0.65%, 13,474 | 0.45% (0.01 + 0.44), 12,454 | 0.31 to 0.66% |

(The tenth, the ring without catch-up with 16 credits, has the pool's numbers to the hundredth: 4.46%, 3,618.)
At this load every error falls a little with the length -- the first 2,000 blocks of each seed are slightly
harder -- and the order is unchanged. The two fast designs without catch-up stay under the bar on the mean of
the three seeds, but each crosses it on one seed (5.02%, 5.19%): they qualify by a margin the seeds do not
settle. The designs with catch-up are well inside it.

## The pool's hold depth: error against delay

Why do the pool's designs miss about 1%, while the ring's report about 1% false alarms? Both come from
**pulsing emitters**, whose energy switches on and off every block. Each switch needs a job (a search, then a
check, ...), and a stream's jobs cannot keep up with that, so the chain of jobs falls behind and eventually
skips a block; which block it skips decides the kind of error. The pool can hold more than one block per
stream while it waits (a chain of up to K, `capture._CaptureStage.pool_holds`; a pysim study, the design is
K = 1). The pool at $R = 2$ with two search units, load 0.75:

| K held blocks | block error | miss | false alarm | delay p90 | delay p99 (cycles) |
|---|---|---|---|---|---|
| **1 (the design)** | 1.20% | 1.17% | 0.02% | 2,450 | 4,618 |
| 2 | 0.92% | 0.03% | 0.89% | 2,460 | 7,939 |
| 4 | 0.72% | 0.04% | 0.69% | 2,468 | 13,464 |
| 8 | 0.56% | 0.12% | 0.44% | 2,550 | 22,596 |

More holds let the chain fall further behind before it skips anything: the error falls and the p99 grows,
while the p90 barely moves (only the pulsing emitters' blocks wait). The hold depth plays the role of the
ring's $R$: at about 0.7% error the pool at K = 4 has the ring's delay (13,464 against the ring at $R = 8$,
13,474, which reaches 0.65%) at 53% of the part against 76% -- in the model; a K above 1 is not built in HLS.

## The thresholds: searched with no synthesis

The capture's two energy thresholds -- the arrival threshold (set by the gate's false-alarm target,
`pfa_gate`) and the departure threshold relative to it (`depart_gate_ratio`) -- are registers the host
writes. A new pair needs no csynth, no implementation and no calibration: it is a pysim run. The study tuned
them on seeds 4 to 6 and scored the choice on seeds 1 to 3, fixed before tuning, against the **truth** (the
golden moves with the thresholds, so it cannot be the reference): a grid of five arrival targets (1e-4 to
1e-2) by five ratios (0.96 to 1.04), three designs, 240 runs in about 15 minutes on four cores, at load 0.75
(`dse/thresholds.py`).

| design | ratio 0.96 | 0.98 | **1.0** | 1.02 | 1.04 |
|---|---|---|---|---|---|
| pool, 2 search units, $R = 2$ | 8.46% | 1.70% | 0.90% | 0.91% | 0.92% |
| pool, 1 search unit, $R = 2$ | 8.56% | 1.92% | 1.15% | 1.18% | 1.20% |
| ring, 2 search units, $R = 4$ | 8.44% | 1.61% | 0.78% | 0.78% | 0.79% |

*Block error against the truth on the tuning seeds, at the default arrival target (1e-3).*

- **The departure threshold must not go below the arrival one.** The arrival threshold is only 3.7% to 5.9%
  above the noise's mean energy, so at a ratio of 0.96 the departure threshold is within 1% of it: a block of
  noise alone often fails to fall below it, and a stream stays active for blocks after its emitter has gone
  -- false alarms. Above 1 the surface is flat.
- **The arrival target matters little** from 1e-4 to 3e-3, and costs at 1e-2 (more searches: 1.27% against
  0.90% for the pool with two search units).
- **On the held-out seeds the tuned pairs equal the defaults**, which were derived from the false-alarm
  targets: 1.76% against 1.70% (pool, 2 search units), the default itself (pool, 1 search unit: 2.14%), 1.41%
  against 1.44% (ring). The defaults sit on the flat part.

The study's point is the method: a setting the hardware takes at run time is explored in pysim alone, a
quarter of an hour for 240 evaluations, where each RTL evaluation would be most of an hour of xsim.

## At RTL: the paper's designs against pysim

**On the systolic core v2, at full load** (the lab, 2026-12-03; Vitis HLS / Vivado / xsim **2025.1**,
`xczu48dr` at 4 ns; `plans/aoa_buffer_pool.md`, *The study on the systolic core v2*; record
`examples/aoa_detect/dut_rtl_core_v2.json`, gated by `tests/examples/test_aoa_dut_core_v2.py`). The paper's
three designs, 1,000 blocks of full load, seed 1, against pysim at the same pacing; run before the study
moved to load 0.75, where they are next. Re-run the same day with the capture's registered energy tree (every
notification a cycle later in both).

| | pool, $R = 2$ | ring, $R = 4$ | pool, $R = 2$, two search units |
|---|---|---|---|
| notifications (RTL = pysim) | 939 | 948 | 951 |
| search / check jobs | 474 / 465 | 480 / 468 | 479 / 472 |
| decisions (the same set) | 928 | 932 | 938 |
| block error against the golden, RTL = pysim | **1.429%** | **1.196%** | **1.111%** |
| block delay median, RTL = pysim | 60 | 56 | 60 |
| p90, RTL / pysim | 2,694 / 2,709 | 4,211 / 4,206 | 2,454 / 2,450 |
| **p99, RTL / pysim** | **6,573 / 6,567** | **6,613 / 6,610** | **4,706 / 4,712** |
| xsim for the run (2,125,060 cycles) | 1,230 s | 1,240 s | 1,636 s |

- **Exact in every count, every decision, both rates and the median, in all three**; the p99 within 10
  cycles, the p90 within 16. Per job, a few answers differ by up to tens of cycles (two readers on one memory
  front, the controller over bursts of messages), not enough to move a decision.
- **xsim is 6.3 to 6.5 times faster than on the HLS core** at full load (1,230 s against 7,711 s for the
  pool), three runs side by side on the lab's 8 cores.

**Earlier, on the HLS core: the pool's whole design** (model v7). The lab ran the whole DUT with the pool at RTL (Vitis HLS, Vivado and xsim **2025.1**, `xczu48dr` at 4 ns;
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

## What each step costs at C = 12

Vitis HLS, Vivado and xsim **2025.1** on the lab machine (8 cores), pysim on one core of the cloud machine:

| Step | Time | Per | Source |
|---|---|---|---|
| **pysim**, one design, 2,000 blocks | **10 to 16 s** (median over the 516 designs at load 0.75: 10.0 s in the v9 runs, 15.7 s in v10's, four at once on the cloud machine's 4 cores; alone today 13 to 15 s -- the machine's speed varies between sessions) | design | caches v9, v10 |
| pysim, the whole space (516 designs × 3 seeds × 2,000 blocks) | 4.4 to 7.2 hours of CPU, 1.1 to 1.8 hours on 4 cores | sweep | caches v9, v10 |
| **RTL simulation**, the whole DUT, 2,000 blocks (4.17 million cycles), one 16 × 16 search unit | **about 0.7 hours** of xsim (1,784 cycles a second at full load) | design | `dut_rtl_core_v2.json` |
| the same, two 16 × 16 search units / four | 0.9 / 1.3 hours (1,359 / about 920 cycles a second) | design | fitted to the three runs, a base and a share per unit (`dse/replay_site.py`) |
| the same at light load (load 0.25, one search unit) | 4,377 cycles a second | design | `c12_costs.json` (`cal_dut`) |
| building a search unit (csynth and out-of-context implementation), 16 × 16 / 8 × 8 | **17 minutes** / 9 minutes (1.0 hour / 23 minutes on the HLS core) | once | `c12_costs.json` |
| building a capture variant | 8.5 to 14 minutes | block configuration | `capture_impl.json` |
| building the check unit, the controller, a dispatcher, the crossbar | 3 to 8 minutes each | block configuration | `c12_costs.json` |
| **calibrating** each device (its harnesses through `compare`) | 0.5 to 23 minutes a device; **every device, 52 minutes** (plus 5 for a whole-DUT check) | block configuration | `c12_costs.json` |

Every row is Vitis HLS, Vivado or xsim 2025.1 on the lab machine (`examples/aoa_detect/c12_costs.py`, from
empty build roots on the idle machine; the full-load xsim runs three side by side on its 8 cores). So one
design costs about **150 to 250 times more** at RTL than in pysim (0.7 hours against 10 to 16 seconds at one search unit).
Both pay the blocks' builds; the pysim arm pays each block's calibration once.

**The xsim speed is full load's.** xsim slows as the jobs grow (4,377 cycles a second at load 0.25, 1,784 at
full load); at load 0.75 it has not been measured, so the replay below charges full load's -- slightly more
than load 0.75's would be, which favours the pysim arm a little. Measuring it is next (the lab).

## The optimization, replayed: RTL against pysim

The same black-box optimizer (Optuna's TPE) searches the site's space twice: once measuring each design at
RTL, once in pysim (`dse/replay_site.py`, the method of [the earlier study's replay](optimizer.md)). Both
start with nothing built; each trial is one design; every step is charged its tool time
([the costs above](#what-each-step-costs-at-c--12)), one tool at a time. The objective is the rule's: the
lowest block delay p99 with a block error of at most 5%, at a resource level of at most 50%, 65% or 80%. The
arms that explore on something other than the full RTL trace end by confirming their five best designs at
RTL on 2,000 blocks, charged to them. 30 runs of 150 trials per arm and level. pysim stands in for RTL's
numbers ([below](#how-far-pysim-can-be-trusted-here)), at RTL's cost; load 0.75, seed 1 throughout.

![The share of runs whose pick is within 5% of the best, against tool time, at three resource levels](images/replay_site_v10_siteg_load0.75.png)

| arm | at ≤ 50%: tool hours, runs finding the best | at ≤ 65% | at ≤ 80% |
|---|---|---|---|
| **pysim, TPE**, then 5 confirmed at RTL | **15.1 h**, 100% | **16.2 h**, 93% | **16.5 h**, 97% |
| pysim of the whole space, then 5 confirmed | 18.6 h, yes | 21.3 h, yes | 21.8 h, yes |
| RTL, 2,000 blocks | 36.9 h, 100% | 51.9 h, 93% | 56.5 h, 97% |
| RTL, 500 blocks, then 5 confirmed | 19.4 h, 80% | 25.4 h, **0%** | 26.6 h, **0%** |
| RTL, 200 blocks, then 5 confirmed | 15.4 h, 83% | 17.8 h, **0%** | 18.2 h, **0%** |
| RTL, 2,000 blocks, random search | 32.4 h, 43% | 50.3 h, 33% | 59.4 h, 33% |

*Median tool hours per run (serial), and the share of the 30 runs whose pick at RTL is the best design at that
level (seed 1's best: the paper's pool at 50%; at 65% and 80% the pool with two search units without
catch-up).*

- **pysim finds the best design in 2.4 to 3.4 times less tool time** than the same optimizer at RTL on the
  full trace. Its simulation is 0.2 to 0.3 hours of the 15 to 17; the rest is synthesis (about 8 hours, the same in
  every arm), calibration (3.2 to 3.8 hours) and confirming five designs at RTL (3.4 to 4.5 hours). Every
  cost is measured at C = 12 on the core v2 (`c12_costs.json`, `dut_rtl_core_v2.json`); xsim at full load's
  speed (above).
- **Short RTL traces mislead, now in the other direction.** At 65% and 80% the best design is the pool
  without catch-up at 4.92% on seed 1's 2,000 blocks; on its first 200 or 500 blocks it is at 6.4% and 7.0%, so
  the short-trace arms reject it and settle on the pool with catch-up, 32% slower in p99. On 200 and 500 blocks
  they never find the best at 65% and 80%. (At full load it was the opposite: designs inside the bar on 200
  blocks and over it on 2,000.)
- **Sweeping the whole space in pysim** costs little more than TPE (19 to 22 hours, 216 to 480 designs
  simulated) and answers every level at once.
- At 65% and 80%, two and one of the 30 runs miss the best in the pysim and full-RTL arms alike (the same
  optimizer seeds): they settle on the pool with catch-up at $R = 1$. That is the optimizer's miss, not the
  measurement's.

The pysim arm's advantage grows with the trace: a design costs about 10 seconds in pysim and most of an hour
or more at RTL, so the RTL arm can afford few long traces, and short ones can mislead it. Note also that the
best design here is 0.08 points under the bar on seed 1: the replay finds what the rule asks for, and the
rule's 5% is a sharp edge.

## How far pysim can be trusted here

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
- **pysim ranks the designs as the RTL does** (Spearman 1.0 on p99 and on loss over the five ring designs).
- **At load 0.75 nothing has been run at RTL yet**: the paper's designs and the front's fast end are next.

**The resource model against Vivado** (the paper's three DUTs out of context at 4 ns, Vivado 2025.1,
`examples/aoa_detect/dut_impl.json`): since 2026-12-04 the model counts the rest of the design (17,555 LUT,
23,287 FF, 64 DSP: the capture, the memory reader and writer, the controller, measured), and is within 5% of
Vivado in LUT, FF and DSP; block RAM is 5.5 to 8.5% low. The designs are DSP- or block-RAM-bound, so the
resource axis moves little: the pool with two search units from 51% to 53%.

**Timing at 4 ns** (the same runs): the pool closes (WNS +0.279 ns), the pool with two search units closes
(+0.137 ns), the ring missed by 69 ps -- four endpoints in its capture's word-energy sum (16 antennas'
re² + im² in one cycle). With that sum in a registered, balanced adder tree (the lab, 2026-12-04; values
bit-exact, one cycle more at each end of block): the pool **+0.206 ns**, the ring **+0.049 ns**, the pool with
two search units +0.137 ns (its worst path a search unit). The energy is on no DUT's top-10 paths; the ring's
worst paths are now its memory (a write strobe into a 7-deep cascade of block RAM). Accepted at +0.049 ns; a
synthesis option (`-max_bram_cascade_height 4`) is being tried by the lab.

## What is next

- **Deferred until publication** (the user's decision, 2026-12-04; `plans/prompts/aoa_lab_rtl_l075.txt`): the
  paper's designs and the front's fast end at RTL at load 0.75 against pysim, and xsim's speed at that load for
  the replay, run once on the Waveflow of the day.
- **The ring's memory at 4 ns**: the block-RAM cascade-height trial (above), deferred with the runs.
- **The agentic study on the site** (`plans/aoa_site_replay.md`, `docs/evaluation/agentic_dse/`): the tables
  are rebuilt at load 0.75 on model v10.
- **Records made before the corrections**: the C = 8 study (v3), the site's v4 to v8 records, and v9 (before the
  capture's registered energy tree), kept for the comparison.

The figures are made by `python -m examples.aoa_detect.dse.plots_site`; the rule by
`python -m examples.aoa_detect.dse.scan --v5`.
