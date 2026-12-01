---
title: The site study, ring and pool
parent: Emitter detection and AoA
nav_order: 11
summary: "The study the paper reports, in progress. 648 designs (516 that fit) of the three-sector ray-traced site at C = 12, in pysim: the ring of slots and a pool of buffers, each with and without catch-up, scored per block -- whether each frequency is occupied in each block, against the golden, and when that answer can no longer change. At full load 116 designs keep the block error within 5% at 80% of the part, and the front of resource level against block delay p99 has three steps: the pool with catch-up holds its fast end (2,728 cycles at 51%), the ring with catch-up the lowest error (0.5% at 77%). Without catch-up no design qualifies at full load. The 10,000-block check and the RTL check are running."
---

# The site study: ring and pool on the per-block metric

**Status: in progress.** The design space is scanned and the selection rule applied (below); the ten best
designs are being re-run at 10,000 blocks, and six of them will be run as RTL against pysim
(`plans/aoa_buffer_pool.md`). Every number on this page is pysim, model v6 (cache `v6`), seeds 1 to 3,
2,000 blocks a seed, unless a row says otherwise. The cycle models it rests on were measured with Vitis HLS,
Vivado and xsim **2025.1** on the `xczu48dr` at 4 ns.

This page gathers what the study reports, in four parts: the data, the two memory designs, the metric, and
the front.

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
  35%** of the (frequency, block) pairs are occupied (seed 1).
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
  it irrelevant.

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
- The pool's end of block is 44 cycles, against the ring's 53.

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
  front of resource level against block delay p99 has at least 3 steps.
- The study takes the **heaviest load that passes**, ring and pool together.

## The front

| load | designs | qualifying at ≤ 50% / 65% / 80% | of those at 80%: ring / pool | front steps | best p99 at ≤ 65% (cycles) | passes |
|---|---|---|---|---|---|---|
| **1.0** | 516 | 30 / 86 / 116 | 71 / 45 | **3** | 2,728 | **yes** |
| 0.75 | 516 | 33 / 112 / 152 | 92 / 60 | 2 | 2,725 | no |
| 0.5 | 516 | 59 / 184 / 226 | 142 / 84 | 2 | 2,692 | no |

**Full load passes**, so it is the study's load. Lighter loads have more qualifying designs but fewer front
steps: the designs without catch-up qualify there and crowd the fast end.

![Resource level against block delay p99 at three loads, the qualifying designs coloured by store and catch-up](images/site_front.png)

*Each point is one design (the mean of three seeds; x jittered by ±0.5 points to separate designs of one
cost). Coloured: block error within 5%; grey: above. Circles are ring designs, triangles pool designs. The
step line is the front of the qualifying designs.*

**By store and catch-up, at full load:**

| store | catch-up | lowest block error (miss + false alarm) | at resource level | qualifying at ≤ 80% | best p99 among them (cycles) |
|---|---|---|---|---|---|
| ring | no | 5.8% (0 + 5.8) | 56% | 0 | -- |
| pool | no | 5.8% (0 + 5.7) | 53% | 0 | -- |
| ring | yes | **0.5%** (0 + 0.5) | 77% | 71 | 6,307 |
| pool | yes | 1.9% (1.9 + 0) | 51% | 45 | **2,728** |

![Block error against resource level at full load, by store and catch-up](images/site_error.png)

What the scan shows:

1. **Catch-up is what makes a design qualify.** Without it the error floor is stale false alarms (an emitter
   that left while its stream's search was out stays reported), the same in ring and pool, and it falls with
   load: 5.8%, 4.7% and 3.6% at 1.0, 0.75 and 0.5.
2. **The ring with catch-up reaches the lowest error,** 0.5% at $R = 8$, but only with the memory that costs.
   With 2 search units it is block-RAM-bound at $R$ = 4 (56%) and 8 (77%), and it is slower: the best ring
   p99 among the qualifying designs is 6,307 cycles at 56%, and 12,214 at the lowest-error design.
3. **The pool with catch-up holds the fast end of the front.** It qualifies at $R$ = 1 or 2, so a design with
   two search units stays at 51% (DSP-bound) with a p99 of 2,728 cycles, 2.3 times faster than the best ring.
   Its errors are the other kind:
   - at $R = 2$ almost no false alarms: the held buffer catches the stale case;
   - about 2% misses, at every $R$. Not yet traced: blocks dropped for want of a buffer are one
     candidate, but at $R = 2$ the pool rarely runs out, so the cause may lie elsewhere.
4. **The front's three steps at full load** are all pool designs with catch-up:

   | resource level | p99 (cycles) | block error | design |
   |---|---|---|---|
   | 28% | 7,759 | 2.6% | 4 banks, 1 search unit, $R = 2$ |
   | 29% | 6,473 | 2.4% | 2 banks, 1 search unit, $R = 2$ |
   | 51% | 2,728 | **4.9%** | 2 banks, 2 search units, $R = 1$ |

   The fastest is just under the bar (1.9% misses, 2.9% false alarms): at $R = 1$ the pool can run out. The
   same design at $R = 2$ has 1.95% error and a p99 of 3,546.

## At RTL: the pool's whole design against pysim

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

**Every count, every decision and the metric's rates are exact**; the p99 is within 9 cycles. Per job:

- **The check unit is 24 cycles faster at RTL** and the search 1: the header read the pool no longer makes.
  pysim had charged the pool the ring's time. From cache v7 the model charges the measured time.
- **A few jobs whose read overlapped the other unit's** finish 15 to 18 cycles sooner at RTL: the framework's
  model of two readers on one memory front, as found before for the ring.
- **4 of the 77 notifications arrive 1 or 2 cycles early** and are not explained; two are a cycle outside the
  gate's bar. They are recorded as residuals.

## What is still running

- **The ten best designs at 10,000 blocks** (`dse/top10.py`; cache `v6/pysim.siteg.b10000.jsonl`): whether
  the block error and p99 settle. In particular, whether the $R = 1$ pool design stays within 5%: if not,
  full load's front drops to two steps.
- **Six of them as RTL against pysim** on the per-block metric. For the pool, the search and check units
  need a pool mode in their HLS bodies: buffer addressing and no header read (the lab, in progress).
- **A known bias in the pool's records.** pysim charges a pool job the ring's measured end-of-job tail,
  which includes the header read the pool does not make. That is a few cycles a job against the pool; the
  lab measures it.
- **The thresholds study**: the capture's arrival threshold and departure ratio are registers, so they can
  be searched in pysim with no synthesis. They will be tuned on seeds 4 to 6 and scored on seeds 1 to 3.
- **Records made before the late-read fix**: the C = 8 study (v3) and the site's v4 and v5 records charge a
  late search less than the RTL does. v6 charges the measured time (`units.SearchUnit.LATE_CYCLES`).

The figures are made by `python -m examples.aoa_detect.dse.plots_site`; the rule by
`python -m examples.aoa_detect.dse.scan --v5`.
