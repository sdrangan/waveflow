---
title: First results
parent: Emitter detection and AoA
nav_order: 7
summary: "The whole design in pysim on 2,000 blocks of the timing workload, at eleven design points, scored against the truth. The timing loss is large and is not a queueing delay: a channel is pending while its job runs, and a new emitter following the last within a block or two is missed. The search's length, the departure checks' queue and the ring's port decide it, not the number of units. A 512-bit ring in one bank with a 16 x 16 array cuts the timing misses from 262 to 41, and adding units then makes it worse. Four proxies for the decision time -- the job alone, an average-rate queue, a queue fed by the real arrival times, and pysim -- disagree in both directions, and none of the three without pysim predicts a single missed emitter."
---

# First results

**Status: first runs.** One workload and seed, the units' computation analytic (`timing.md`), so the
numbers are the model's until the units are synthesized. They are enough to say what matters.

**The run.** The whole DUT in pysim (`AoaSystem`, `examples/aoa_detect/system.py`): the capture, the
ring, the controller and both pools on the crossbar, every memory and stream block timed from the
`xczu48dr_250mhz_vitis2025_1` records (Vitis and Vivado 2025.1). It ran on 2,000 blocks (16.7 ms of
signal) of the timing workload (`timing_workload(seed=1)`: emitters on the ground out to 5 km, the
on/off process, the bursts and the pulsing episodes), at one block every 2,083 cycles. That is
**1,852 emitters**. About 20 seconds a design point:

```bash
python -m examples.aoa_detect.study --blocks 2000 --A 8 --banks 4 --points 1,1 2,1 2,2 4,2
```

