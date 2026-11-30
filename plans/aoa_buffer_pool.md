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
- **Not yet measured**: the pool's end of block is the ring's measured model (no catch-up), an estimate
  until its HLS body; the allocation's few cycles are not in it.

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
  not held. Its end of block is the ring's no-catch-up model, an estimate. At load 0.25 (step 1's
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
