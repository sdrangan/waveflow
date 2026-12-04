# The buffer pool, and the per-block metric (aoa_detect, C = 12)

Started 2026-11-30. The user's design and decisions; the ring (`docs/examples/aoa_detect/arch.md`, *The
ring*) stays, and the pool joins the design space beside it.

## Why

The ring overwrites a slot `R` blocks after writing it, whatever its readers are doing; a credit bounds
the work queued but does not protect the data, so a slow job becomes a **late read** and a miss
(`plans/aoa_site_c12_rtl.md`, Part D). In the pool a buffer **is** the credit: a notified block's buffer is
held until its answer, so a job that is admitted always completes, and a block is lost only when it is
turned away at the front, cleanly (the channel's state unchanged, its next block tries again). The
trade is delay: a job may now wait as long as the queue is.

## The design (step 1, as built in pysim)

- **The memories are the ring's**: `n_banks` banks, each the ring of `R` slots' depth padded to a power of
  two (`ring.PoolLayout`), used as single-channel buffers (`B * n_rx` samples each). A ring of `R` and a
  pool of `R` cost the same block RAM (`space.ring_ramb36`), so they are compared at equal memory.
- **Buffers**, `mem_words / chan_words` a bank: 32 / 64 / 128 in all at `R` = 2 / 4 / 8, at both bank
  counts (16 / 32 / 64 a bank at two banks, 8 / 16 / 32 at four).
  Channel `j` writes in bank `j % n_banks` (two words a cycle still go to two banks), so the pool is one
  free list a bank; global buffer `g` is buffer `g // n_banks` of bank `g % n_banks`.
- **`C` buffers are always being written** (channel `j` starts in buffer `j`): the decision to keep a
  block comes at its end, after its samples. The rest are the pool to hold: `held` = 20 / 52 / 116.
- **At a block's end** (the decide stage): each answer frees its buffer; a channel to notify (departures
  first, then arrivals round robin, as the ring) takes a free buffer of its bank for its next block and its
  notification carries the buffer it just filled; with none free it is **dropped**, its state unchanged
  and its buffer written again. The decide stage then sends the sample stage each channel's buffer for
  the next block (`schemas.BufAlloc`, once a block), before that block's first word (`alloc_late`
  counts any that would make the sample path wait; expected 0).
- **The units read by buffer index** (`PoolLayout.chan_addr`) and **read no header**: a held buffer is
  not written until it is freed, so a read is never late.
- **No catch-up** (the pool keeps no block it did not notify) and **no separate credits** (`n_cred`
  unused): the pool's space is v4's with those fixed, 108 designs (`space.designs("v4_pool")`).
- **Measured at RTL** (*At RTL: the capture*, below): the pool's end of block is its own,
  `capture.END_CYCLES_POOL_C12` (44, the ring's 53 less 9), the allocation's cycles in it; it borrowed the
  ring's until then.

## The per-block metric (the user's, 2026-11-30)

The study scored events (an emitter detected or not; a search's decision time). The per-block metric
scores what the detector says about every (frequency, block), and when (`score.block_answers`,
`block_truth`, `stream_commit_cycles`, `score_blocks`):

- **The answer**: for each frequency and block, whether an emitter is present in any sector; if so, the
  sector it is reported in and its global azimuth (the sector's azimuth plus the sector's yaw, 0 / 120 /
  240 degrees). A stream is active from its arrival decision's block to the block before its departure
  decision's; the frequency is present if any of its three streams is, reported in the active sector with
  the largest SNR estimate.
- **The truth**: emitters are on for whole blocks (`workload`: `[start, end)`), so presence is exact per
  block; the direction is the home sector's truth (line of sight, else the strongest path) in the global
  frame. (A rule for a partial block, present if on for at least half of it, is recorded for a later
  workload that starts emitters within a block.)
- **Scores**: the **miss rate** over the occupied blocks and the **false-alarm rate** over the empty ones
  (not accuracy: at load 0.25 about 5% of blocks are occupied); on correctly present blocks the
  **azimuth error**, wrapped to ±180 degrees (median, p90), and the fraction reported in a sector other
  than the home one.
- **Two references, one run**: against the **truth** (what the detector achieves) and against the
  **golden's own answers**, which have no delay (what the hardware loses; the one to rank hardware on).
- **Delay**: per correctly present block, from the block's last sample to the moment its answer is
  **committed**, i.e. can no longer change: a block the capture evaluated with no job of its stream out
  is committed at its end (`end_cycles` after its last word); a block a job was for, or that arrived
  while the job was out, is committed when that job is answered. A frequency's answer is committed when
  its last sector's is. Median, p90, p99.
- **A deadline (optional)**: a present answer committed after `D` counts as a miss, so a design cannot
  improve its delay figures by missing its slowest blocks. Off unless set.

Every record in `cache/v5` carries both metrics (`"blk": {"truth": ..., "golden": ...}`) beside the event
ones; `cache/v4` keeps the ring's records the v4 rule chose its load on.

## Steps

1. **The pool with the current three states** (absent / pending / active; new blocks ignored while a
   search is pending): what the pool alone buys. **Built (pysim)**; next, the ring and the pool at equal
   block RAM on `siteg_load0.25`, seeds 1 to 3, both metrics.
2. **Re-checks while pending** (the user's `pending_active` / `pending_deact`): a second job for a channel
   whose energy crosses back while its first is out, results applied in block order. The response rules
   to be written with the user.
3. **The exact shortcuts**: `t_deact2` from `p_ell <= |u|^2 * E` (no direction can pass the test below
   it) and `t_active2` from `max_ell p_ell >= (lambda_min(sum_ell u u^H) / L) * E` (the grid's frame bound;
   above it the search must detect). Derived, not tuned; a margin for the capture's and the unit's
   rounding.
4. **The tunable thresholds** (`t_active1`, `t_deact1`, hysteresis), searched in pysim -- they are
   registers, no synthesis -- on training seeds, scored on held-out seeds fixed before any tuning, with
   false alarms and early stops in the objective.

## Observations so far

- 300 blocks of `siteg_load0.25`, seed 1, 2 x 512, A = 16, 1 search, 1 check (pysim): at `R = 2` the ring
  had 3 late reads, the pool none; at `R = 4` neither. The golden's per-block answers had no miss and no
  false alarm against the truth on that trace; both stores had 0.7% false alarms per empty block, a
  stream left active after its emitter left during a pending job -- the case step 2 is for.

## Step 1: the ring and the pool at equal memory (2026-11-30)

Every v4 ring design (432) and pool design (108) on `siteg_load0.25`, 2,000 blocks, seeds 1 to 3, pysim
(`cache/v5/pysim.siteg_load0.25.b2000.jsonl`); 336 ring and 84 pool designs fit. Values are means over
the seeds; "vs golden" is the per-block metric against the golden's own answers. Paired below: the
pool against the ring with the same banks, array side, units and memory (`R`), no catch-up, 16 credits.

| | ring | pool |
|---|---|---|
| median event loss | 3.0% | 2.9% |
| median late reads / drops a run | 1.0 / 0.5 | 0 / 0 |
| designs with event loss ≤ 5% at util ≤ 0.5 / 0.65 / 0.8 | 24 / 144 / 216 (of 336) | 30 / 60 / 78 (of 84) |
| best event p99 at util ≤ 0.5 / 0.65 | 6,392 / 4,543 | 6,397 / 4,566 |
| best block delay p99 (block miss ≤ 1% vs golden) at util ≤ 0.5 / 0.65 | 5,023 / 2,611 | 5,026 / 2,715 |

- **Where the ring is not late, the pool changes nothing**: paired, the median difference is −0.2
  points of event loss, 0.0% of event p99, −0.16 points of block miss, +0.03 points of block false
  alarms, +0.3% of block delay p99. The best designs at each level are the same designs, within 1%.
- **Where the ring is late, the pool removes the loss and pays in delay and false alarms**: the one
  slow search unit (8 x 8) at `R = 2` loses 33 to 34% of emitters in the ring (191 late reads a run) and
  3.8% in the pool. Its block miss vs golden goes from 28.7% to 0.07%; its block false alarms rise from
  2.1% to 5.3% of empty blocks, and its block delay p99 from 10.8k to 14.8k cycles (about 7 blocks). This
  is the user's trade, as predicted: a long wait outlives short emitters, and the stream stays active
  after its emitter has left.
- **Both stores carry 2 to 3% block false alarms vs golden at the median** (the golden's own answers have
  none against the truth on these traces): a stream whose emitter ends while a job is out stays active
  until a departure check can run. This is what step 2's re-checks are for, and it is invisible to the
  event metric.
- **Two caveats.** The ring's late searches are charged a full search (the open late-read decision; the
  RTL skips the scan): its late-heavy designs look worse than RTL would make them, so the pool's gain on
  them is overstated, while the qualifying designs (few late reads) are unaffected. And the pool's end of
  block is the ring's model until its RTL (the lab's task). The loss at 2,000 blocks is the unsettled
  number of the trace-length finding (`plans/aoa_sionna_workload.md`).

## Decisions after step 1 (the user's, 2026-11-30)

- **No steps 2 and 3.** The goal is a reasonable method to show the flow on, not the best detector: the
  re-searches while pending (with their risk of runaway search load and buffer overflow) and the exact
  shortcuts are dropped. Step 4 (the thresholds searched in pysim) stays an optional last chapter.
- **The method**: the ring and the pool with the three states, each **with or without catch-up**. The
  pool's catch-up (as the ring's, one extra job at most): while a channel is pending, hold the buffer of
  the first block that crosses the threshold its job's likely outcome would watch -- below the departure
  threshold for a search, at or above the arrival threshold for a check -- and, when the answer makes
  that block count, notify it from the held buffer; otherwise free it. With no buffer free the block is
  not held. Its end of block was the ring's no-catch-up model, an estimate; it is measured now (*At RTL*, *The pool's catch-up*). At load 0.25 (step 1's
  sweep) catch-up was what separated the false alarms: the ring's 0.25% of empty blocks with it, 2.5%
  without, the pool's 3.0%.
- **The metric**: **block error** = miss rate (over occupied blocks) + false-alarm rate (over empty
  blocks), against the golden's own per-block answers; **block delay p99**; utilization. The event
  metrics stay in the records as diagnostics. (First proposed as (missed + false alarms) / occupied,
  which weighed a false alarm four times a miss at load 0.25 -- 20% of blocks occupied, not the 5% first
  stated -- and more at lighter loads.)
- **The rule** (`scan.RULE_V5`): v4's, on this metric -- block error ≤ 5%, at least 20 qualifying
  designs at each of 50 / 65 / 80% utilization, a front of at least 3 steps, means over seeds 1 to 3 at
  2,000 blocks, the heaviest load that passes; the ring's and the pool's designs together.

## At RTL: the capture (2026-11-30, branch `lab/aoa-site-c12`)

The pool's capture kernel built and gated as Part A of `plans/aoa_site_c12_rtl.md` gated the ring's: C = 12,
two sample words a cycle, both bank shapes (2 x 512, 4 x 256), R = 4, the site's sector gate. All numbers
Vitis HLS / Vivado / xsim 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns.

**A property of step 1's design, found while building the drops' gate: the pool cannot run out at R = 2,
4 or 8.** A channel holds one buffer -- a pending channel is not notified again -- so at most C = 12 buffers
are held beside the C being written, against 32 / 64 / 128 in all (at two banks, a bank holds 16 / 32 / 64
and its six channels need at most 12; at four, 8 / 16 / 32 against 6). Every stream crossing every block with
nothing ever answered drops nothing at R = 2 and 4 at either bank count, in pysim and so at RTL
(`test_at_r_2_and_4_the_pool_cannot_run_out`); the plan's `held` (20 / 52 / 116) is the pool's capacity,
of which step 1 uses 12. So in step 1 the pool's drops are 0 by construction, R = 2 holds everything the
pool can hold, and R = 4 and 8 buy nothing but memory -- step 2's re-checks while pending (several buffers
a channel) are what would use them. **The drops' gate therefore runs on R = 1**, the smallest pool (two
buffers free a bank at 2 x 512, one at 4 x 256), the same bodies: the only size a channel's single held
buffer can exhaust. For the user: whether step 1's design space should keep R = 4 and 8 for the pool.

