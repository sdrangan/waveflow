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
