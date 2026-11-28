---
title: The timing
parent: Emitter detection and AoA
nav_order: 6
summary: "The cycle model of every block for the timed simulation, and where each number comes from: calibrated on the xczu48dr platform (the dispatcher and the arbiter at 128 bits, the ring's read port and the crossbar), or analytic from loop counts (the new kernels), to be refitted to RTL. The ring's read port was the finding that shaped the design -- the BRAM window's bus port read at half rate, a block's read taking a whole block period -- and is resolved by a full-rate leaf, measured: a channel's block in 1,233 cycles, the port 88% busy at 1.5 jobs a block. Then the decision time with no contention, and the order in which the timed models are built."
---

# The timing

**Status: under construction.** These are the cycle models the timed simulation will use, at the
[proposed parameters](param.md). Every number says where it comes from:

- **calibrated**: measured at RTL on the `xczu48dr_250mhz_vitis2025_1` platform and filed there;
- **measured elsewhere**: measured on another design, part or clock, used until it is measured here;
- **analytic**: loop trip counts and pipeline depths estimated before synthesis, refitted to RTL later,
  as `examples/cg_pool` did for its worker.

All cycles are at 250 MHz. A block is 2,083 cycles.

## The blocks

### Capture and power detector

**Analytic.** One pipelined loop over the block's sample words at one word a cycle: $C \cdot B = 2048$
words of 512 bits (one channel's 16 antennas for one sample), each written to the ring through port B
and added into its channel's energy. The words arrive at $C\, n_{rx} f_s / 16 = 245.8$ M words/s, so
the loop is **98% busy** and keeps up with no slack to spare. At the block's end: the $C$ comparisons
and up to $C$ one-word notifications, about $C + 8 = 16$ cycles. Port B is untimed in pysim
(`MemSlaveBramWindow.port_b_write` is a method call), so the kernel's own model charges the one word a
cycle ([why it matters](arch.md#two-checks-for-the-timing-model)).

### The ring's read port, over the crossbar

**Calibrated** on `xczu48dr_250mhz_vitis2025_1` (xsim 2025.1, `plans/bram_fullrate_port.md`). This
was the block that decided the design.

- **The half-rate problem, and its fix.** The BRAM window's original bus leaf
  (`waveflow/build/rtl/mm_bram_port.v`) keeps one read in flight and costs two cycles a read word.
  The ring now uses the full-rate leaf, `mm_bram_port_pipe.v` (`MemSlaveBramWindow(...,
  bram_leaf="mm_bram_port_pipe")`): a word a cycle with a registered response, the slave adaptor's
  front keeping two reads outstanding. It closes timing at 4 ns on this part behind a 4-master
  crossbar at 128 and 512 bits ([which leaf](../../guide/interface/axi_mm/slave_views.md#which-leaf)).
- **pysim times it from records.** With the platform as its `calib_dir`, the window loads its leaf's
  measured timing -- a read costs 2 cycles plus a cycle a word, a write 1 plus a cycle a word, one at a
  time, and 1 cycle of turnaround after each -- and the crossbar runs at its measured settings at
  250 MHz (a request 2 cycles to the window, all before it contends; a read beat 1 cycle back;
  [the crossbar page](../../guide/interface/axi_mm/crossbar.md#at-250-mhz-on-xczu48dr)).
- **Measured with the units' readers**: `MemRStream`s at 128 bits, 16-beat bursts, csynth'd for this
  part, each reading a 1,024-word block of the window over the crossbar
  (`tests/build/test_bram_window_contention_xsi.py`). A 16-beat burst repeats every 19 cycles at the
  port: 16 beats, 2 of latency and the 1-cycle turnaround, since the front serves one burst at a time.

| | one channel's block, one reader | port busy at 1.5 jobs a block |
|---|---|---|
| the half-rate leaf, `mm_bram_port` | 2,193 cycles | about 157% |
| the full-rate leaf, `mm_bram_port_pipe` | **1,233 cycles** (pysim 1,228) | **about 88%** |

(From the reader's command to the block's last word; the port's own share is 64 bursts of 19 cycles,
1,216 a block.) **One read takes 0.6 of a block period**, and the port keeps up with 1.5 jobs a block
with some room, where the half-rate leaf could not. With several readers at once the port is shared
burst by burst: two readers starting together finish their blocks at 2,430 and 2,449 cycles, four at
4,824 to 4,881, every one within 0.21% of pysim. The ring is now in 4 banks of 128 bits
([the ring](arch.md#the-ring)), each its own window with this leaf, so readers of channels in
different banks do not share a port: one bank sees about a quarter of the jobs, on average 22% busy at
1.5 jobs a block (more during a burst on its channels). A wider port would still halve a read.

### The units' readers

**Measured, with the window.** A unit reads its block through a memory reader of its own
(`MemRStream`, 16-beat bursts), over the crossbar. The read times above were measured with exactly that
reader at RTL (`tests/build/test_bram_window_contention_xsi.py`), so the reader runs without a residual
of its own: its pysim model with the window's records and the crossbar's settings gives 1,228 cycles for
a block alone against the RTL's 1,233.

### Systolic unit: one search

**The computation is analytic; the read is measured.** In pysim: `SearchUnit`
(`examples/aoa_detect/units.py`), its cycles `systolic_cycles`. The block is read into the unit's
buffer (16 KB), then:

| Step | 8 × 8 array | 16 × 16 array |
|---|---|---|
| Read (above, full-rate port, measured) | 1,228 | 1,228 |
| $\hat{Q}$: the upper tiles of the 16 × 16 Gram, $B + 2A + 1$ cycles each | 3 tiles: 819 | 1 tile: 289 |
| Scan $W = \hat{Q} U$: 16 × 256 outputs, 16 cycles a tile, $2A + 1$ of fill | 64 tiles: 1,041 | 16 tiles: 289 |
| $p_\ell$ and the largest, pipelined behind the scan | 20 | 20 |
| **A search, alone** (pysim) | **3,109 (1.5 blocks)** | **1,826 (0.9 block)** |

At 0.75 searches a block, one 8 × 8 unit would be 112% busy and one 16 × 16 unit 66%: **two 8 × 8
units or one 16 × 16**. (At the half-rate port, ~2,180 cycles a read, they were 146% and 100%.)

### Vector unit: one departure check

**Analytic, behind the measured read.** In pysim: `CheckUnit`. Read-bound: each sample's 16 antennas arrive in 4 words, and $u^H x$ with its square takes
the 16 lanes one cycle a sample, so the computation hides behind the read. A check is the read
plus 20 cycles: **1,249 cycles** alone in pysim (~2,210 at the half-rate port).

### The units together: the bank's port and the header memory

The units alone on the ring, in pysim (`tests/examples/test_aoa_units.py`), each with its reader, on
the crossbar at its measured settings, the windows timed from their records. From a job's start:

| Jobs started together | Each read | The RTL's, measured (one window) |
|---|---|---|
| one | 1,228 | 1,233 |
| two on one bank | 2,425, 2,445 | 2,430, 2,449 |
| four on one bank | 4,819 to 4,879 | 4,824 to 4,881 |
| two, or four, on different banks | 1,228 each | -- |

**A job's time is not its own.** Two jobs on channels of one bank share its port burst by burst, and
each read takes twice as long, four take four times; the same jobs on different banks do not touch.
Which happens depends on which channels are busy at once, which a per-job model of average times cannot
see. The four banks also all hold their headers in one memory, so four jobs on four banks still meet
there: their results leave 5 to 10 cycles apart.

### Controller

**Analytic.** A message in, a table lookup, a message out: about 4 cycles a message (a notification, a
result), with a pipeline latency of about 8. Small against the units, but it serializes every decision.

### Dispatchers and the arbiter

**Calibrated**, at our 128-bit one-word messages, on `xczu48dr_250mhz_vitis2025_1` (Vitis and Vivado
2025.1; the fixture `python -m waveflow.calib.fixtures.stream_blocks`, records under the
platform's `stream_arbiter_task.decision`, read by `waveflow/streams/timing.py`):

| | 2 inputs or workers | 4 inputs or workers |
|---|---|---|
| arbiter, priority: idle cycles a frame | 3 | 3 |
| arbiter, round robin: idle cycles a frame | 3 | 4 |
| dispatcher, first free: a job / a credit | 3 / 4 | 3 / 4 |

The arbiter's 128-bit points were measured for this example (one-burst frames; one-word bursts give the
same gaps). The dispatcher's gaps at 128 bits equal its 32-bit table, so no points were added. The
dispatcher is not needed at one unit a pool.

Inside a composite a decision can cost 2 to 4 cycles less than alone (`timing.py`); the whole design's
gate against RTL is what settles it ([timing a composite](../../guide/timing_model/composites.md)).

## The decision time, with no contention

A search, from the block's arrival to the result message, at the proposed values:

| Step | Cycles |
|---|---|
| The block's end: comparisons and the notification | ~20 |
| Controller and dispatcher | ~10 |
| The unit: read and compute (8 × 8, full-rate port, alone) | 3,109 |
| The arbiter and the controller's test | ~10 |
| **Total** | **~3,150 cycles, 12.6 µs, about 1.5 blocks** |

About 1,870 cycles (0.9 block) with a 16 × 16 array; at the half-rate port it was about 4,100 (2
blocks). An emitter lasts about 5 blocks, so with contention the decision time is a large part
of its life: the timing changes what is detected.

## At the block rate: first numbers

The whole DUT in pysim (`AoaSystem`: the capture, the ring, the controller, the pools on the crossbar,
every stream block and memory timed from the platform's records, the units' compute analytic), on 400
blocks of the timing workload (`timing_workload()`, pulsing included), at one block every 2,083 cycles.
A search's decision time, from its block's last word to the result message:

| Systolic, vector units | Late reads | Median | 90th percentile | Largest |
|---|---|---|---|---|
| 1, 1 | 62 | 7,480 | 13,680 | 23,702 |
| 2, 1 | 0 | 3,165 | 6,276 | 10,840 |
| 2, 2 | 0 | 3,274 | 6,426 | 10,840 |
| 4, 2 | 0 | 3,150 | 4,362 | 6,447 |

(These runs give each of the ring's windows its own crossbar port and use four banks; behind the one
adaptor front the generator builds, and with one 512-bit bank, see [First results](results.md).)
Alone, a search takes 3,144 cycles. This workload asks for 0.78 searches a block, so an
average-rate analysis ([the blocks](#the-blocks)) puts one systolic unit at 116% busy and two at 58%:
two keep up, and the median agrees -- but one search in ten waits two more blocks, and the worst five.
The arrivals come in clusters (the pulsing episodes, the bursts), and while they last the units are far
more than 58% busy. A second vector unit makes it no better (it adds readers on the
same banks); four systolic units take the tail to 1.4 times a search. With one systolic unit, over-full on average,
the queue outlasts the ring: 62 reads came late.

The decisions differ from the golden's even with nothing late: a channel is `pending` while its job runs
(1.5 blocks for a search), so a pulse that ends meanwhile is checked a block later than the golden checks
it, or not at all. That is the timing loss, which step 4 scores against the truth.

## What the timed simulation needs, in order

1. **The capture and power detector**, with the ring (`MemSlaveBramWindow`, port B charged by the
   kernel). Gate: its notifications equal the golden's gate decisions, block by block.
2. ~~**The units**~~, each alone in its harness: **built** (`examples/aoa_detect/units.py`,
   `tests/examples/test_aoa_units.py`). Their results equal the golden's `search` and `depart_stat`, bit
   for bit; their reads reproduce the RTL's contention within 0.3%; an overwritten slot is reported
   late.
3. ~~**The controller**~~, with the pools: **built** (`examples/aoa_detect/controller.py`, the DUT in
   `system.py`, `tests/examples/test_aoa_system.py`). With the blocks paced so that every job is
   answered within its block, its result messages are exactly the golden's decisions, through pools of
   one and of two (the dispatcher and arbiter timed at 128 bits); a search's decision takes 3,144
   cycles alone ([below](#at-the-block-rate-first-numbers)).
4. ~~**The whole**~~, on the timing workload: **run** (`examples/aoa_detect/study.py`,
   `tests/examples/test_aoa_study.py`), scored against the truth with the timing loss and the
   proxies: [First results](results.md).
5. **RTL**: each block's HLS body, csynth, and a gate of the whole against pysim. Until then every
   analytic number above is an estimate.

## Open, before building

- ~~**The read path: a full-rate port.**~~ Built and measured (`plans/bram_fullrate_port.md`): the
  full-rate leaf, the front's outstanding reads, the window's calibrated timing in pysim, its records
  and the crossbar's settings on the platform (above).
- ~~**The dispatcher's and arbiter's points at 128 bits.**~~ Measured (above).
- The crossbar's settings measured at 250 MHz on this part, once a design is on it.