Each run is scored against the truth log ([what is measured](problem.md#what-is-measured)), and the
same samples go through the float and fixed-point goldens, so each miss has a cause
([the loss split](param.md)). The fixed-point golden detects every emitter above 10 dB per element,
and 90% at −12.2 dB. Every point here has **no false alarms**, 8 to 17 early stops, a median angular
error of 1.14°, and no dropped notifications.

## The design points

| Array | Ring | Systolic, vector | Late reads | Timing misses | Detected above 10 dB | Search decision: median, p90, max | Detection latency: median, p90 |
|---|---|---|---|---|---|---|---|
| 8 × 8 | 4 × 128 bits | 1, 1 | 121 | 654 | 0.648 | 9,319, 16,465, 24,880 | 8,647, 14,615 |
| 8 × 8 | 4 × 128 | 2, 1 | 0 | 308 | 0.861 | 3,154, 6,263, 10,580 | 3,310, 6,423 |
| 8 × 8 | 4 × 128 | 2, 2 | 0 | 292 | 0.864 | 3,158, 6,263, 10,448 | 3,284, 6,279 |
| 8 × 8 | 4 × 128 | 4, 2 | 0 | 262 | 0.878 | 3,149, 4,361, 6,444 | 3,151, 4,367 |
| 16 × 16 | 4 × 128 | 1, 1 | 0 | 286 | 0.878 | 3,167, 6,453, 11,403 | 3,430, 6,725 |
| 16 × 16 | 4 × 128 | 2, 1 | 0 | 220 | 0.892 | 1,867, 3,083, 5,852 | 1,872, 3,945 |
| 16 × 16 | 4 × 128 | 2, 2 | 0 | 168 | 0.909 | 1,867, 3,459, 6,514 | 1,868, 3,713 |
| 16 × 16 | 4 × 128 | 2, 4 | 0 | 166 | 0.923 | 1,867, 3,223, 7,340 | 1,868, 3,710 |
| 16 × 16 | 4 × 128 | 4, 4 | 0 | 155 | 0.927 | 1,868, 3,079, 4,675 | 1,869, 3,085 |
| 16 × 16 | **1 × 512** | 2, 2 | 0 | **41** | **0.983** | 1,254, 2,017, 3,947 | 1,255, 2,161 |
| 16 × 16 | 1 × 512 | 4, 4 | 0 | 57 | 0.972 | 1,520, 2,130, 3,341 | 1,521, 2,151 |

Times are in cycles at 250 MHz (2,083 a block). A *timing miss* is an emitter the fixed-point golden
detects and the system does not. The *search decision* is from the block's last word to the result
message. The *detection latency* is from the arrival of an emitter's first block to its first arrival
result. Its largest values, about 16,000 cycles at every point, are weak emitters detected a few blocks
late, by the golden too.

## What decides the loss

**Not the queue.** With nothing late (every point but the first), 155 to 308 emitters are still
missed. In the 8 × 8, four-and-two point, 245 of its 262 timing misses follow the channel's previous
emitter by **one block**, and the other 17 by two. The cause is the channel's `pending` state
([the controller](arch.md#the-controller)): while a channel's job runs, the detector does not notify
it again.

- A search on the 8 × 8 array takes 1.5 blocks. So if an emitter ends during the search, the block
  where it is gone passes without a departure check. If a new emitter starts in the next block, the
  channel is still `active`, and the new emitter is taken for the old one.
- The pulsing episodes make this the common case: a pulse is about one block on and one block off.

The golden decides at once and sees every edge. So the timing loss is the time a channel is blind,
which is **the length of the job**, not the time a job waits.

**So the levers are the job's length and the reads behind it:**

- **The array.** With a 16 × 16 array a search ends within its block (1,861 cycles), and the misses
  fall: 308 to 220 at two and one units.
- **The departure checks' queue.** A pulsing episode asks for four departure checks at once. One
  vector unit, with readers sharing banks, can take more than a block, and the next pulse is missed:
  220 to 168 with a second vector unit.
- **The ring's port.** With four banks of 128 bits a block's read is 1,228 cycles, and in an episode
  two pulsing channels often share a bank: two reads, 2,456 cycles, more than a block. Neither
  doubling the units (4, 4: 155 misses) nor the vector pool (2, 4: 166) gets past that.
  **One bank of 512 bits** reads a block in 256 words, so a whole search is 949 cycles alone. Every
  job now shares one port, but each holds it a quarter as long: **41 misses**, 98.3% detected above
  10 dB.

**More units can make it worse.** With the one 512-bit bank, four and four units miss 57 against two
and two's 41. More jobs start together and slow one another on the one port (a search's median rises
from 1,254 to 1,520 cycles), and the extra units have nothing to gain. [The parameters](param.md)
expected the credits and the ring's depth to be non-monotone. Here the pool's size is too.

## The proxies: what an analysis without pysim predicts

For a search's decision time (from `study.py`, the same jobs):

- **alone**: each search takes its time alone (the per-block analysis of `timing.md`);
- **poisson**: a first-come-first-served queue at the systolic pool, a search's time each, fed by the
  same number of searches at random times: the **average-rate** model;
- **trace**: the same queue fed by the notifications' **actual** times. It sees the bursts, but not
  the memory: no bank shared, no read slowed, no job's result changing what comes next;
- **pysim**: the timed simulation.

| Point | Alone | Poisson: p90, p99 | Trace: p90, p99 | pysim: p90, p99 |
|---|---|---|---|---|
| 8 × 8, 4 banks, 1, 1 | 3,135 | 34,696, 46,622 | 15,362, 21,328 | 16,465, 22,269 |
| 8 × 8, 4 banks, 2, 1 | 3,143 | 5,444, 8,149 | 5,197, 7,271 | 6,263, 8,635 |
| 8 × 8, 4 banks, 4, 2 | 3,144 | 3,144, 3,703 | 3,144, 4,164 | 4,361, 4,372 |
| 16 × 16, 4 banks, 4, 4 | 1,862 | 1,862, 1,862 | 1,862, 1,862 | 3,079, 3,091 |
| 16 × 16, 1 bank, 2, 2 | 949 | 949, 1,769 | 1,269, 2,138 | 2,017, 3,056 |
| 16 × 16, 1 bank, 4, 4 | 950 | 950, 950 | 950, 950 | 2,130, 2,728 |

- **The job time alone** predicts no tail at all.
- **The average-rate queue is wrong in both directions.**
  - At one systolic unit (116% busy on average) it predicts a queue twice as long as pysim's. The
    real system is a closed loop: a channel waiting for its job is not notified again, so overload
    suppresses its own arrivals.
  - With enough units it predicts no wait at all.
- **The real arrival times** fix the first error but not the second. Where the memory is the
  bottleneck (four banks with four units of each, or one bank), the queue at the units is empty and
  every search still waits for the port: pysim's p90 is 1.6 to 2.2 times the trace's.
- **None of the three predicts a single missed emitter.** They time jobs; the misses come from what
  the time does to the channel's state. At the best point the proxies say 949 cycles and the
  goldens' detections. pysim says 2,017 cycles at p90, and 41 emitters lost.

## What is not settled

- **The units' computation is analytic** (the Gram tiles and the scan); the reads, the crossbar and
  the stream blocks are measured. The 16 × 16 array and the 512-bit path are the points to synthesize
  first.
- **The crossbar's settings** were measured with 128-bit readers; at 512 bits they are assumed equal.
- **One seed, one workload.** The pulsing episodes drive most of the loss; with fewer of them the
  ranking may change.
- **The detector could notify while pending** (a second job queued behind the first), which would
  address the blind time directly, at the cost of more jobs. That is a design change to try, now that
  the cost of blindness is measured.