**The bodies** (`src/aoa_capture_task.h`, beside the ring's; pysim `CaptureKernel(store="pool")`):

- **The sample tasks**, `aoa_capture_samples_<n>b_w2_pool_task`: the block's `BufAlloc` first (each channel's
  buffer; channel j's own buffer j at block 0), then the ring's loop -- a 1,024-bit beat a cycle, II = 1,
  1,536 beats a block (1,537 at 4 x 256) -- each channel's words at its buffer's address (`cb[j]`, decided
  once before the loop), no header, both energies a beat.
- **The decide task**, `aoa_capture_decide_pool_task<C, NB, NBUF, BW, NSECT, GSHIFT>`: (1) the answers, each
  freeing its channel's buffer to the tail of its bank's free list; (2) the thresholds and this block's
  crossings, gated by sector (no catch-up); (3) **the allocation, decided before anything is sent**:
  departures first by channel, then arrivals round-robin, each taking the head of its bank's list -- the
  bank's never-used buffers first, in order, then the freed ones in the order they were freed (pysim's
  deque, exactly) -- or dropped; (4) the next block's `BufAlloc`; (5) the notifications in the same order,
  each `slot` the buffer it filled; (6) the counters. The free lists are a count of never-used buffers and a
  queue of freed ones a bank (`pool_lists`: `FRESH = BPB - C / NB`, at most that many free at once). The
  round-robin order is a compare and a subtract, not a remainder by 12 (Part B's lesson).
- **The device** (`capture.capture_kernel(..., store="pool")`, top `aoa_capture_c12_<n>b_pool_r<R>_g1`): the bank
  windows and the register bank in one adaptor, **no header window** (no unit reads one). pysim follows:
  the pool's kernel has no `ring_hdr` port, its bench and `AoaSystem` bind none -- the study's model
  unchanged, every result and cycle, on 120 blocks of two pool designs.
- **pysim** (`capture.py`): the stage tasks, `build_fields` with `store` (a system's csynth copy kept the
  ring otherwise), and per block the `BufAlloc` (`allocs`), its cycle after the block's last word
  (`alloc_after`) and that last word (`last_at`), for the gates. `capture_build.POOL_VARIANTS_C12`,
  `capture_csim` (`POOL_DESIGN` / `POOL_TB`: the testbench carries the `BufAlloc` link, so every one is
  dumped), `capture_system` (the scenarios below, the pool's read-back), `capture_system_build.RUNS_POOL_C12`
  (each run traced), `capture_impl --pool`.

**The ring is untouched**: every file its builds render (C = 8 and 12, every bank count: 230 tops, tcl and
headers) is byte for byte as before, the body file aside (the pool's code beside the ring's, under
`#ifdef AOA_CAPTURE_POOL`, defined only where `buf_alloc12.h` is generated); the ring's capture gates, rerun on the changed body file, pass as Part A recorded them: C = 12's **60**
(`test_aoa_capture_c12.py`, `-m "vitis or xsi"`) and C = 8's **44** (`test_aoa_capture_hls.py`,
`test_aoa_capture_xsi.py`), their exact cycles included.

**The scenarios** (`capture_system`, each answered by the controller stand-in from pysim's bench):

| scenario | blocks | what it exercises |
|---|---|---|
| `siteg` (R = 4) | 24 of the gated site, seed 5, answered as the golden decides | the site: 11 notifications |
| `churn12` (R = 4) | 12 of noise, the arrival threshold 0 (every stream crosses, passes the gate), answered absent at once | 12 allocations and 12 frees a block: 144 notifications, the free lists wrapped, every buffer used |
| `tight12` (R = 4) | `churn12`'s, 8, **back to back** | every block's first word before its `BufAlloc`: the allocation's own cycle |
| `full12` (**R = 1**) | `churn12`'s, channels 0 and 3 never answered | the pool exhausted: 26 notified, **96 dropped**; a held buffer holding its block to the end |

**Gates** (`tests/examples/test_aoa_capture_pool.py`): fast 9 (the device, the pool's churn and drops, the
no-exhaustion property, the end-of-block model); **`-m vitis` 10**; **`-m xsi` 40** -- 50 toolchain gates pass.

| gate | 2 x 512 | 4 x 256 |
|---|---|---|
| csim vs `CaptureBench(store="pool")`: every notification, counter, bank word (padded depth) and every `BufAlloc`, word for word | `siteg`, `churn12` (R = 4), `full12` (R = 1): pass | the same |
| csynth: the clock estimate; II | 2.780 ns; samples 1,536 beats, answers, allocation (24) and notify (24) all II = 1 | 2.780 ns; samples 1,537 beats, the rest the same |
| csynth resources, R = 4 (R = 1) | 9,792 LUT, 6,788 FF, 64 DSP, 0 BRAM_18K (9,725, 6,706) | 12,889 LUT, 8,873 FF, 64 DSP (12,580, 8,793) |
| XSI, 8 traced runs: `compare` clean; every notification word for word, its buffer in `slot`; the counters read back over the bus; the last block's buffers and every buffer still held read back, each holding its block | pass (4 runs) | pass (4 runs) |
| XSI: every block's buffers off the waveform (port B of each bank): each block's writes in a bank cover exactly its channels' buffers, each word once, first written in channel order -- every `BufAlloc` as the sample task took it (all but each run's last, which no block follows) | 24 + 12 + 8 + 12 blocks, every one | the same |
| XSI: no `BufAlloc` after the next block's first word, at 2,083 cycles a block -- every beat taken the cycle offered, the blocks 2,083 apart, pysim's `alloc_late` 0 | pass (3 runs) | pass (3 runs) |
| XSI `tight12`: each block's wait for its `BufAlloc`, against the model | below | below |
| XSI: each notification's cycle after its block's last word (each backend's own), against pysim's pool model | within a cycle, every one | the same |
| XSI: the last notification and read-back word at the cycle recorded | 8 runs pinned | |

The csynth resources against the ring's without catch-up (`aoa_capture_c12_2b_g1`, 9,125 LUT, 6,331 FF): the
pool's free lists, allocation and buffer tables cost 667 LUT and 457 FF at 2 x 512.

**The end of a block, measured** (the model pysim borrowed from the ring's, `end_cycles_of`, now its own):
the ring's model without catch-up put every notification 8 or 9 cycles late -- the pool's decide body has no
scan loop, its bits in a cycle and its send slots without a remainder by 12, and an allocation pass of 24
cycles before them. **Refitted, `capture.END_CYCLES_POOL_C12` = 44** (the ring's 53 less 9), +1 at 4 x 256
(`FOUR_BANK_C12_CYCLES`, as the ring's), a cycle an answer drained (12 answers a block in `churn12` cost what
the model says), no credit term: of the 554 notifications of the eight runs **every one within a cycle, 496
exact** (the rest a cycle later at RTL). `end_cycles_of(..., store="pool")`.

**The `BufAlloc`'s cycle** (`tight12`, the blocks back to back): the sample task takes the next block's
first two beats at once (the sample loop's pipeline restarts before the `BufAlloc` is read; their writes
wait for it, so every word still goes to its new buffer -- the waveform shows it), then waits, and takes
the third beat 45 cycles after the previous block's last word with no answer drained, 56 with twelve (46
and 57 at 4 x 256). The model sends the `BufAlloc` at the first send slot: 43 / 55 (44 / 56) -- the gate holds
each wait within two cycles of it. **pysim counts each such wait (`alloc_late`, 7 of 8 blocks) but does not
hold the sample source back**: at RTL the blocks then come 1,578 to 1,590 cycles apart, in pysim 1,536. At
the design's pacing it does not arise: the `BufAlloc` lands about 490 cycles before the next block's first
word (the gap is 547), so neither backend waits.

**What the refit changes in the study**: the pool's notifications 9 cycles earlier; on the 120-block run of
two pool designs above, every decision the same and every result 9 cycles earlier (pysim). The pool's
records in `dse/cache/v5` were made with the borrowed model.

**Implementation** (`capture_impl.py --pool`, Vivado 2025.1, out of context at 4 ns, the device's sub-top:
the capture kernel, its bank windows, register bank and adaptor; `capture_impl.json`, keys `c12_<n>b_pool_r4`):

| device, R = 4 | WNS (ns) | WHS (ns) | LUT | FF | DSP | BRAM_18K (RAMB36 + RAMB18) | worst path |
|---|---|---|---|---|---|---|---|
| **pool**, 2 x 512 | **+0.170** | +0.040 | 11,183 | 13,398 | 64 | 456 (228 + 0) | the sample stage's energy sum, 10 levels |
| **pool**, 4 x 256 | **+0.190** | +0.019 | 10,582 | 14,482 | 64 | 456 (228 + 0) | a bank's block-RAM read into its window's output register, 8 levels |
| (the ring, catch-up on, Part A) 2 x 512 | +0.091 | +0.042 | 12,595 | 15,943 | 64 | 485 (242 + 1) | the energy sum, 12 levels |
| (the ring, catch-up on, Part A) 4 x 256 | +0.107 | +0.019 | 11,493 | 16,395 | 64 | 471 (235 + 1) | the bank's read, 8 levels |

**The pool closes 4 ns at R = 4 at both bank shapes, as built**, with more slack than the ring's device
there; its block RAM is its banks alone (228 RAMB36 -- the ring's header window and catch-up history gone).
The ring beside it has catch-up, which the pool cannot have, so the LUT and FF differences (-1,412 / -911
LUT) are not the pool's alone; the ring without catch-up was not implemented at R = 4.  R = 8 (where the ring
needed the cascade cap) and R = 1 (the drops' gate only) were not implemented.

`WANT_XSI_GATES` 492 -> 532 (the 40 above). The fast aoa set: 186 passed, 2 skipped (`optuna`).

### The pool's catch-up (2026-11-30)

The pool's catch-up of *Decisions after step 1*, built and gated as the pool was (*At RTL: the capture*): C = 12,
two sample words a cycle, both bank shapes, the site's sector gate. All numbers Vitis HLS / Vivado / xsim
2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns.

**The body** (`src/aoa_capture_task.h`): `aoa_capture_decide_pool_cu_task`, the pool's decide task with the
holds -- **a firing of its own** (`end_of_block_pool_cu`), so the body without catch-up and its RTL are untouched
(its tops render byte for byte as before; its gates pass, exact cycles included). The sample task is the
pool's, unchanged (a hold only changes the buffer a `BufAlloc` names). Per firing:

1. the answers: each pushes the buffer its job held to the tail of its bank's free list, then decides the
   channel's held block, if any -- it **counts** when the answer is the state the held bit watches for (a
   search answered active, its block below departure; a check answered absent, its block at or above
   arrival), otherwise its buffer is **freed** right after the job's (pysim's order, so two pushes an
   answer: the free lists are registers here, the answers loop II = 1);
2. the thresholds and the block's two bits;
3. the allocation, decided before anything is sent: a channel whose held block counts is notified **from the
   held buffer** (its block's index and energy, kept with the hold), no buffer taken; any other as without
   catch-up;
4. **the holds** (12 cycles, after the allocation so notifications come first): a channel pending since an
   earlier block, holding nothing, whose block crosses its job's watched threshold keeps that block's buffer
   and moves to the head of its bank's free list; with none free the block is not held;
5. the next block's `BufAlloc`, the notifications, the counters (the hardware counts no holds: `Counters` is
   the ring's; pysim's `pool_counts` keeps them).

pysim (`capture.py`): the refusal of the pool with catch-up removed; `kernel_task` picks the task;
`end_cycles_of(..., store="pool", R)` its own model (below). `capture_build.POOL_CU_VARIANTS_C12` (R = 1, 2, 4,
8, both bank counts), `capture_system` (two scenarios, the held buffers in the read-back, its device a module
`..._cu_pool_r<R>`), `capture_system_build.RUNS_POOL_CU_C12`, `capture_csim` (the two cases), `capture_impl
--pool --catch-up`.

**The scenarios** -- answers 1.5 blocks late, one notification outstanding at a time (as the ring's `gate12`):
csim answers a firing's notifications a firing later, and a controller stand-in answering late takes them one
at a time, so two outstanding would land in different blocks in csim and in pysim / RTL.

| scenario | what |
|---|---|
| `siteg` (R = 4) | the site, answered at once as the golden decides: no channel is pending at a block's end, so nothing is held -- the site with catch-up as without (11 notifications) |
| `hold12` (R = 2, 4, 8) | crafted tones (`capture_system.HOLD12_TONES`): stream 1 arrives (answered active), and while pending falls below departure: **held**, then **notified from the held buffer** as a departure (answered absent); while pending it rises above arrival: held, notified as an arrival (answered absent); while pending it falls below departure: held, **freed** by the absent answer. Stream 6 arrives, departs (answered still active), and while pending rises above arrival: held, **freed**. Five notifications, two caught up; four holds |
| `nohold12` (R = 1) | stream 2 notified and never answered, stream 4 notified (answered active): its bank has no buffer free, so both its holds -- below departure while its search is out, above arrival while its check is -- are **refused**; its notifications those without catch-up |

Answers late on the site would hold blocks too (at 5,000 cycles, four holds in 24 blocks, all caught up, in
pysim), but there the stand-in is never free: it answers one notification at a time, so the answers
serialize, and neither csim nor a cycle-exact gate can follow them.

**Gates** (`tests/examples/test_aoa_capture_pool.py`, the pool's file): fast 13 in all (4 new) (the device and task, the
holds made, notified, freed and refused in pysim, the model); **`-m vitis` 14 more** (csim 6, csynth 8);
**`-m xsi` 50 more**, the pool's five gates on the ten catch-up runs -- **114 toolchain gates pass** (24 Vitis, 90 XSI: the pool's 50 without catch-up among them, rerun).

| gate | 2 x 512 | 4 x 256 |
|---|---|---|
| csim vs `CaptureBench(store="pool", catch_up=True)`: every notification (a caught-up one's block, energy and buffer the held ones), counter, bank word and `BufAlloc` (a hold moves its channel), word for word | `siteg`, `hold12` (R = 4), `nohold12` (R = 1): pass | the same |
| csynth: the clock estimate; II | 2.842 to 2.901 ns (R = 1, 2, 4, 8); every loop II = 1 -- answers (two pushes), allocation (24), holds (12), notify (24) | 2.780 to 2.896 ns; the same |
| XSI, 10 traced runs: `compare` clean; every notification word for word with its buffer; the counters; the read-back (the last block's buffers, every buffer still held) | pass (5 runs) | pass (5 runs) |
| XSI: every block's buffers off the waveform's bank writes -- each `BufAlloc` as the sample task took it, a hold's move included | every block | every block |
| XSI: no `BufAlloc` after the next block's first word (2,083 cycles a block) | pass | pass |
| XSI: each notification's cycle on the catch-up's model | within a cycle, every one | the same |
| XSI: the last notification and read-back word pinned | 5 runs | 5 runs |

**The end of the block with catch-up, measured**: the holds' pass (12 cycles; 13 at 4 x 256 from R = 4) comes
before the `BufAlloc` and the notifications, and the allocation loop is as deep as the free lists make it
(csynth: 2 to 4 stages). So the extra depends on the bank count and R -- **measured at RTL at every R of the
design space** (`hold12` at R = 2, 4, 8; `nohold12` at R = 1; the site at R = 4), `capture.POOL_CU_C12_CYCLES`,
added to the pool's 44 (+1 at 4 x 256):

| | R = 1 | R = 2 | R = 4 | R = 8 |
|---|---|---|---|---|
| 2 x 512 | +15 (59) | +15 (59) | +16 (60) | +16 (60) |
| 4 x 256 | +14 (59) | +16 (61) | +17 (62) | +17 (62) |

(At every point the extra is the holds' pass, the allocation loop's depth against the pool's without catch-up,
and 3.) Of the 58 notifications of the ten runs **every one within a cycle, 42 exact**: each run's first a
cycle later (as without catch-up), and in each `hold12` run the departure caught up at block 2 a cycle earlier
at RTL -- not traced; the arrival caught up at block 4 is exact. The pool without catch-up keeps its 44:
measured at R = 1 and 4, and its decide loops at R = 2 and 8 have the depths of R = 4's (csynth), so the model
holds there by construction (not run at RTL).

**csynth** (the pool's tops, est. clock, LUT, FF; 64 DSP, 0 BRAM_18K each):

| top | R = 1 | R = 2 | R = 4 | R = 8 |
|---|---|---|---|---|
| without catch-up, 2 x 512 | 2.780 ns, 9,725 / 6,706 | 2.780 ns, 9,782 / 6,755 | 2.780 ns, 9,792 / 6,788 | 2.780 ns, 9,810 / 6,821 |
| without catch-up, 4 x 256 | 2.780 ns, 12,580 / 8,793 | 2.844 ns, 12,808 / 8,746 | 2.780 ns, 12,889 / 8,873 | 2.780 ns, 12,902 / 8,890 |
| with catch-up, 2 x 512 | 2.842 ns, 12,127 / 8,969 | 2.888 ns, 12,811 / 9,208 | 2.901 ns, 13,656 / 9,605 | 2.863 ns, 15,068 / 10,151 |
| with catch-up, 4 x 256 | 2.795 ns, 15,085 / 11,036 | 2.896 ns, 16,127 / 11,315 | 2.861 ns, 16,835 / 11,695 | 2.780 ns, 18,401 / 12,273 |

**Implementation** (`capture_impl.py --pool [--catch-up] --R 1 2`; Vivado 2025.1, out of context at 4 ns, the
device's sub-top; `capture_impl.json`, keys `c12_<n>b[_cu]_pool_r<R>`):

| device | WNS (ns) | WHS (ns) | LUT | FF | RAMB36 + RAMB18 | worst path (levels) |
|---|---|---|---|---|---|---|
| without catch-up, 2 x 512, R = 1 | **+0.171** | +0.021 | 10,931 | 13,077 | 56 + 2 | the front's address into a bank's block RAM (0) |
| without catch-up, 4 x 256, R = 1 | **+0.444** | +0.020 | 10,284 | 13,913 | 56 + 4 | the sample stage's energy sum (9) |
| without catch-up, 2 x 512, R = 2 | **+0.264** | +0.039 | 11,133 | 13,317 | 114 + 0 | the sample loop's control (1) |
| without catch-up, 4 x 256, R = 2 | **+0.325** | +0.019 | 10,435 | 14,346 | 112 + 4 | the sample loop's control (3) |
| with catch-up, 2 x 512, R = 1 | **+0.299** | +0.023 | 12,221 | 15,056 | 56 + 2 | the sample stage's energy sum (8) |
| with catch-up, 4 x 256, R = 1 | **+0.256** | +0.023 | 11,668 | 16,066 | 56 + 4 | the sample task's state machine into a multiplier (3) |
| with catch-up, 2 x 512, R = 2 | **+0.211** | +0.023 | 12,709 | 15,439 | 114 + 0 | the sample stage's energy sum (11) |
| with catch-up, 4 x 256, R = 2 | **+0.190** | +0.020 | 12,157 | 16,550 | 112 + 4 | the sample input's register slice (3) |

**Every point closes 4 ns, with catch-up and without.** Catch-up costs 1,290 / 1,384 LUT at R = 1 and 1,576 /
1,722 at R = 2 (2 x 512 / 4 x 256), about 2,000 FF (its free lists in registers, the holds' state), and no block
RAM: 56 RAMB36 (+2 / +4 RAMB18) at R = 1, 114 / 112 (+0 / +4) at R = 2, the banks alone. Every worst path is the
sample stage's or a bank's port -- the energy sum, the sample loop's control, the input's register slice --
none in the decide stage, catch-up's logic included.

`WANT_XSI_GATES` 532 -> 582 (the 50 above). The ring and the pool without catch-up: untouched -- the ring's tops, tcl and headers
render byte for byte as before (230 files) and so do the pool's without catch-up (its four tops and tcl); the
ring's capture gates pass, rerun on the changed body file, **60** at C = 12 and **44** at C = 8, and the pool's
own 50 within the file's 114. The fast aoa set: 191 passed, 2 skipped (`optuna`).

## The pool's records redone (2026-11-30)

The pool's records in `cache/v5` (step 1's sweep at load 0.25) were made with the ring's borrowed end of
block (53 cycles); the lab measured the pool's at 44 (above). They are set aside, not kept: the ring's
records stand (its model is unchanged), and every pool design is re-run with the measured value once the
pool's design space is settled (`R`: the lab's question below). Step 1's comparison above is from the
set-aside records; the 9 cycles move every pool result earlier by the same amount.

## The model frozen for the paper (2026-11-30, the user's decisions)

- **The late-read fix applied**: a late search is charged the RTL's measured time (`units.SearchUnit.LATE_CYCLES`,
  Part D of `plans/aoa_site_c12_rtl.md`, xsim 2025.1); design 5 of Part D now gives the RTL's counts (474,
  3, 87, 383). The C = 8 study's records (v3) and the site's v4 / v5 were made before it and stay as made.
- **The pool's end of block measured** (44 cycles, the lab's), its catch-up's to come from the lab.
- **Cache v6**: every ring and pool design (432 + 216) on the five loads, seeds 1 to 3, 2,000 blocks; each
  record names the end-of-block model it ran with (`end_cycles`). `RULE_V5` reads v6.
- **The paper's path**: (1) this model; (2) the load scan and the rule, then the ten best at 10,000 blocks;
  (3) six front designs at RTL against pysim on the per-block metric (the lab); (4) the DSE cost (replay)
  and the agentic study, on the same records.

## Why the pool with catch-up misses about 2% (traced 2026-12-01)

`dse/trace_pool_miss.py` (pysim, 600 blocks of `siteg` seed 1, 2 x 512, A = 16, 2 search units, 1 check unit,
catch-up on): the pool at R = 2 misses 26 of 1,126 occupied blocks against the golden, the ring at R = 4
none. **Every miss is one block, on a pulsing emitter** whose energy toggles every block (the golden answers
arrival, departure, arrival, ... a block apart); no drop, no late read.

**The cause: a block between a caught-up job and its notification is never examined.** At block 132 the
stream is notified (arrival, a search). While it is pending the pool holds block 133, the first below the
departure threshold. The search is answered during block 134, so at block 134's end the held block 133 is
notified (a caught-up departure). Block 134 itself crosses the arrival threshold, but:

- the pass that holds a pending stream's next crossing block runs before this block's notifications are
  sent, while the stream is still *active*, so it does not hold 134;
- when the departure is answered, the pool's `_crossing` looks at the current block only.

So block 134 is never considered, and the arrival waits for block 136. The ring's catch-up looks back over
every block since the job's (`since`), so it finds 134.

**A fix, prototyped (not applied; `scratchpad/pool_hold_fix.patch`):** in the hold pass, treat a stream
caught up at this block's end (a planned notification for a block before `n`) as pending with the new
job's kind, so block `n` (still in its buffer) is held if it crosses. On the same trace the misses fall
from 26 to 15, with no false alarm added, and the pool's tests pass (8). The 15 left are the same pattern
one step later: a job answered more than two blocks after its block leaves blocks between the held one
and the answer unexamined. One held buffer a stream cannot cover them; the ring's `R`-deep look-back can.

The fix changes the frozen model and the pool's catch-up decide body at RTL (the lab built it to match
pysim, so the RTL has the same behaviour): the user's decision.

## The ten best at 10,000 blocks (2026-12-01)

pysim, model v6, full load (`siteg`), seeds 1 to 3, `dse/top10.py` (cache `v6/pysim.siteg.b10000.jsonl`);
block error and its parts against the golden, p99 in cycles, each the mean of the three seeds:

| design | util | 2,000 blocks: error (miss + fa), p99 | 10,000 blocks: error (miss + fa), p99 |
|---|---|---|---|
| pool, 2 banks, 2 search, 1 check, R = 1 | 0.51 | 4.88% (1.94 + 2.94), 2,728 | **5.25%** (1.81 + 3.44), 2,777 |
| pool, 2 banks, 2 search, 2 check, R = 1 | 0.53 | 4.88% (1.94 + 2.94), 2,913 | **5.25%** (1.81 + 3.44), 2,985 |
| pool, 2 banks, 2 search, 1 check, R = 2 | 0.51 | 1.95% (1.93 + 0.02), 3,546 | 2.19% (2.16 + 0.03), **4,458** |
| pool, 2 banks, 1 search, 1 check, R = 2 | 0.29 | 2.41% (2.37 + 0.04), 6,473 | 2.58% (2.53 + 0.05), 6,525 |
| pool, 4 banks, 1 search, 1 check, R = 2 | 0.28 | 2.55% (2.50 + 0.05), 7,759 | 2.76% (2.70 + 0.06), 7,839 |
| ring, 2 banks, 2 search, 1 check, R = 4 | 0.56 | 1.07% (0.02 + 1.06), 6,309 | 1.20% (0.03 + 1.17), 6,405 |
| ring, 2 banks, 2 search, 2 check, R = 4, 4 credits | 0.56 | 1.09% (0.04 + 1.05), 6,308 | 1.25% (0.06 + 1.20), 6,408 |
| ring, 2 banks, 2 search, 1 check, R = 8 | 0.77 | 0.52% (0.00 + 0.52), 12,214 | 0.67% (0.01 + 0.66), 12,911 |
| ring, 4 banks, 1 search, 1 check, R = 4, 4 credits | 0.39 | 2.61% (1.06 + 1.55), 7,741 | 3.20% (1.57 + 1.62), 7,815 |
| ring, 4 banks, 1 search, 1 check, R = 4 | 0.39 | 2.63% (1.07 + 1.56), 7,764 | 3.28% (1.70 + 1.58), 7,824 |

- **Every error rises at 10,000 blocks** (by 5% to 25% of itself): the first 2,000 blocks of each seed are
  a little easier than the rest. The order of the designs is unchanged.
- **The pool at R = 1 crosses the 5% bar** on every seed (5.23% to 5.28%): at 2,000 blocks the front's fast
  step, at 10,000 it no longer qualifies. Without it the full-load front still has three steps (28%, 29%,
  and the pool at R = 2, 51%), so the load the rule chose stands.
- **The pool at R = 2 with two search units has not settled in p99**: 3,546 cycles at 2,000 blocks, 4,458 at
  10,000 (+26%); every other design moves by 1% to 6%.
- These are the model as frozen, before the catch-up fix traced above.

## More than one held block a stream (prototyped 2026-12-01, not applied)

The user asked whether a catch-up for the pool could take its misses to about 0. Prototype
(`scratchpad/pool_holds_k.patch`, an environment variable `AOA_POOL_HOLDS` = K): a pending stream holds a
**chain** of up to K blocks, each the first after the previous to cross the threshold the next job would
watch (alternating: below the departure threshold, then at or above the arrival threshold, ...). When an
answer makes the first count, it is notified and the rest stay held for the new job; otherwise all are
freed. K = 1 with the fix above is the one hold.

600 blocks of `siteg`, seed 1, 2 x 512, A = 16, 2 search units, 1 check unit, R = 2, against the golden:

| K | missed (of 1,126 occupied) | false alarms (of 1,274 empty) |
|---|---|---|
| 1 | 15 | 0 |
| 2 | 0 | 10 |
| 3 | 9 | 0 |
| 4 | 0 | 4 |
| 6 (R = 2) / 8 (R = 4) / 12 (R = 4) | 1 / 0 / 0 | 2 / 1 / 0 |

The error alternates between misses and false alarms with K's parity: on a pulsing emitter a stream's
chain of jobs (a search, then a check, ...) is slower than the toggling, so it falls behind, and whichever
block the chain finally skips decides the kind of error. The ring has the same cause: its 1.1% false alarms.
More holds let the chain fall further behind before it skips anything.

The cost is delay. 2,000 blocks of `siteg`, seed 1, block error against the golden and block delay p99
(cycles):

| design | frozen model | K = 1 (the fix) | K = 2 | K = 4 | K = 8 |
|---|---|---|---|---|---|
| R = 2, 2 search units | 1.80%, 3,073 | 0.93%, 4,722 | 0.67%, 6,587 | 0.32%, 10,760 | 0.13%, 14,677 |
| R = 1, 2 search units | 4.62%, 2,728 | 4.35%, 4,461 | (no room: 4.35%, 4,461 at K = 4) | | |
| R = 2, 1 search unit | | | | 0.70%, 13,420 | |
| R = 4, 2 search units | 1.80%, 3,074 | | | | 0.07%, 14,923 (K = 8) |

The p90 does not move (about 2,430 cycles at 2 search units): only the blocks of pulsing emitters wait.
The blocks the fix now answers were misses before and enter the delay statistics late, which raises the
p99 even at K = 1. So K is the pool's equivalent of the ring's depth: error traded for delay, the same
curve (the ring at R = 4: 1.07%, 6,309; at R = 8: 0.52%, 12,214, means of seeds 1 to 3).
## At RTL: the pool's whole DUT (2026-11-30, branch `lab/aoa-site-c12`)

Part D of `plans/aoa_site_c12_rtl.md` ran five ring designs through the whole DUT at RTL against pysim; this is the
same path for `store="pool"`. All numbers Vitis HLS / Vivado / xsim 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns.

**The units on the pool** (the user's go-ahead, 2026-11-30). Neither unit could read the pool: both addressed
a block as `slot * SLOT_W + (ch / NB) * NW` and read the slot's header after it. Now a `POOL` template flag in
`src/aoa_search_seq_task.h` and `src/aoa_check_unit_task.h`: the job's slot a buffer, its block at
`(buffer / NB) * NW` in its bank, and **no header read** (never LATE). The ring's instantiations pass `POOL = 0`:
of the 1,282 files the units' 22 ring builds render (the check at C = 8 with 1 and 4 banks, at C = 12 with 2 and
4 and R = 2, 4, 8; the search at C = 8 and at C = 12 with 2 and 4 banks, R = 2, 4, 8, 16 x 16 and 8 x 8) every
top, tcl and generated header is byte for byte as before -- only the copied body header differs. The check
unit's firing is now an inlined body behind the ring's task, its signature unchanged. New tasks `aoa_check_unit_pool_task` and `aoa_search_seq_nb_pool_task`, tops
`aoa_check_c12_<n>b_r<R>_pool` and `aoa_srch_c12_<n>b[_a8]_r<R>_o1_pool` (`check_device` / `search_device(...,
store="pool")`), and the pool branch in `search_unit.SearchSeq` (no header read). csynth of every pool top
2.920 ns, as the ring's, 126 to 672 LUT fewer (no header logic), the same DSP and block RAM. **The ring's unit gates
pass on the flagged bodies**: 39 (`-m "vitis or xsi"` of `test_aoa_check_hls.py`, `test_aoa_check_xsi.py`,
`test_aoa_readers_c12.py` and `test_aoa_search_unit.py`; Vitis HLS / xsim 2025.1, 92 minutes).

**Each unit's tail at RTL, against the ring's** (`check_system` / `search_system`'s pool scenarios at R = 2:
`alone12p`, four jobs each alone; `values12p`, 24 back to back; every result the golden's, `compare` clean):

| unit | bank shape, side | a job alone, the ring (Part C) | a job alone, the pool | per job |
|---|---|---|---|---|
| check | 2 x 512 | 357 | **333** | **-24** |
| check | 4 x 256 | 661 | **637** | **-24** |
| search | 2 x 512, 16 x 16 | 2,036 | 2,035 | -1 |
| search | 2 x 512, 8 x 8 | 4,557 | 4,556 | -1 |
| search | 4 x 256, 16 x 16 | 2,340 | 2,339 | -1 |
| search | 4 x 256, 8 x 8 | 4,646 | 4,645 | -1 |

Back to back the i-th result is exactly `(i + 1)` times that ahead of pysim: the whole difference is per job,
the header read the pool no longer makes -- after the check unit's block (its 24 cycles a round trip over the
crossbar) and after the search unit's (hidden behind the engine but a cycle). **pysim's tails are the ring's**:
the device pysim and the study's model (`units.CHECK_TAIL_CYCLES_C12`, the search's fixed cycles) charge a pool
job what a ring job costs, so every pool check is charged 24 cycles too many and every pool search 1. Measured
and reported, not changed (the study's model is frozen): the user's decision whether the pool's records are
re-run.

**The harness, by design** (`examples/aoa_detect/dut_rtl.py`): a `DutRun` is a `dse.space.Design` on a workload
(`dse.oracle`'s, a seed, a length, the RTL's 2,083 cycles a block, 20 of tail), built in a root of its own
(`rtl_dut/<name>/`, so designs build side by side). Its DUT is Part D's with the store a parameter -- the
capture's top (ring or pool, catch-up or not), the units, the controller with `n_cred` the capture's credits or
the pool's `layout.held` (as `system.AoaSystem`) -- and its pysim the study's (`AoaSystem`,
`oracle.system_kw(d, "pysim")`) at the RTL's pacing. Timing probes on the nets between the devices give the RTL's
job log (each notification and each unit result as the controller takes it, each state message it sends); each
RTL job is paired in order with pysim's (pools of one; a pool of several needs its dispatch traced -- refused for
now). The per-block metric is `dse.oracle`'s: `block_answers` and `score_blocks` against the golden's per-block
answers, the delay from `stream_commit_cycles` on each backend's job log and block arrivals. The six front
designs go in as `DutRun`s.

