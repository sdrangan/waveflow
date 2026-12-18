---
title: The filter bank's interfaces
parent: One FFT shared by every channel
nav_order: 5
---

# Interfaces

## Messages

Each is a `DataList` in `examples/os_filterbank/os_filterbank.py`, serialized through its schema:

| schema | on | width (bits) | fields |
|---|---|---|---|
| `Job` | `s_in_c` | 128 | `tx_id`; `nblk`, blocks in the job, 1 to 255. `nblk` bursts of 12 sample words follow, one a block |
| `Coef` | `s_coef` | 128 | `ch`, the slot it fills; 16 words of `H_c / 16` follow, bins in natural order |
| `Tag` | the arbiter's frames, and `pre` -> `post` | 128 | `tx_id`, `ch`, `blk`, `nblk`, `npass` (0: forward, a new block; 1: inverse, its product) |
| `Resp` | `m_out_c` | 184 | `ch`, `tx_id`, `blk`; 12 words of output samples follow |
| `Status` | `m_status_c` | 32 | `ch`, `tx_id`, `status` (`OK`) |
| `Crd` | `post` -> `front_c`, through `dmx_crd` | 32 | `ch` |

`Resp`, `Status` and `Crd` carry `ch` first: the demuxes route on bits 0-7.

## The protocol

Command-response, a channel a port set:

- **in**, on `s_in_c`: a `Job`, then `nblk` bursts of 12 words;
- **out**, on `m_out_c`: per block, a `Resp` then 12 words of output;
- **status**, on `m_status_c`: one `Status` a job, after its last block's answer.

The filters come once, on `s_coef`, before any job. Every status is `OK`: the example has no error
cases.

## The tag beside the FFT

The FFT frames by count and carries nothing through it, so the frame's owner cannot travel in-band. `pre`
writes one `Tag` a frame to `post`, in the order frames enter the FFT; the FFT keeps that order, so `post`
reads the tag of each frame as it comes out. The tag says whose block it is (`ch`, `tx_id`, `blk`, `nblk`)
and which pass (`npass`): pass 0 is multiplied and fed back, pass 1 is answered.

The direction travels beside the frame too: `pre` reads the arbiter's index (`m_sel`) and writes
inverse on the FFT's `s_dir` for input 0, the feedback, and forward for a channel.

## Why each channel has its own ports

The channels finish in an order that depends on timing: the arbiter interleaves them as their blocks
arrive. Each channel's own outputs do not: its blocks enter the FFT in order, and their feedback frames
come back in the same order. So each channel gets its own output and status port through the demuxes, and
every port's recording is the same in pysim and at RTL.
