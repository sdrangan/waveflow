---
title: The filter bank's workload
parent: One FFT shared by every channel
nav_order: 2
---

# Workload

## Scenarios

`jobs(kind)` in `examples/os_filterbank/os_filterbank.py` gives, per channel, its jobs as
`(tx_id, samples)`; the blocks a job has are listed in `JOBS`:

| scenario | channel 0 | channel 1 | channel 2 | blocks | what it tests |
|---|---|---|---|---|---|
| `test` | jobs of 3 and 1 blocks | one of 5 | 1, 1 and 2 | 13 | the channels finishing out of order; every front waiting on credit |
| `long` | 6, 4 and 2 | one of 12 | 3, 3, 3 and 3 | 36 | the loop at its steady state |
| `calib` | 2, 1, 4, 1 and 3 | 3 and 2 | 1, 2 and 1 | 20 | each stage's timed phases, fitted alone ([Calibration](calibration.md)) |

Every channel puts in more blocks than its credit admits, so every front waits on credit
(`test_more_blocks_than_credits`). A job's `tx_id` is `10 * ch + j`.

## Where the data comes from

Generated, not recorded, so nothing is committed:

- **The signals**: `signal(ch, j, nblk, kind)` draws `nblk * B` complex samples, each component uniform
  under `0.25 / sqrt(2)`, from a seed of the scenario, the channel and the job.
- **The filters**: `taps(ch)` is a windowed sinc, a different band a channel, with a little noise, scaled
  to `sum |h| = 0.9` so `|H_c| < 1`. `coef_bins(ch)` is `FFT(h_c) / 16` quantized to the FFT's input
  format; `coef_stimulus()` loads it once a channel on `s_coef`.

## What a scenario exercises

- **The filter.** Every block against the bit-exact golden, and every job against `np.convolve`
  ([Golden](golden.md)).
- **Order.** Channels of different lengths, so a channel with short jobs is answered before one with a
  long job that started first.
- **The loop.** More blocks than credits on every channel, so the credits, not the drivers, set what is in
  the loop.