**The two designs** (R = 2, 2 x 512, 16 x 16, one search and one check unit, without and with catch-up; 200 blocks
of `siteg_load0.25`, seed 1):

| | without catch-up | with catch-up |
|---|---|---|
| notifications / answers (RTL = pysim) | 77 / 77 | 77 / 77 |
| search jobs and results / check jobs and results | 40 / 37 | 40 / 37 |
| decisions (the same set) | 75 | 75 |
| counters read back (blocks, notified, dropped) | 200, 77, 0 | 200, 77, 0 |
| per block, against the golden: miss rate, false-alarm rate (RTL = pysim) | 0, 0.65% | 0, 0 |
| block delay: median (RTL = pysim) | 44 | 59 |
| block delay: p99, RTL / pysim | 4,180.69 / 4,189.92 | 4,196.69 / 4,204.92 |
| xsim (the whole run: 458,660 cycles) | 395 s, 1,162 cycles a second | 392 s, 1,171 |

**Exact in every count, the decisions and the metric's rates.** The cycles, each job RTL - pysim at the controller's
take (pysim's controller stamps a notification its 3 message cycles after taking it, a result 3 + 4 after:
compared at the take). Each job is classed by what the device-level pysim (`dut_rtl.dut_system`, what `compare`
ran, its units at their RTL timing) shows beside it: jobs of its kind queued ahead in its unit, and whether its
read overlapped the other unit's. The same at both designs to a cycle (without / with catch-up):

| jobs | RTL - pysim (the study's model), cycles | the cause |
|---|---|---|
| a check, its unit free, no search reading (27) | -20 to -24 / -20 to -25 | **the check's 24** (the header read the pool unit does not make), less the front's 0 to 4 |
| a check behind one check (3) | -45, -46, -46 / -44, -45, -49 | **two checks' 24**, less the front's |
| a check whose read overlapped a search's, the search 8 to 17 cycles after it (6) | 2 at -21 to -23; **4 at -39 to -42** | the 24; and in the 4, pysim's front gives the check 622 cycles (340 alone) and the RTL's 15 to 18 fewer: two readers at once |
| a check behind a check and overlapping a search (1) | -54 / -57 | both |
| a search, its unit free (32) | +1 to +4 | **pysim's front a few cycles a read ahead of the RTL's** (`timing.md`: 4 to 5 a read; the units' own harness, a plain memory, is exact), less the search's 1 |
| a search overlapping a check (4), or behind a search (3) | 0 to +3 | the same |
| a search behind a search, its read overlapping a check's (1) | -16 / -15 | two readers at once |
| notifications | 69 of 77 exact; 2 at -1, 5 at -2, 1 at -5 | below |

**Explained, two hypotheses** (an analysis, nothing changed): (1) the study's model with the check's tail 24
cycles shorter and the search's 1 (`AoaSystem`'s perturb knobs) leaves 71 of 77 answers -1 to +6 at RTL; (2) the
device-level pysim with its units at their RTL timing leaves 71 of 77 answers -1 to +4 (the front's lead), and the
other 6 of each design are exactly the jobs whose read overlapped the other unit's, 6 to 18 cycles sooner at RTL:
the framework's pysim front and crossbar with two readers at once, which Part D's design 4 found parting under
three (not fixed: framework code). **Notifications, partly explained**: 4 of the 8 early ones are taken 1 to 4
cycles after the controller's previous input (the -5 one cycle after), where pysim's controller is still in its
message cycles (`MSG_CYCLES_C12` / `RESULT_EXTRA_CYCLES_C12`; Part B: within 2 to 3 a message); **the other 4
(-1, -1, -2, -2) come 1,474 to 10,070 cycles after the controller's previous input and are not explained** --
the two at -2 are a cycle outside the bar. The capture's own gates hold each notification within a cycle of
pysim (RTL later when not exact), so the difference is between the capture and the controller (the bus write
over the crossbar, or the controller's take); not traced, a third hypothesis: the user's decision. The block
delay's p99 is 8 to 9 cycles under pysim's. Not changed: the units' tails (frozen), the front's model and the
controller's (Part B's proposals stand).

**Gates**: `tests/examples/test_aoa_units_pool.py` -- fast 2, `-m vitis` 6 (csynth), `-m xsi` 24 (each unit run:
the golden's results and `compare`; each job alone the ring's time less its saving, exactly; back to back each
result `(i + 1)` savings ahead of pysim, exactly); `tests/examples/test_aoa_dut_pool.py` -- `-m xsi` 8 (each
design: the counts and decisions; the metric's rates exactly pysim's, its p99 pinned and within 10 cycles under;
each job's residual within bounds and the residuals pinned, the open notifications included; the last cycles).
The runs: `python -m examples.aoa_detect.dut_rtl run --design pool` (each about 25 minutes the first time with
csynth, 6.5 with it cached; xsim 2025.1) and `report --design pool`.
`WANT_XSI_GATES` 582 -> 606 -> 614. The record: `examples/aoa_detect/dut_rtl_pool.json`.

## Cache v7: the fix and the units' tails, full load (2026-12-01)

The user's decisions (2026-12-01): the pool's catch-up fix (above) and the pool's units charged their measured
tails (`units.POOL_CHECK_SAVED_CYCLES` 24, `POOL_SEARCH_SAVED_CYCLES` 1, the lab's, xsim 2025.1). Cache v7: the
ring's records copied from v6 (neither change touches the ring; one re-run matched byte for byte but its wall
time), every pool record re-run. pysim, `siteg`, seeds 1 to 3, 2,000 blocks; `RULE_V5` reads v7.

- **The rule at full load is unchanged**: 116 qualifying at 80% (71 ring, 45 pool), 30 / 86 at 50% / 65%,
  a front of three steps; full load is still the heaviest load and passes.
- **The pool with catch-up**: lowest block error **1.09%** (1.08 miss + 0.02 false alarm; v6 1.95%) at 51%, p99
  4,656. Its fastest qualifying design (R = 1, two search units) has p99 4,376 (v6 2,728) at 4.71% error.
- **The units' tails** move the pool's results by a few cycles: the fastest pool p99 4,378 with the fix alone,
  4,376 with the tails too.
- **The front**: (28%, 8,312, 1.65%) pool, 4 banks, 1 search, R = 2; (29%, 6,549, 1.53%) pool, 2 banks,
  1 search, R = 2; (51%, 4,376, 4.71%) pool, 2 banks, 2 search, R = 1. The ring's fastest qualifying design
  is 6,307 at 56%, its lowest error 0.52% at 77% (p99 12,214), as in v6.
- Without catch-up still no design qualifies (5.75% at best, false alarms).

**At 10,000 blocks (v7; seeds 1 to 3; block error against the golden, p99 cycles):**

| design | util | 2,000 blocks | 10,000 blocks (miss + fa) |
|---|---|---|---|
| pool, 2 banks, 2 search, R = 2 | 0.51 | 1.09%, 4,656 | 1.19% (1.16 + 0.03), 4,733 |
| pool, 2 banks, 2 search, R = 1 (1 or 2 check) | 0.51 / 0.53 | 4.71%, 4,376 | **5.04%** (1.47 + 3.57), 4,457 |
| pool, 2 banks, 1 search, R = 2 | 0.29 | 1.53%, 6,549 | 1.72% (1.67 + 0.05), 6,583 |
| pool, 4 banks, 1 search, R = 2 | 0.28 | 1.65%, 8,312 | 1.99% (1.93 + 0.06), 8,424 |
| the ring's six | | as v6 | as v6 (above) |

- **The pool at R = 2 with two search units now settles**: 4,656 to 4,733 (+1.7%); in v6 it moved 3,546 to
  4,458 (+26%). That instability was the catch-up gap: on the longer run more pulsing episodes, each a few
  missed blocks; with the fix those blocks are answered, late, from the start.
- **The pool at R = 1 still crosses 5% at 10,000 blocks** (4.99% to 5.12% by seed): it qualifies at 2,000
  but not at 10,000. Its false alarms are the stale case a hold would catch, and at R = 1 there is seldom a
  buffer to hold. The front's fast step is then the pool at R = 2 with two search units (51%, 4,733 at
  10,000 blocks), and the front keeps three steps.

## The K table (v7, 2026-12-01)

`dse/pool_holds.py`: the pool at R = 2, 2 banks, A = 16, 2 search units, 1 check unit, catch-up, with a chain of
K held blocks a channel (a pysim study; the design is K = 1); `siteg`, seeds 1 to 3, 2,000 blocks; against the
golden:

| K | block error | miss | false alarm | delay p90 | delay p99 |
|---|---|---|---|---|---|
| 1 (the design) | 1.09% | 1.08% | 0.02% | 2,423 | 4,656 |
| 2 | 0.91% | 0.01% | 0.90% | 2,432 | 7,780 |
| 4 | 0.54% | 0.02% | 0.52% | 2,434 | 12,143 |
| 8 | 0.32% | 0.07% | 0.25% | 2,470 | 18,216 |

The pool's hold depth trades error for delay as the ring's R does (the ring with catch-up and 2 search units:
R = 4, 1.07% at 6,309; R = 8, 0.52% at 12,214). At equal error the pool is no slower: K = 4, 0.54% at 12,143
against the ring at R = 8, 0.52% at 12,214, at 51% of the part against 77%. The p90 does not move: only the
pulsing emitters' blocks wait.

## The catch-up fix at RTL (2026-12-01, branch `lab/aoa-site-c12`)

The user's decision (2026-12-01): the fix of *Why the pool with catch-up misses about 2%*, which pysim has since
629fc161 (`capture.CaptureDecide`), in the pool's catch-up decide body too. All numbers Vitis HLS / Vivado /
xsim 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns.

**The body** (`src/aoa_capture_task.h`, `end_of_block_pool_cu`, its holds pass): a channel caught up at this
block's end (`ready`: the answer made its held block count, so it is notified from that buffer now) counts as
pending with the new job's kind -- a search when it is notified as an arrival, its state still `ABSENT` in the
pass -- so block `n`, after that job's block and still in `cur`, is held if it crosses the threshold the new job
watches (below departure for a search, at or above arrival for a check). Everything else unchanged; one held
block a channel (`pool_holds > 1` is pysim's study only, refused by `_check_hls`). Only the catch-up task
instantiates the changed template (`end_of_block_pool_cu`); the ring's builds do not compile it (it is under
`AOA_CAPTURE_POOL`), so the ring's capture gates were not rerun -- the header's two added comment lines shift its
line numbers only. The pool without catch-up is rerun below, unchanged.

**The scenarios.** `hold12` exercises the fix as it stood: at block 2 stream 1 is caught up (its held block 1
notified as a departure) and now holds block 2 itself for the check, which is then notified as the arrival --
`(2, 1, ARRIVAL)` where it was `(3, 1, ARRIVAL)`. Its answer table answered `(1, 3)`, so the arrival would never
have been answered and its later hold never resolved: the answer is now `(1, 2)` (`capture_system.HOLD12_ANSWERS`),
and the story is the same a block earlier (five notifications, two caught up, four holds, each notified or
freed). **`pulse12`** is new (`capture_system.PULSE12_TONES`): one stream on at blocks 0, 2, 6 and 7, then
another stream (the other bank) the same from block 13, 26 blocks, each answer its block's truth, 1.5 blocks
late. Each stream is caught up and holds the block it is caught up at four times, alternating -- a departure
and the on block held for the new check (its blocks 2 and 6), an arrival and the off block held for the new
search (4 and 8) -- then is caught up once with nothing to hold (the block is off; the check watches above),
and goes idle: twelve notifications, ten caught up, ten holds. It keeps one notification outstanding at a
time, as `hold12`: a first version with two streams pulsing at once failed csim for that reason alone -- csim's
controller answers each notification a firing later (`delay` 1) and cannot follow the stand-in's queue, which
answers one at a time -- so it was redesigned, the body not changed.

**csim** (`capture_csim`, against `CaptureBench(store="pool", catch_up=True)`, every notification, counter,
bank word and `BufAlloc`, word for word): `siteg`, `hold12` (R = 4), `nohold12` (R = 1) and `pulse12` (R = 2),
both bank shapes: **8 pass**.

**csynth**: the holds loop takes the new condition a stage deeper at three points -- 2 x 512 at R = 4 and 8,
4 x 256 at R = 2 (depth 2 -> 3, 12 -> 13 cycles; 4 x 256 at R = 4 and 8 were 3 already) -- and the end of block
is a cycle longer there (its worst case 101 -> 102); elsewhere every loop as before. Every loop II = 1. The
tops, est. clock and LUT / FF, before -> after (64 DSP, 0 BRAM_18K each, as before):

| with catch-up | R = 1 | R = 2 | R = 4 | R = 8 |
|---|---|---|---|---|
| 2 x 512 | 2.842 -> 2.887 ns; 12,127 -> 12,197 / 8,969 -> 8,961 | 2.888 -> 2.888; 12,811 -> 12,889 / 9,208 -> 9,201 | 2.901 -> 2.799; 13,656 -> 13,734 / 9,605 -> 9,625 | 2.863 -> 2.796; 15,068 -> 15,146 / 10,151 -> 10,171 |
| 4 x 256 | 2.795 -> 2.795; 15,085 -> 15,155 / 11,036 -> 11,036 | 2.896 -> 2.844; 16,127 -> 16,205 / 11,315 -> 11,359 | 2.861 -> 2.861; 16,835 -> 16,913 / 11,695 -> 11,695 | 2.780 -> 2.780; 18,401 -> 18,479 / 12,273 -> 12,273 |

The fix costs 70 to 78 LUT.

**The end of the block, re-measured** (the decide loop deeper at three points, so the user's item 3):
`capture.POOL_CU_C12_CYCLES` **16 -> 17 at (2 x 512, R = 4), (2 x 512, R = 8) and (4 x 256, R = 2)**, the rest as
before; `end_cycles_of(True, ...)`:

| | R = 1 | R = 2 | R = 4 | R = 8 |
|---|---|---|---|---|
| 2 x 512 | +15 (59) | +15 (59) | **+17 (61)** | **+17 (61)** |
| 4 x 256 | +14 (59) | **+17 (62)** | +17 (62) | +17 (62) |

On the twelve catch-up runs (82 notifications) **every one within a cycle, 58 exact**; under the old constant 5
were 2 cycles late at RTL, all at the three points. The rest is as recorded before: each run's first notification
a cycle later at RTL (as without catch-up), and stream 1's caught-up departures -- `hold12`'s at block 2,
`pulse12`'s at 2, 6 and 10 -- a cycle earlier (not traced; `pulse12`'s other stream's are exact). **This changes
the study's model**: the pool with catch-up ends a block a cycle later at those three points, one of them a
design of the ten best (4 banks, R = 2); the cloud side's v7 re-run of the pool's catch-up records should be made
with it (the constant is read by `end_cycles_of`, through `AoaSystem`). pysim's logic is unchanged.

**XSI** (`tests/examples/test_aoa_capture_pool.py`, every pool run rebuilt on the new header): **100 gates pass**
-- the pool without catch-up exactly as before (every notification, buffer, counter and pinned cycle), the
catch-up runs word for word against pysim with the fix, each notification within a cycle on the re-measured
model, the last cycles a cycle later at the three points (`siteg` 2 x 512 R = 4 32,851 -> 32,852; `hold12` 2 x 512
R = 4 and 8 20,353 -> 20,354; `hold12` 4 x 256 R = 2 20,354 -> 20,355), the rest unchanged; `pulse12`'s pinned
(49,510 / 63,218 at 2 x 512, 49,513 / 66,866 at 4 x 256). `WANT_XSI_GATES` **614 -> 624** (`pulse12`'s ten; 624
collected with the quarantine off). The fast tests: `hold12`'s notifications pinned anew, `pulse12`'s
(`test_a_caught_up_channel_holds_the_block_it_is_caught_up_at`) -- its sequence, every hold and the channel
idle at the end -- and the end-of-block model's values.

**Implementation** (`capture_impl.py run --pool --catch-up --R 1 2`, the decide loop's depth changed at R = 2;
Vivado 2025.1, out of context at 4 ns, the device's sub-top, before -> after; the after records are in
`capture_impl_cufix.json` -- `capture_impl.json` keeps the study's measurements, whose synthesis and place-and-route
seconds `dse/replay_site.py` charges, since these ran beside four xsim jobs and their seconds are not comparable
(the user's decision, 2026-12-01)):

| with catch-up | WNS (ns) | WHS (ns), after | LUT | FF | RAMB36 + RAMB18 | worst path (levels), after |
|---|---|---|---|---|---|---|
| 2 x 512, R = 1 | +0.299 -> **+0.236** | +0.020 | 12,221 -> 12,208 | 15,056 | 56 + 2 | the front's address into a bank's block RAM (0) |
| 4 x 256, R = 1 | +0.256 -> **+0.295** | +0.003 | 11,668 -> 11,658 | 16,066 | 56 + 4 | the front's address into a bank's block RAM (0) |
| 2 x 512, R = 2 | +0.211 -> **+0.290** | +0.024 | 12,709 -> 12,799 | 15,439 -> 15,386 | 114 + 0 | the sample stage's energy sum (10) |
| 4 x 256, R = 2 | +0.190 -> **+0.245** | +0.024 | 12,157 -> 12,096 | 16,550 -> 16,578 | 112 + 4 | the front's address into a bank's block RAM (0) |

**Every point still closes 4 ns**; the worst paths are the front's and the sample stage's, none in the decide
stage. After implementation the LUT moves by -61 to +90 (the csynth's +70 to +78, optimised differently).

**The whole DUT** (*At RTL: the pool's whole DUT*): both designs rebuilt and rerun on the new body and pysim's fix
-- `compare` clean, and every count, decision, per-block rate, job residual, p99 and last cycle exactly as
pinned: on those 200 blocks of `siteg_load0.25` no outcome depends on a caught-up block's hold. Its 8 gates pass.
The fast aoa set: 195 passed, 2 skipped.

## At RTL: the paper's two designs (2026-12-01, branch `lab/aoa-site-c12`) -- stopped at the cycle bar

The pool and the ring the paper needs, and the pool with two search units (the front's fast end): 2 x 512,
16 x 16, one check unit, two words a cycle, catch-up on; 1,000 blocks of `siteg` (full load), seed 1, at the
RTL's 2,083 cycles a block (2,125,060 cycles), against pysim v7 at the same pacing (`dut_rtl.model`). Vitis HLS /
Vivado / xsim 2025.1, `xczu48dr` at 4 ns. `dut_rtl.SIX_RUNS[0]`, `[2]`, `SEVEN_RUNS[0]`; the record
`examples/aoa_detect/dut_rtl_paper.json`. Run four side by side (with the six's other designs) on the 8 cores.

**The harness, changed for this** (`dut_rtl.py`): each job's class (`job_classes`: alone, queued behind its
kind, overlapping another unit's read, both; late); a pool of several units traced (`unit_jobs`: the probes on
the nets between the controller's device and each unit -- the dispatch's outputs and the arbiter's inputs; the
dispatch is first in, first out over the controller's jobs, so the k-th job sent across the pool is the k-th
notification of its kind, and a unit holding one credit answers its i-th job with its i-th result; pysim's
units' own logs give its unit and times by tx_id); and **the block delay from the RTL's state messages**
(`rtl_commits`), where pysim stamps its job log -- before, the RTL's commit was its take of the result, 7 cycles
earlier, which put the two load-0.25 runs' p99 8 to 9 cycles under pysim's; now 1.2 and 0.2 (their gates
re-pinned under v7, 8 pass).

| | pool, R = 2 | ring, R = 4, 16 credits | pool, R = 2, two search units |
|---|---|---|---|
| notifications, state messages (RTL = pysim) | 941 | 949 | 951 |
| search / check jobs and results | 475 / 466 | 481 / 468 | 479 / 472 (every job on the same unit in both) |
| decisions (the same set) | 930 | 932 | 938 |
| counters read back (blocks, notified, dropped) | 1,000, 941, 0 | 1,000, 949, 0 | 1,000, 951, 0 |
| block error (miss + false alarm), against the golden, RTL = pysim | **1.481%** (1.481 + 0) | **1.249%** (0.159 + 1.090) | **1.111%** (1.111 + 0) |
| block delay median, RTL = pysim | 59 | 67 | 59 |
| p90, RTL / pysim | 4,106.9 / 4,102.0 | 4,156.0 / 4,161.4 | 2,424.0 / 2,421.0 |
| p99, RTL / pysim | 6,487.39 / 6,482.39 | 6,583.28 / 6,592.00 | 4,680.12 / 4,673.76 |
| xsim 2025.1 | 7,711 s (276 cycles a second) | 7,725 s (275) | 10,612 s (200) |

**Exact in every count, the decisions and the block error's two rates, all three.** (pysim's ring has 5 late
reads; the RTL's are not counted apart, its decisions are the same.)

**The cycles: not all explained -- the stop.**

- **The pool**: 754 of 941 notifications exact, 186 a cycle to five sooner at RTL (the controller's message
  cycles, Part B), one a cycle later. Answers by class: alone and queued -1 to +6 (pysim's front a few cycles a
  read ahead); overlapping -20 to -15 or -1 to +5 (two readers at once). 12 jobs beyond -20 / +8: two inherit the
  job before them in their unit's queue (+21, +22 after +20), the rest -- +20, -37 (two checks), -49 (one search)
  -- **not explained**.
- **The ring**: **its notifications are 12 cycles sooner at RTL** (838 of 949 at -12, the rest -11 to -17) --
  **explained, a pysim difference**: the ring's catch-up end of block depends on R (csynth 2025.1: its scan
  loop 28 cycles at R = 8, 16 at R = 4; the end of block's worst case 111 against 99), and pysim's
  `capture.END_CYCLES_C12` (67 with catch-up) was measured at R = 8 only (Part A's gates are all at R = 8). So
  pysim's ring with catch-up at R = 4 notifies 12 cycles late; without catch-up the scan is 14 at either R (no
  difference expected). Not changed: it moves the ring's records at R < 8 (the user's decision). Each answer
  carries the -12. Two notifications a block sooner (-2,094, -2,095): a job answered tens of cycles sooner at
  RTL, its channel caught up a block earlier. **218 of 949 jobs' service time** (answer less notification) **off
  by more than -1 / +6, not explained**: checks overlapping a search +13 to +16, -3 to -6, +33 to +35 (the ring's
  check reads its block, then its header: two reads to interleave with a search's), a search queued behind a late
  one +196, and chains behind it.
- **The pool with two search units**: as the pool's, and a cluster of 36 searches alone at -14 to -17 at the
  unit's port (not explained).

**The six's other runs** (the first prompt): the pool on 4 banks (R = 2) **parted on a count**: `compare` failed
on the counters, 939 notifications at RTL against 937, the decisions two more at RTL (stream 6 at blocks 223 and
224). Stream 6's search answer reached the capture at block 223's last word + 1 at RTL and + 12 in pysim, either
side of the capture's drain of its answers, so the RTL notified block 223 and pysim did not -- a cycle-level
difference flipping a decision, as Part D's design 4. The other three (xsim 2025.1, 5,792 to 6,789 s each):

| | ring with catch-up, R = 8 | pool without catch-up, R = 2 | ring without catch-up, R = 4 |
|---|---|---|---|
| notifications, RTL / pysim | 971 = 971 | 901 = 901 | **900 / 901** |
| decisions | 956, the same set | 890, the same set | **888 / 890** (5 only at RTL, 7 only in pysim) |
| block error (miss + fa), RTL = pysim | 0.585% (0.159 + 0.427) | 6.830% (0.053 + 6.777) | -- |
| delay median / p90 / p99, RTL; pysim | 67 / 4,388.4 / 12,837.28; 67 / 4,382.8 / 12,836.00 | 44 / 2,403.0 / 6,376.60; 44 / 2,400.0 / 6,386.32 | -- |
| notifications exact | 865 of 971 (the rest -1 to -5, +1 four; one a block sooner) | 721 of 901 (-1 to -6, one +1) | -- |

**The ring at R = 8 confirms the end of block's explanation**: its notifications are exact (865 of 971), no -12 --
`END_CYCLES_C12` was measured at R = 8. **The ring without catch-up at R = 4 parts on a late read**: at block
328 four searches queue; stream 2's, the fourth, reads its block about three blocks later, against the ring's
four-deep overwrite -- in time in pysim (decided at 328), late at RTL (decided at 334); the paths rejoin within a
dozen blocks (5 decisions only at RTL, 7 only in pysim; pysim 1 late read). `compare` passed: the device-level
pysim (`dut_rtl.dut_system`) gives the RTL's counts, so it is the study's model that parts there, on a
cycle-level difference at the overwrite boundary.

**Stopped**: no gates added for these (`WANT_XSI_GATES` stays 624), the out-of-context implementation of the
whole DUTs not started. Open for the user: (1) the ring's end of block by R in pysim; (2) tracing the front's
service of two readers at RTL (a window of the run with `trace=True` around a few of the outliers) -- if pysim's
front (`MemSlaveAdaptor`, the crossbar) must change, a framework change; (3) whether to gate what is exact (the
counts, decisions, rates, and the residuals pinned as measured) meanwhile.

## The threshold study (v7, 2026-12-01)

`dse/thresholds.py`: the capture's two energy thresholds -- the arrival threshold (`pfa_gate`, the gate's
false-alarm target that sets `tau_e`) and the departure ratio (`depart_gate_ratio`) -- are registers the host
writes, so each pair is a pysim run: no csynth, no implementation, no calibration. The golden moves with them,
so the score is **against the truth** (block error = miss + false-alarm rate). Tuned on seeds 4 to 6, scored on
the held-out seeds 1 to 3 (fixed before tuning), full load, 2,000 blocks, three designs; a grid of `pfa_gate`
1e-4 to 1e-2 by five and the ratio 0.96 to 1.04 by five: 243 runs, 1.0 hour of simulation on one core, about
15 minutes on four.

**The grid's range.** The arrival threshold is 3.7% to 5.9% above the noise's mean energy (8,192 degrees of
freedom: the noise spreads 1.6% of its mean). A first grid with ratios 0.5 and 0.7 put the departure
threshold below every block of noise, so no stream ever left (99% false alarms): kept in the records, left out
of the tuning.

**On the tuning seeds** (block error against the truth, mean of seeds 4 to 6):

| design | ratio 0.96 | 0.98 | 1.0 | 1.02 | 1.04 |
|---|---|---|---|---|---|
| pool, 2 search, R = 2, `pfa_gate` 1e-3 | 11.38% | 2.28% | 1.52% | 1.51% | 1.53% |
| pool, 2 search, R = 2, `pfa_gate` 1e-4 / 1e-2 at ratio 1.0 | | | 1.51% / 1.85% | | |
| pool, 1 search, R = 2, `pfa_gate` 1e-3 | 11.55% | 2.83% | 2.09% | 2.09% | 2.11% |
| ring, 2 search, R = 4, `pfa_gate` 1e-3 | 11.48% | 2.44% | 1.67% | 1.65% | 1.65% |

A ratio below 1 puts the departure threshold near the noise's mean (0.7% above it at 0.96), so a block of
noise alone often fails to fall below it: a stream stays active blocks after its emitter has gone, and those
blocks are false alarms. Above 1 the surface is flat. The arrival threshold matters little from 1e-4 to 3e-3 and
costs at 1e-2 (more searches, more false alarms).

**Held out** (seeds 1 to 3, against the truth):

| design | the tuned pair | its block error, p99 | the default (1e-3, 1.0) |
|---|---|---|---|
| pool, 2 search, R = 2 | 1e-4, 1.0 | 1.64% (1.64 + 0.01), 4,656 | 1.63% (1.58 + 0.05), 4,656 |
| pool, 1 search, R = 2 | 1e-4, 1.0 | 2.10% (2.05 + 0.05), 6,545 | 2.07% (1.99 + 0.08), 6,549 |
| ring, 2 search, R = 4 | 1e-2, 1.02 | 1.62% (0.49 + 1.13), 6,409 | 1.64% (0.53 + 1.10), 6,309 |

**The defaults are at the optimum**: the thresholds derived from the false-alarm targets (`GoldenConfig`) are
on the flat part of the surface, and the tuned pairs match them on the held-out seeds to 0.03 points. What the
study shows is the method -- 243 evaluations of a register setting in a quarter of an hour, none needing a tool
-- and the surface's one cliff: the departure ratio must not go below 1.

**The lighter loads in v7** (the pool re-run there too; `summarize_v5`): load 0.75 passes as well -- 33 / 112 /
152 qualifying at 50% / 65% / 80% (92 ring, 60 pool at 80%), a front of three steps, best p99 2,808 at 65% -- and
load 0.5 fails on its front of two steps (71 / 196 / 238 qualifying). The rule's choice, the heaviest load that
passes, is full load as before.

**Refreshed (2026-12-01)**: the lab's HLS catch-up fix made the pool's catch-up end of block a cycle longer at
(2 banks, R = 4) and (4 banks, R = 2) (`capture.POOL_CU_C12_CYCLES` 16 -> 17); v7's records there were re-run
(every load, the short traces, the 10,000-block runs), then the agents' tables and the replay. Nothing the
study reports moved but the front's 4-bank design (p99 8,311 -> 8,312; at 10,000 blocks 8,425 -> 8,424) and
the replay's RTL-on-500-blocks arm at 65% (36.9 -> 36.8 h).

## Model v8: the ring's catch-up end of block by R (2026-12-01)

The user's decision (the lab's open decision 1 of *At RTL: the paper's two designs*): `capture.RING_CU_SCAN_C12`,
the ring's catch-up window scan by R from csynth 2025.1 -- 28 cycles at R = 8 (where `END_CYCLES_C12` was
measured), 16 at R = 4 -- so the ring's catch-up end of block is 67 at R = 8 and 55 at R = 4, the 12 cycles the
whole DUT at R = 4 showed. R = 2 is not measured: 3 a slot would give a scan of 10, below the 14 without catch-up,
so it is taken as 14 (an end of block of 53) until its csynth report is read; the ring at R = 2 does not qualify.
Cache v8: v7 with the ring's catch-up records at R = 2 and 4 re-run (every load, the short traces, the 10,000-block
runs, the thresholds study's ring design), the agents' tables and the replay rebuilt.

What moved: the rule, the front and every pool number, nothing. The paper's ring (R = 4, one search unit) 1.88% ->
1.89% block error, p99 6,615 -> 6,603 (median 67 -> 55: the end of block itself); the ring at the pool's memory
(R = 2) 10.1% -> 9.9%; the ring's fastest qualifying design 6,307 -> 6,295; the replay's arms by at most 0.15 h.

## Model v8 at RTL, the C = 12 costs and the resource model (2026-12-01, the lab, branch `lab/aoa-site-v8`)

The user's five steps after model v8. Vitis HLS, Vivado and xsim **2025.1**, `xczu48dr-ffvg1517-2-e`, 4 ns.

### 1. The ring's catch-up scan at R = 2: 15 cycles, not 14

Read from the csynth reports already built (the ring's capture with catch-up, out-of-context roots
`examples/aoa_detect/impl_c12/rtl512/` and `rtl256/`, Vitis HLS 2025.1), both bank shapes alike:

| R | scan loop: pipeline depth, II, trip count, latency | scan module, worst case | end of block (`end_of_block`), worst case |
|---|---|---|---|
| 2 | 2, 1, 12, 13 | **15** | 98 |
| 4 | 3, 1, 12, 14 | 16 | 99 |
| 8 | 4, **2**, 12, 26 | 28 | 111 |
| no catch-up (any R) | | 14 | 97 |

The scan is not 3 cycles a slot: its depth grows with R and at R = 8 its II goes to 2. At R = 2 it is **15**, one
cycle above the floor of 14 v8 assumed. So `RING_CU_SCAN_C12[2]` should be **15**, and the ring's catch-up end of
block at R = 2 **54 cycles** (2 x 512, 16 credits), not 53 -- from csynth, not yet seen at RTL. The model is not
changed (the user's decision; the ring at R = 2 does not qualify).

### 2. The ring with catch-up at R = 4 against v8: the -12 gone, a knife edge exposed

The paper's ring (2 x 512, 16 x 16, one search and one check unit, 16 credits) again, `dut_rtl.V8_RUNS[0]`, the
build reused: 1,000 blocks of `siteg`, seed 1, xsim 2025.1 (2,487 s, beside the run below), `compare` clean against
the device pysim. Against the study's model v8 (record `examples/aoa_detect/dut_rtl_v8.json`):

- **The -12 is gone**: of the 289 notifications before block 328, 261 exact, 27 one to five cycles sooner at RTL
  (the controller over a burst of messages, as in the pool's runs), one a cycle later. v7 had 838 of 949 at -12.
- **But the counts part, on a knife edge**: RTL 949 notifications, v8 948; 932 decisions each, two only at each
  side -- RTL (block 331, stream 2, arrival) and (337, 9, departure), v8 (328, 2, arrival) and (338, 9, departure).
  The block error 1.249% at RTL (0.159 miss + 1.090 false alarm) against 1.296% in v8 (0.159 + 1.137: one more
  empty block reported present).
- **The knife edge**, traced: at block 328's end four searches queue (streams 4, 8, 10, 2). In v8 the fourth
  reads its block by 6,790 cycles after block 328's last word; block 332 overwrites that slot from its first word,
  6,797 -- 7 cycles to spare. At RTL each search ends a few cycles later (the third 3 cycles later, its result at
  6,477 against 6,474) and the fourth's read crosses 6,797: the header names block 332, the read is late (its
  result at 7,146), and the stream is notified again at block 331. **v7 matched only by coincidence**: its
  notifications 12 cycles late made its own read late too. The same knife edge as v7's ring without catch-up at
  R = 4 (*At RTL: the paper's two designs*).
- **Not gated** (the user's condition: exact). The bar's other conditions hold: the parting is a knife edge,
  explained to the cycle, and the device-level pysim gives the RTL's counts.

### 3. The replay's optimum at 65% and 80%: the pool with catch-up at R = 1, two search units -- exact

Never built before: `dut_rtl.V8_RUNS[1]` (2 x 512, 16 x 16, two search units and one check unit, R = 1), 1,000
blocks of `siteg`, seed 1; csynth, the system top and xsim 2025.1 (4,151 s in all, xsim 3,476 s, beside the run
above), `compare` clean. Against v8:

| | RTL | pysim v8 |
|---|---|---|
| notifications, state messages | 919 | 919 |
| search / check jobs and results | 464 / 455 (each job on the same unit in both) | 464 / 455 |
| decisions | 908, the same set | 908 |
| counters (blocks, notified, dropped) | 1,000, 919, **54** | 1,000, 919, 54 |
| block error (miss + false alarm), against the golden | **4.564%** (1.958 + 2.607) | 4.564% (1.958 + 2.607) |
| block delay median / p90 / p99 | 59 / 2,420.0 / 4,482.92 | 59 / 2,417.8 / 4,495.96 |

**Every count, the decisions, the 54 drops and both rates exact**; the p99 13 cycles (0.3%) under. Per job, as
the pool with two search units at R = 2 (*At RTL: the paper's two designs*): notifications 729 of 919 exact, the
rest 1 to 9 cycles sooner but one; checks alone or queued -1 to +3; overlapping reads -16 to -20 (and -35 to -38,
thirteen checks); searches +1 to +5 at the unit's port, with the same unexplained cluster at -14 to -17 (43 searches
with nothing beside them). At 2,000 blocks this design's block error is 4.71% in pysim; here, on 1,000, it is under
the bar at RTL too.

### 4. The costs at C = 12, timed from empty roots on the idle machine

`examples/aoa_detect/c12_costs.py` (the C = 8 counterpart is `calib_cost.py`); the record
`examples/aoa_detect/c12_costs.json`, each item with its source, start time, load and the other tool processes at its
start (none, every item). Vitis HLS / Vivado / xsim 2025.1, the lab machine (8 cores), each item in a fresh root.
`dse/costs.py` and `replay_site.py` are not touched: the user re-prices from the file.

**Each block: csynth, then implementation out of context at 4 ns** (`export_design -flow impl`; the units at the
paper's ring shape, 2 x 512, R = 4):

| block (top) | csynth | implementation | total | implemented LUT / FF / DSP / BRAM_18K; WNS | C = 8's price (`costs.COST`) |
|---|---|---|---|---|---|
| search unit 16 x 16 (`aoa_srch_c12_2b_r4_o1`) | 333 s | 3,277 s | **3,610 s** | 88,123 / 129,362 / 1,066 / 366; +0.044 ns | 511 + 7,654 s |
| search unit 8 x 8 (`aoa_srch_c12_2b_a8_r4_o1`) | 71 s | 1,298 s | **1,369 s** | 27,907 / 43,322 / 291 / 345; +0.274 | 68 + 2,233 s |
| check unit (`aoa_check_c12_2b_r4`) | 21 s | 432 s | **453 s** | 2,601 / 3,783 / 62 / 45; +0.828 | 36 + 150 s |
| controller, pools (1, 1) (`aoa_ctl_c12_1s1c`) | 17 s | 361 s | **378 s** | 1,660 / 1,954 / 0 / 1; +1.498 | 18 + 150 s |
| controller, pools (2, 1) (`aoa_ctl_c12_2s1c`) | 18 s | 373 s | **391 s** | 2,504 / 2,890 / 0 / 1; +1.208 | 18 + 150 s |
| a dispatcher (`stream_dispatch`: 2 workers, 128 bits, first free, 1 credit) | 15 s | 346 s | **361 s** | 923 / 1,532 / 0 / 0; +1.478 | 20 s (csynth) |
| the crossbar at 512 bits (4 masters; generated 26 s) | synth 54 s | 75 s | **183 s** | 5,450 / 2,438; WNS +0.342, WHS +0.042 | 180 s |
| the crossbar at 256 bits (generated 26 s) | synth 49 s | 70 s | **172 s** | 2,438 / 1,398; +0.703, +0.043 | 180 s |

The search unit at C = 12 implements in less than half of C = 8's time (3,277 against 7,654 s for 16 x 16). The
small blocks' implementation is about 6 minutes each (`export_design`'s whole flow), not the 150 s priced.

**Each device's calibration harnesses** (the C = 12 gates' systems through `compare`; seconds by step kind):

| harness | seconds | csynth | system top | xsim | points |
|---|---|---|---|---|---|
| capture, the ring (Part A) | 744 | 277 | 264 | 200 | 2 x 512: 365, 4 x 256: 379 |
| capture, the pool (with and without catch-up) | 1,360 | 463 | 526 | 368 | 668, 692 |
| controller (Part B) | 28 | 18 | 0.1 | 9 | 2 + 2 units (its `compare` a known per-stream order difference, `test_aoa_controller_c12.py`'s strict xfail: accepted) |
| check unit (Part C) | 222 | 72 | 105 | 45 | 111, 111 |
| search unit (Part C) | 1,660 | 869 | 211 | 578 | 2 x 512 16 x 16: 596, 8 x 8: 231; 4 x 256: 603, 230 |
| the 256-bit window, two readers (Part C) | 66 | 30 | 26 | 10 | |
| the whole DUT (Part D): the pool without catch-up, 200 blocks of load 0.25 | 728 | 432 | 27 | 269 | 458,660 cycles: **1,706 cycles a second** of xsim alone (1,162 with another run beside it) |

### 5. The resource model against Vivado: the whole DUT out of context at 4 ns -- one of three done

`examples/aoa_detect/dut_impl.py`: the system top `dut_rtl`'s flow renders, with every kernel's csynth Verilog and the
crossbar IP, synthesized, placed and routed in one out-of-context run (the framework's `system_synth.synth_tcl`, with
hold slack and a timing summary added and a 6-hour limit), on `xczu48dr-ffvg1517-2-e` at 4 ns, Vivado 2025.1.
Record `examples/aoa_detect/dut_impl.json` (per design, with each instance's counters); against
`dse.space.resources` (block RAM in RAMB36 units, a RAMB18 a half).

| design | LUT | FF | DSP | RAMB36 + RAMB18 (RAMB36 units) | WNS / WHS | Vivado |
|---|---|---|---|---|---|---|
| **pool, catch-up, R = 2** (the paper's) | 108,386 (model 93,712: **x1.157**) | 155,364 (133,162: **x1.167**) | 1,192 (1,132: x1.053) | 274 + 107 = 327.5 (311.5: x1.051) | **-0.419 ns** / +0.021 ns | 2,699 s |
| ring, catch-up, R = 4 (the paper's) | not yet run | | | | | |
| pool, catch-up, R = 2, two search units | running at the time of writing | | | | | |

- **The whole DUT does not close 4 ns**: WNS -0.419 ns, the worst path inside the 16 x 16 search unit's systolic core
  (`systolic_engine_core_task`, 4 logic levels) -- the unit alone closed with +0.044 ns (step 4). Placed beside the
  rest it misses by 0.42 ns.
- **The resource model is low by 5 to 17%**: LUT and FF most (+16%, +17%), DSP and block RAM +5%.

**State when the session was cleared** (2026-12-01, about 23:30):
- The two whole-DUT runs at once took about 30 GB of the machine's 31 (each Vivado about 5 GB plus four synthesis
  helpers of about 3 GB): the ring's run was stopped to free memory; **run one design at a time**.
- The pool with two search units was still running (`dut_impl run --which 0 2`, its Vivado in
  `/tmp/claude-1000/wf/impl_dut/poolcu_2b_a16_2s1c_r2_s1_b1000/`); its result lands in
  `examples/aoa_detect/logs/dut_impl_poolcu_2b_a16_2s1c_r2_s1_b1000.json`.
- To finish (from the worktree, the venv active, `PYTHONPATH` the worktree):
  `python -m examples.aoa_detect.dut_impl run --which 1 --root /tmp/claude-1000/wf/impl_dut` (the ring, alone, about
  45 minutes), then `python -m examples.aoa_detect.dut_impl report --which 0 1 2` (writes `dut_impl.json`), the table
  above completed, committed.

**Outside the repository** (not committed, for reference): the v8 runs' build roots under `examples/aoa_detect/rtl_dut/`
(the pool at R = 1's is a link to `/tmp/claude-1000/wf/rtl_dut/`, lost if `/tmp` is cleared); step 4's roots under
`/tmp/claude-1000/wf/costs/`; the agentic pilots' records in `~/sundeep/dse_runs/aoa_site/` (summarized in
`docs/evaluation/agentic_dse/site_pilots.json`); the API key in `~/.secrets/anthropic_api_key`.

## Re-priced from the measured C = 12 costs; the ring's R = 2 scan (2026-12-02)

The user's decisions on the lab's report: `capture.RING_CU_SCAN_C12[2]` = 15 (measured; the ring's catch-up
records at R = 2 re-run in v8: 9.93% block error, p99 4,176, no other record moves); the replay priced from
`c12_costs.json` (`replay_site.synth_cost` / `calib_cost`: each block's measured csynth and implementation, each
device's calibration point, xsim 1,706 cycles a second alone; the controller at pools other than (1, 1) and
(2, 1) takes (2, 1)'s time, the per-design RTL build steps keep their estimates). The agents' tables rebuilt; the
service still charges what the replay charges, to the second.

The replay, re-priced (median tool hours, the share finding the best; at 50% / 65% / 80%):

| arm | before (estimated costs) | measured costs |
|---|---|---|
| pysim (TPE, 5 confirmed) | 15.0 / 19.1 / 19.2 | 16.0 / 18.7 / 19.0 (93% / 100% / 100%) |
| RTL, 2,000 blocks | 45.1 / 75.0 / 82.6 | 33.8 / 54.2 / 59.3 (93% / 100% / 100%) |
| RTL, 500 blocks, 5 confirmed | 24.5 / 36.7 / 38.5 | 19.9 / 28.2 / 29.5 |
| RTL, 200 blocks, 5 confirmed | 19.4 / 29.1 / 31.0 | 16.4 / 23.3 / 24.8 (97% / 7% / 3%) |
| random | 35.6 / 68.0 / 83.2 | 27.7 / 50.0 / 60.5 |
| pysim sweep | 17.5 / 22.7 / 23.1 | 19.4 / 24.0 / 24.4 |

pysim's advantage over RTL on the full trace falls from 3.0-4.3 to **2.1-3.1** times: RTL is cheaper (xsim alone
1,706 cycles a second, not 1,162 timed beside another run) and calibration dearer (3.3 to 3.6 hours a search,
measured, against about half an hour estimated). Synthesis is about 9 hours in every arm either way (the search
unit 1.0 h, not 2.3, but the small blocks 6 minutes each, not 2.5). Against RTL on 500 blocks pysim's lead is
1.2 to 1.6 times. Who wins and what each arm finds is unchanged.

## The study on the systolic core v2 (2026-12-03, the lab, branch `lab/c12-v2`)

The systolic core v2 is on main (PR #408, `cb526d77`): at `Pmax` 1 the search unit's engine is the RTL array
(`systolic_array.v`) between the HLS feeder and collector, the `no_store` option retired, the unit re-fitted in
pysim (`units.ENGINE_FED_CYCLES` 1,745 / 4,000 cycles at 16 x 16 / 8 x 8, +30 / +20 on the HLS core). The cloud
re-runs the study on it (cache v9); the lab's two measurements on the new core. Vitis HLS / Vivado / xsim 2025.1
throughout, the lab machine (8 cores), otherwise idle; every build root under `/tmp/claude-1000/wf/c12v2/`, deleted
once recorded.

### 1. The C = 12 costs again, from empty roots on the idle machine

`python -m examples.aoa_detect.c12_costs --root ... --keep-before before_core_v2 --items search8 search16 cal_search
cal_dut cal_controller cal_window xbar512 xbar256 cal_check` (16:14 to 17:08, one item at a time, each in a fresh
root). Each re-timed entry of `examples/aoa_detect/c12_costs.json` keeps the one it replaced under
`before_core_v2` (`c12_costs.py --keep-before`, new); the entries not re-timed are unchanged. (Each new entry first
listed this run's own launching shell as another tool process -- its command line named the tools; `_others` now
excludes every ancestor, and the nine entries are corrected, with a note: no other tool process at any start.)

**The search unit: csynth, then implementation out of context at 4 ns** (the paper's ring shape, 2 x 512, R = 4;
now `core_impl`, the wrapper and its RTL array, default placement -- the HLS core's was `export_design -flow impl`):

| | csynth | implementation | total | implemented LUT / FF / DSP / BRAM tiles; WNS |
|---|---|---|---|---|
| 16 x 16, core v2 (`aoa_srch_c12_2b_r4`) | 47 s | 996 s | **1,043 s** | 28,256 / 90,286 / 1,065 / 173.5; **+0.235 ns** |
| 16 x 16, HLS core, `no_store` (`aoa_srch_c12_2b_r4_o1`) | 333 s | 3,277 s | 3,610 s | 88,123 / 129,362 / 1,066 / 183; +0.044 |
| 8 x 8, core v2 (`aoa_srch_c12_2b_a8_r4`) | 44 s | 501 s | **545 s** | 14,032 / 33,361 / 289 / 166; **+0.517** |
| 8 x 8, HLS core, `no_store` (`aoa_srch_c12_2b_a8_r4_o1`) | 71 s | 1,298 s | 1,369 s | 27,907 / 43,322 / 291 / 172.5; +0.274 |

The unit takes 0.29 (16 x 16) and 0.40 (8 x 8) of the HLS core's tool time, and a third (16 x 16) or half (8 x 8)
of its LUTs (FF 0.70, 0.77); the DSPs are the same; both close 4 ns with more slack. (csynth's estimate no longer
holds the array: 16 x 16 35,248 LUT / 43 DSP, against 226,322 / 1,067 on the HLS core.)

**The calibration harnesses** (the C = 12 gates' systems through `compare`; seconds by step kind):

| harness | core v2 | csynth | system top | xsim | points | HLS core |
|---|---|---|---|---|---|---|
| search unit (Part C) | **692** | 237 | 211 | 243 | 2 x 512: 16 x 16 182, 8 x 8 166; 4 x 256: 186, 160 | 1,660 (869 / 211 / 578; 596, 231, 603, 230) |
| the whole DUT (Part D): the pool without catch-up, 200 blocks of load 0.25 | **279** | 147 | 27 | 105 | 458,660 cycles: **4,377 cycles a second** of xsim alone | 728 (432 / 27 / 269): 1,706 cycles a second |

**The others, unchanged by the core, re-timed** (each within a second of before): the controller 27.6 s (27.6), the
256-bit window 66.3 (66.1), the check unit's harness 222.8 (222.3), the crossbar at 512 bits 183.8 (183.3) and at
256 bits 171.3 (172.0). Not re-timed: the captures' harnesses, the check unit, the controllers and the dispatcher.

**For the re-pricing** (not done here: the cloud re-prices on v9): `replay_site.py` reads the blocks' and
harnesses' seconds from the file, so the replay moves with it, but its xsim speed is a constant
(`XSIM_C12_MEASURED`, 1,706 cycles a second, the same design and trace as `cal_dut`'s: 4,377 now). The agents'
tables (`dse/agent/g1/`, `python -m examples.aoa_detect.dse.agent.table`) were priced from the old file:
`test_aoa_agent.py`'s two `test_the_service_charges_what_the_replay_charges` fail on this branch until they are
rebuilt (the RTL arm 77,601 s through the service against 74,210 s in the replay at 50%; both pass on the old file).

### 2. The paper's whole DUTs at RTL against pysim on the core v2

The pool with catch-up at R = 2, the ring with catch-up at R = 4 (16 credits), and the pool with catch-up at R = 2
with two search units -- 2 x 512, 16 x 16, one check unit, two words a cycle; 1,000 blocks of `siteg` (full load),
seed 1, at the RTL's 2,083 cycles a block (2,125,060 cycles) -- against pysim at the same pacing (`dut_rtl.model`,
on main `cb526d77`: model v9's search unit). `dut_rtl.CORE_V2_RUNS` (new: `SIX_RUNS[0]`, `[2]`, `SEVEN_RUNS[0]`);
the three side by side; record `examples/aoa_detect/dut_rtl_core_v2.json` (each run's measure and its flow's
steps). `compare` clean against the device pysim, all three.

| | pool, R = 2 | ring, R = 4, 16 credits | pool, R = 2, two search units |
|---|---|---|---|
| notifications, state messages (RTL = pysim) | 939 | 948 | 951 |
| search / check jobs and results | 474 / 465 | 480 / 468 | 479 / 472 |
| decisions (the same set) | 928 | 932 | 938 |
| counters read back (blocks, notified, dropped) | 1,000, 939, 0 | 1,000, 948, 0 | 1,000, 951, 0 |
| block error (miss + false alarm), against the golden, RTL = pysim | **1.429%** (1.429 + 0) | **1.196%** (0.106 + 1.090) | **1.111%** (1.111 + 0) |
| block delay median, RTL = pysim | 59 | 55 | 59 |
| p90, RTL / pysim | 2,694.0 / 2,708.4 | 4,209.3 / 4,205.0 | 2,452.0 / 2,449.0 |
| **p99, RTL / pysim** | **6,569.76 / 6,566.00** (+3.8) | **6,613.00 / 6,609.26** (+3.7) | **4,701.80 / 4,711.04** (-9.2) |
| the flow (csynth, system top, xsim 2025.1) | 1,432 s (162, 30, 1,230: 1,728 cycles a second) | 1,442 s (161, 30, 1,240: 1,714) | 1,839 s (162, 31, 1,636: 1,299) |
| on the HLS core (v7 at RTL, *At RTL: the paper's two designs*) | 941 / 930 / 1.481%; p99 6,487.39 | 949 / 932 / 1.249% (v8: 948 / 932 / 1.296%, the knife edge) | 951 / 938 / 1.111%; p99 4,680.12 |

- **Exact in every count, the decisions, both rates and the median, all three -- the ring too**: on the HLS core it
  parted from v8 on the knife edge at block 328 (*Model v8 at RTL*, 2); the core v2's searches, about 30 cycles
  longer in both, move the edge, and RTL and pysim fall on the same side. (pysim's ring has 4 late reads; the RTL's
  are not counted apart, its decisions are the same.)
- **The p99 within 10 cycles of pysim's** (0.2%), the p90 within 15.
- **xsim at full load is 6.3 to 6.5 times faster than on the HLS core** (1,230 s against 7,711 s for the pool; 1,636
  against 10,612 for two search units), three runs side by side here, four there.
- **Per job, as on the HLS core, not all explained** (not gated). Notifications: 713, 795, 707 exact; the rest one
  to 13, 10, 12 cycles sooner at RTL (the controller over bursts of messages; 13, 19, 29 beyond the bar's -5), one
  each a cycle later. Answers: checks alone or queued -7 to +7, searches alone +2 to +8, queued -13 to +9 (three at
  -12, -13); overlapping another reader -20 to +8 in the pool (one check +23); the ring's checks overlapping a
  search +13 to +16 (34) and +32 to +35 (33), one +54, and searches queued behind an overlap -53 to -56 (5), -35 to
  -37 (3), +48, +49, as the HLS core's ring; with two search units 15 checks overlapping at -26 to -39 and 5
  searches at -27 to -32, as v8's R = 1 run, and the cluster of searches alone at the unit's port again, 34 at -13
  to -17 (the HLS core's: 36 at -14 to -17).
- **Two search units: 10 searches on the other unit** at RTL (on the HLS core, none): four pairs notified in the
  same block whose units are swapped, and two alone -- the dispatch's first-free choice between the two units; the
  units are identical, the decisions the same.

**Gated** (`tests/examples/test_aoa_dut_core_v2.py`, `-m xsi`, 6 gates; `WANT_XSI_GATES` 628 -> 634): the counts and
the decisions exact (`_dut_bar.check_counts`), the rates and the median exact (`check_rates`), the p99 within 10
cycles of pysim's and pinned. Run on the lab's roots before they were deleted: **6 passed** (34 minutes: the
three system simulations re-run, alone, about 10, 10 and 14 minutes each); from empty roots about 1.5 hours.

### 3. The whole DUTs out of context at 4 ns (`dut_impl.py`, Vivado 2025.1, one at a time)

The three designs above, each implemented out of context on `xczu48dr-ffvg1517-2-e` at 4 ns, Vivado 2025.1, one at
a time (17:40 to 19:16), from the system tops of step 2; record `examples/aoa_detect/dut_impl.json` (the entries
replaced keep theirs under `before_core_v2`, `dut_impl.py report --keep-before`, new; and each block as Vivado
counts it, the hierarchy report's rows, under `blocks`, new); against `dse.space.resources` (block RAM in RAMB36
units, a RAMB18 a half).

| design | LUT | FF | DSP | RAMB36 + RAMB18 (RAMB36 units) | WNS / WHS | Vivado |
|---|---|---|---|---|---|---|
| **pool, catch-up, R = 2** | 49,008 (model 33,801: **x1.450**) | 117,726 (94,926: **x1.240**) | 1,191 (1,131: x1.053) | 265 + 116 = 323 (302: x1.070) | **+0.279 ns** / +0.004 ns | 1,491 s |
| on the HLS core | 108,386 (93,712: x1.157) | 155,364 (x1.167) | 1,192 | 274 + 107 = 327.5 | -0.419 / +0.021 | 2,699 s |
| **ring, catch-up, R = 4** | 50,179 (33,801: **x1.485**) | 120,008 (94,926: **x1.264**) | 1,191 (x1.053) | 393 + 117 = 451.5 (416: x1.085) | **-0.069 ns** / +0.019 ns | 1,733 s |
| **pool, catch-up, R = 2, two search units** | 78,102 (63,171: **x1.236**) | 208,821 (185,829: x1.124) | 2,256 (2,196: x1.027) | 402 + 199 = 501.5 (475.5: x1.055) | **+0.137 ns** / +0.007 ns | 2,237 s |
| on the HLS core | 196,441 (x1.073) | 283,713 (x1.082) | 2,258 | 420 + 181 = 510.5 | +0.050 / +0.010 | 4,086 s |

- **The pool closes 4 ns now** (+0.279 ns; -0.419 on the HLS core), its worst path inside the search unit's feeder
  (`systolic_engine_array_feed_task` to an `eng_b` block RAM's address); **the pool with two search units closes**
  with more slack (+0.137; +0.050). Hold met everywhere, by 4 to 19 ps.
- **The ring misses by 69 ps**: 4 failing endpoints (-0.226 ns in all), every one in the ring capture's sample task --
  `word_energy` (`src/aoa_capture_task.h`), the 16 antennas' re^2 + im^2 summed in a cycle: a DSP product into
  seven CARRY8, 12 levels, 63% route. The search unit is off the critical path in two of three; the capture's word
  energy is the worst path in the ring and in the pool with two units (13 levels). Not changed here.
- **Each search unit is the unit alone** (Vivado's hierarchy rows: 28,222 to 28,706 LUT, 90,493 to 90,997 FF, 1,065
  DSP, 357 BRAM_18K in every design; alone 28,256 / 90,286 / 1,065, step 1).
- **Vivado is now 24 to 49% above the resource model in LUT and 12 to 26% in FF** (3 to 9% in DSP and block RAM). It
  counts the search units (the measured unit, `space.SEARCH_UNIT_V4`: right), the check unit (3,300 LUT against
  2,239 to 2,405) and a crossbar share (2,262 against 1,269 to 1,597), but **not the rest of the DUT**, which in the
  three designs is nearly constant: **17,248 / 17,773 / 17,645 LUT and 22,587 / 24,117 / 23,156 FF, 64 DSP** -- the
  capture (11,814 to 12,197 LUT, 14,090 to 15,580 FF, the 64 DSPs of its word energy), the memory reader and writer
  (about 3,600 LUT, 6,900 FF) and the controller (1,343). On the HLS core the unit's 88,000 LUT hid the same
  missing term as +16%. A constant term for the rest (about 17,500 LUT and 23,000 FF a design; the capture's
  block RAM is already counted) would bring all three within 5% (LUT +2 to +5%, FF -2 to 0%): the model's re-fit is
  open (not done here).
- **The per-instance attribution (`instances`) is wrong for the search unit's two pieces**: `core_impl`'s wrapper
  puts the HLS kernel and the RTL array a level deeper than the hierarchy report (`-hierarchical_depth 2`), so
  `system_synth.attribute` prices them from the primitive census, which counts each DSP48E2's eight sub-primitives
  (9,585 "DSP" for 1,065) and LUT cells rather than LUTs (42,047 against the unit's 28,222). The totals and the
  `blocks` rows are right. To fix in the framework (not done): the report's depth from the inventory's deepest
  path, and the census's `DSP` prefix limited to `DSP48E2` / `DSP58`.

## Model v9 and the move to load 0.75 (2026-12-04, the cloud; the user's decisions)

Cache v9 re-runs everything on the systolic core v2 (main `cb526d77`; `units.ENGINE_FED_CYCLES` 1,745 / 4,000).
At full load against v8: the same 116 designs qualify at 80%, the best design at each level the same, p99 about
+50 cycles across the space (the unit's +30 a job), block error +0.09 points; at load 0.75 three pools at R = 1
(one search unit) cross the 5% bar (4.56 -> 5.10%), at load 0.5 three more. The top 10 at 10,000 blocks, the
hold depth and the thresholds move by tens of cycles and tenths of a point.

The user's decisions on the lab's `lab/c12-v2` (above), merged into the cloud branch:

1. **The replay's xsim at full load** (`replay_site.XSIM_C12_FULL`): the paper's three DUTs' `system_xsi`
   seconds less their elaboration, fitted as a base plus a share per search unit -- 1,784 cycles a second with one
   16 x 16 unit, 1,359 with two, about 920 with four (an 8 x 8 unit a quarter of a 16 x 16 one's share). Before:
   1,706 for every design, from `cal_dut` at load 0.25 on the HLS core (4,377 on the core v2), although the
   traces are full load's, where the HLS core's xsim was 6.3 to 6.5 times slower than the core v2's.
2. **The resource model's rest of a C = 12 design** (`space.REST_C12`: 17,555 LUT, 23,287 FF, 64 DSP, the means
   of the three DUTs' capture, reader, writer and controller in `dut_impl.json`): LUT within -2 to -5%, FF -1.5
   to +0.4%, DSP +0.3% of Vivado; block RAM still 5.5 to 8.5% low (not changed).
3. **The ring's capture at 4 ns**: the lab (`plans/prompts/aoa_capture_energy.txt`).

**Then the rule moved the study to load 0.75.** With (2), the 2- and 4-bank pools at R = 2 both cost 28.0%
(DSP-bound; before 27.6% and 28.0%), so full load's front has two steps. `scan.front_steps` also counted two
designs of one timing (an extra check unit) as two steps by float rounding; a step must now be faster by half a
cycle. Front steps at loads 1.0 / 0.75 / 0.5: 2 / 3 / 4, so the rule, as written, takes **load 0.75** (the
user's decision against changing the rule to keep full load). `scan.STUDY_WL` drives `top10` (ten designs
chosen at 0.75), `pool_holds`, `thresholds` (one file a workload), the replay
(`cache/replay/site_v9_siteg_load0.75`), the agents' tables and the figures. Full load's v9 records are kept.

At load 0.75 (pysim, model v9, seeds 1 to 3, 2,000 blocks): 30 / 109 / 149 qualify at 50 / 65 / 80% (92 ring,
57 pool at 80%); the paper's pool at R = 2 1.64% at p99 6,595 (28%), its ring at R = 4 1.73% at 6,671 (39%); the
ring at R = 2 9.12%. The front: the pool at 28%, then the pool with two search units **without catch-up** (4.70%,
3,489, 53%) and the ring at R = 4 without catch-up, 4 credits (4.86%, 2,846, 55%) -- both under the bar on the
mean, over it on one seed at 10,000 blocks (5.02%, 5.19%). The replay: pysim 15.1 / 16.0 / 16.4 tool-hours,
RTL on 2,000 blocks 36.9 / 51.9 / 56.5 (2.4 to 3.4 times); on 200 and 500 blocks the best design (the pool
without catch-up, 4.92% on seed 1) shows 6.4% and 7.0%, and the short-trace arms never find it at 65% and 80%.
Written up in `docs/examples/aoa_detect/site_study.md` and `docs/evaluation/agentic_dse/`.

**Open:** the paper's designs at RTL at load 0.75 and xsim's speed there (the replay charges full load's,
slightly more, which favours pysim a little); the ring's capture at 4 ns; the score's azimuth now leaves out a
reference block with no azimuth (one at load 0.75, seed 3, had made that run's median NaN).

## The capture's word energy at 4 ns (2026-12-03/04, the lab, branch `lab/capture-energy`)

The brief: take the capture's word energy off the critical path in every capture variant, bit-exact, and say what moved.
Vitis HLS / Vivado / xsim 2025.1, `xczu48dr-ffvg1517-2-e` at 4 ns, default flow, out of context; builds under `/tmp`,
deleted once recorded.

**In short:**
- The four C = 12 sample bodies sum each word's energy in a registered, balanced tree. The values are unchanged; the
  cost is one cycle at every block's end (`END_CYCLES_C12` 67/53 -> 68/54, `END_CYCLES_POOL_C12` 44 -> 45) and about
  1,300 FF.
- The word energy is now off the critical path everywhere.
  - Pool with catch-up: +0.279 -> +0.206, the search unit's feeder as before.
  - Pool with two search units: +0.137 -> +0.137, now in a search unit.
  - Ring: -0.069 -> **+0.049**. Its limit is now its own ring memory (BRAM cascades and their bus write enables), so
    the ring misses the +0.10 target. **Stopped there**: reaching it needs a synthesis setting or a framework change
    (below).
- All gates pass, re-pinned where the cycle moved: the capture's 186 + 44, and the DUTs' 6 + 8. The pool DUT's 8 had
  already failed 4 at the base commit (the core v2).

### The change: a registered, balanced tree (`word_energy_tree`)

`src/aoa_capture_task.h`: the four `C = 12` sample bodies (`samples_2x512`, `samples_4x256`, `samples_pool_2x512`,
`samples_pool_4x256`) sum each word's energy in a balanced tree with registers between its levels:
- each antenna's `re^2 + im^2` (32 bits) is registered as it leaves the DSPs, so a cycle holds one add after a DSP;
- then the 16 -> 8 -> 4 -> 2 -> 1 tree (33 to 36 bits), two levels a cycle from registers.

`l0`, `l2` and `l4` are bound to fabric adds with one cycle's latency (`BIND_OP ... impl=fabric latency=1`); `l1` and
`l3` are chained into the level after. The accumulation into `acc[j]` and the end of the block are unchanged.

The value is word_energy's: unsigned sums, exact at every level (an antenna's term is at most 2^31, a word's at most
2^35). The C = 8 bodies keep `word_energy`, and their RTL is unchanged.

The sample loop, csynth 2025.1, the same in all four bodies (64 DSP, II = 1):

| | states | the energy's cycles (HLS's estimate) | the loop |
|---|---|---|---|
| `word_energy` (before) | 5 | the squares; the DSP output into two adds (2.38 ns, 8 squares a state late in HLS's own balancing: the path that failed, a DSP into seven CARRY8); three adds (2.78); the 6:1 select and the 48-bit accumulate (2.66) | 1,539 cycles (2 x 512), 1,540 (4 x 256) |
| `word_energy_tree` (after) | **6** | the squares; one add (1.23); two levels (2.69); two levels (2.67); the accumulate (2.84) | **1,540, 1,541** |

The shapes tried on the way (csynth only, the 2 x 512 ring):
- every level registered: 8 states;
- the first level bound to the DSPs: 96 DSP, 7 states;
- the first level left unbound: HLS made a 4-cycle `mac_muladd`, 9 states;
- keeping 5 states (the first level registered, the rest chained, with the accumulators' dependence distance of 6
  declared): 6 and 7 states.

Within HLS's 2.92 ns budget the five adds after the DSPs (four tree levels and the accumulate) do not fit in two
states once the first level is registered. **So one cycle a block is the price.**

### The latency: one cycle at every C = 12 block's end; pysim's constants moved

The block's message, and so every C = 12 notification and the pool's BufAlloc, leaves one cycle later, in every
variant. `capture.py`:

| constant | before | after |
|---|---|---|
| `END_CYCLES_C12` | `{True: 67, False: 53}` | `{True: 68, False: 54}` |
| `END_CYCLES_POOL_C12` | 44 | 45 |

- The rest are relative and unchanged: `RING_CU_SCAN_C12`, `FOUR_BANK_C12_CYCLES`, `CREDIT_C12_CYCLES`,
  `POOL_CU_C12_CYCLES`.
- So `end_cycles_of` is +1 at C = 12 in every variant (ring and pool, both bank counts, catch-up on and off).
- The test: `test_aoa_capture_pool.py::test_the_end_of_block_model_is_the_pools` pins the new values (45, 46, 54, and
  60 to 63 with catch-up).
- C = 8 is untouched (`END_CYCLES`, `FOUR_BANK_CYCLES`, `CREDIT_CYCLES`).

At RTL (xsim 2025.1) the shift is exactly one cycle:
- Every C = 12 capture run's last notification is one cycle later, and the read-back is unchanged.
- `tight12` (back to back) is 8 cycles later: each of its 8 blocks waits a cycle longer for its BufAlloc (46 / 57 cycles
  after the previous block's last word, the model's 44 / 56).
- Against pysim with the new constants, each notification is exactly where it was:
  - the ring: 52 of 60 exact, 8 a cycle later at RTL;
  - the pool: 496 of 554 exact, the rest a cycle later;
  - the pool with catch-up: 58 of 82 exact, the rest within ±1.

**Model note (not changed here):** the site cache `v9` was run with the old constants, so its C = 12 block delays are
a cycle short (median and p99 +1 cycle, 4 ns, out of about 6,600 cycles). A re-run would be `v10`: the user's decision.

### The capture alone: WNS and resources before and after (`capture_impl.py`, Vivado 2025.1)

Each variant's harness out of context at 4 ns, the original body (a worktree on `a9bf6ecf`) and the tree, the same
day. Recorded in `examples/aoa_detect/capture_impl.json` under `<key>_before_energy` and `<key>_energy_tree`
(`capture_impl.py report --key-suffix`, new).

| variant | WNS before (its worst path) | WNS after (its worst path) | LUT | FF | DSP / BRAM |
|---|---|---|---|---|---|
| ring, catch-up, R = 4, 2 x 512 | +0.091 (**the word energy**, 12 levels) | +0.074 (the ring memory's 7-deep RAMB36 cascade read) | 12,595 -> 13,519 (+924) | 15,943 -> 17,345 (+1,402) | 64 / 485 |
| ring, catch-up, R = 4, 4 x 256 | +0.107 (the ring's cascade read) | +0.138 (a ring BRAM address) | 11,493 -> 11,985 (+492) | 16,395 -> 17,676 (+1,281) | 64 / 471 |
| pool, R = 2, 2 x 512 | +0.264 (the DSPs' clock enable) | +0.257 (the reader's data register) | 11,133 -> 11,619 (+486) | 13,317 -> 14,597 (+1,280) | 64 / 228 |
| pool, R = 2, 4 x 256 | +0.325 (the DSPs' clock enable) | +0.268 (the DSPs' clock enable) | 10,435 -> 10,945 (+510) | 14,346 -> 15,626 (+1,280) | 64 / 228 |
| pool, catch-up, R = 2, 2 x 512 | +0.290 (**the word energy**, 10 levels) | +0.273 (a counter's clock enable) | 12,799 -> 13,283 (+484) | 15,386 -> 16,660 (+1,274) | 64 / 228 |
| pool, catch-up, R = 2, 4 x 256 | +0.245 (a ring BRAM address) | +0.347 (a sample register's clock enable) | 12,096 -> 12,604 (+508) | 16,578 -> 17,873 (+1,295) | 64 / 228 |

- After the change, no energy add is among any variant's ten worst paths.
- The tree costs 1,274 to 1,402 FF (its pipeline registers, two words a beat) and 484 to 924 LUT.
- The worst paths left are the ring memory's cascade reads and clock-enable fanouts: routing, 3 to 8 levels.

### The paper's three DUTs out of context at 4 ns (`dut_impl.py`, Vivado 2025.1, one at a time)

From the system tops of the gates below (the core v2), one at a time, 22:35 to 00:37. Recorded in
`examples/aoa_detect/dut_impl.json`: the entries replaced keep theirs under `before_energy_tree`
(`report --keep-before`). The machine was busy with the gates, so Vivado's seconds are not comparable (2,017 /
2,117 / 2,826 s against 1,491 / 1,733 / 2,237).

| design | WNS before (worst path) | WNS after (worst path) | LUT | FF | the capture's block (`u_cap_sub`): LUT / FF |
|---|---|---|---|---|---|
| **pool, catch-up, R = 2** | +0.279 (the search unit's feeder into an `eng_b` BRAM address) | **+0.206** (the same path, 0 levels, 98% route) | 49,008 -> 49,560 | 117,726 -> 119,014 | 11,870 -> 12,036 / 14,090 -> 15,369 |
| **ring, catch-up, R = 4** | -0.069 (**the word energy**: a DSP into seven CARRY8, 12 levels; 4 failing endpoints) | **+0.049** (the memory writer's write strobe into a ring BRAM's write enable, 6 levels, 84% route) | 50,179 -> 51,151 | 120,008 -> 121,430 | 12,197 -> 13,232 / 15,580 -> 16,992 |
| **pool, catch-up, R = 2, two search units** | +0.137 (**the word energy**, 13 levels) | **+0.137** (the second search unit's store task, a compare into a select, 1 level, 95% route) | 78,102 -> 78,617 | 208,821 -> 210,118 | 11,814 -> 12,026 / 14,092 -> 15,370 |

DSP (1,191 / 1,191 / 2,256) and block RAM are unchanged everywhere. Hold is met (+4 to +7 ps).

- **The word energy is off the critical path in all three.**
  - In the two pools, the worst paths are the search units' (WNS +0.206 and +0.137, both above +0.10). The capture's
    worst is its buffer memory's read (+0.259) or its DSPs' clock-enable fanout (+0.309): pool with catch-up, ten
    worst.
  - In the ring, the ten worst all end in the capture device's ring memory, not the kernel: the bus-side write enables
    from the memory writer (+0.049 to +0.092) and the 7-deep RAMB36 cascade reads into the window's `dat_q` (+0.064 to
    +0.090).
- **The ring misses the target (+0.10) by 51 ps: STOP, reported.**
  - Its limit now is the ring memory. A bank of 8,192 x 512 bits is built of RAMB36 cascades 7 deep; Waveflow
    generates the memory and its bus window, not this kernel.
  - The capture alone shows the same cascade read at +0.074 (above).
  - What would reach it, none of it the word energy and none tried here:
    - the cascade cap that closed the R = 8 ring (`synth_design -max_bram_cascade_height 4`: +0.023 / +0.083,
      `plans/aoa_site_c12_rtl.md`), a synthesis setting, not the default flow;
    - or, in the framework, a register on the window's cascade read and on the bus port's write enables.
  - Achievable on the default flow with this change: **+0.049 ns** on the ring, **+0.206** and **+0.137** on the
    pools.

### At RTL against pysim (xsim 2025.1)

Before, the base commit `a9bf6ecf` (worktree); after, this branch. Same tools, same day.
- **The capture's gates** (`test_aoa_capture_c12.py`, `test_aoa_capture_pool.py`, `-m "xsi or vitis"`: 186): 156 passed
  at once. The 30 failures were all `test_the_last_cycles_are_exact`, each notification a cycle later (`tight12` 8),
  the read-back unchanged.
  - Re-pinned (`WANT_LAST`, both files), all 186 pass.
  - Every other gate passed with the new constants unchanged: the energies and notifications word for word, the ring
    and buffers read back, the counters, csim and csynth (the sample loop at II = 1), the end of block within a cycle
    of the model, the back-to-back BufAlloc wait (`tight12`: 46 / 57 cycles, the model's 44 / 56; the docstring
    updated).
- **C = 8's** (`test_aoa_capture_xsi.py`, `test_aoa_capture_hls.py`: 44) pass; their RTL is unchanged.
- **The paper's three DUTs** (`test_aoa_dut_core_v2.py`, 6 gates):
  - Counts and decisions are pysim's exactly. The rates, the medians (+1 cycle in both) and the p99s are within 10 of
    pysim's.
  - The RTL's p99 moved: pool with catch-up 6,569.76 -> **6,573.0**, ring 6,613.0 (as was), two search units 4,701.8
    -> **4,706.2**. pysim's: 6,566.00 -> 6,567.00, 6,609.26 -> 6,610.26, 4,711.04 -> 4,712.04 (each +1.00).
  - Re-pinned (`WANT_P99`). Record `examples/aoa_detect/dut_rtl_core_v2.json` (the replaced values under
    `before_energy_tree`).
- **The pool's 200-block DUT gates** (`test_aoa_dut_pool.py`, 8) **already failed 4 at the base commit**: the p99s
  (4,246.49 / 4,262.49 against the pinned 4,186.69 / 4,202.69) and the residual histograms. They were pinned
  2026-12-01 on the HLS core and not re-pinned at the core v2's merge.
  - Against that baseline, the energy tree moved every job's notification residual by 0 (77 of 77) and each answer's
    by -1 or +3. The last notification is +1, the RTL p99 4,249.73 / 4,262.49 (pysim's +1.00).
  - Re-pinned (`WANT_P99`, `WANT_RESIDUALS`, `WANT_LAST`; the docstrings say which change moved what), all 8 pass.
  - Record `examples/aoa_detect/dut_rtl_pool.json` (the v7 values under `before_core_v2`, the base commit's under
    `core_v2_before_energy_tree`).
- **Why the answers move 0 or 4.** At RTL a unit's answer moves 0 or 4 cycles when its notification moves one (in the
  paper's DUTs: -1 in 714 jobs and +3 in 216, pool with catch-up; 704 / 232, ring); pysim's moves 1. The units read
  in a 4-cycle rhythm the samples' arrival sets, not traced further.
  - Once in the 1,000-block pool with catch-up, this crosses a block's end. Stream 0's queued check (block 567, behind
    three others) answers 7 cycles before block 571's last word in pysim, and at RTL 1 cycle after it (+8 against
    pysim, +5 before).
  - So at RTL stream 0 is still pending at block 571's end, and its search notification for block 569 (a catch-up)
    leaves at block 572's end, a block later than pysim's.
  - The notifications are the same, in the same order, with the same decisions and rates. In the record this job
    reads +2,081 (notification) and +1,854 (answer), the job before it -200.
  - The core v2 file does not gate per-job cycles, for this reason. It is a knife edge of the units' answer times,
    not of the capture.

### Elsewhere

- **The replay's capture costs** (`dse/replay_site.py`, `_capture_impl`) take every `c12_*` record of
  `capture_impl.json`, and charge a variant that was never implemented its store's mean. The 12 records above would
  have entered that mean, and `test_aoa_agent.py::test_the_service_charges_what_the_replay_charges` failed: the
  service's 70,731 s against the replay's committed 70,827.
  - They are now left out by their suffixes, as the `_ppo` runs are. The replay's costs are as they were, and
    `test_aoa_agent.py` and `test_aoa_replay.py` pass (12).
- **The resource model is not changed.** `space.REST_C12`, the rest of a C = 12 design fitted on the three DUTs, was
  fitted before the tree. Against the new implementations it is LUT 0.4 to 3.5% high and FF 0.5 to 2.7% low,
  within 5% as before (`dut_impl.json`'s `against_model`). The capture's ~1,300 FF more are inside that.
- **The fast suite** (`-m "not vitis and not xsi and not gem5 and not sionna"`) has only this machine's known
  failures (`test_init_project` 4, `test_dse_cg_run_agent` 3, `test_markov_figures` 2, `test_retrieval_eval`,
  `test_usage_index`, `test_xsi_workspace_copies`).

## Model v10: the capture's +1 cycle (2026-12-04, the cloud; the user's go)

The capture's registered energy tree (above) adds one cycle at every C = 12 end of block (`END_CYCLES_C12`
68 / 54, `END_CYCLES_POOL_C12` 45). The whole cache was re-run as **v10** (`oracle.SITE_VERSION`; the site
version is now compared as a number, `"v10" < "v5"` as text would have dropped the per-block metric):
loads 1.0, 0.75 and 0.5, seeds 1 to 3, 2,000 blocks; the 500- and 200-block traces, the top 10 at 10,000
blocks, the pool's holds and the thresholds at 0.75. pysim; the cycle models from Vitis HLS / Vivado / xsim
2025.1.

- **The rule** (`scan.summarize_v5`, `RULE_V5` now on v10): **still load 0.75**. At 0.75: qualifying 30 / 109
  / 149, front 3 steps, best p99 6,596 / 2,847 / 2,847 (v9 6,595 / 2,846 / 2,846). Full load: 30 / 87 / 117
  (v9 86 / 116: one ring design's mean error falls under 5%), front 2, fails as before. Load 0.5: as v9, the
  p99s +1.
- **Per record** (1,944 at each load): the median p99 moves +1.0 cycle; every error the same within 0.3 points
  at 0.75 (1.2 at full load), no record's qualification flips. Single records at saturated designs move up to
  ±350 cycles in p99 (a queue's tail shifts a cycle and reorders); the means over seeds of the paper's
  designs, the front, the top 10 and the holds all move by exactly +1 cycle, errors identical to the
  hundredth.
- **The azimuth** now includes seed 3 (`score.py` drops the one block whose reference has no azimuth): median
  0.96° against 1.00° over seeds 1 and 2.
- **The replay** (`replay_site --seeds 30 --trials 150`): the same picks and shares as v9. pysim 15.1 / 16.2 /
  16.5 h, RTL-2000 36.9 / 51.9 / 56.5 h (2.4 to 3.4×); the 200- and 500-block arms still never find the best
  at 65% and 80%. The pysim arm's simulation is 0.2 to 0.3 h: its recorded run times are longer in v10 (median
  15.7 s against 10.0 s at 0.75) because the cloud machine is slower this session and ran four at once on four
  cores (alone, 13 to 15 s today against 10 to 11 s in v9's records); the replay charges each record's own.
- **The agents' tables** rebuilt on v10 (`agent/table.py`); the aoa tests pass (206, no vendor tools).
- **Not yet at load 0.75**: the RTL runs and xsim's speed (`plans/prompts/aoa_lab_rtl_l075.txt`); the replay
  still charges full load's xsim speed.

**Deferred (the user's decision, 2026-12-04).** The RTL runs at load 0.75, xsim's speed there, the ring's
cascade-height trial and the 2,081-cycle notification of the pool's full-load record wait until the study is
published, to be run once on the Waveflow of that day (`plans/prompts/aoa_lab_rtl_l075.txt`); whatever the lab
finished before stopping is on `lab/rtl-l075`.
