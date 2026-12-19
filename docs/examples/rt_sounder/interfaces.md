---
title: The sounder's interfaces
parent: A channel sounder in a ray-traced street
nav_order: 5
---

# Interfaces

The host talks to the two buffers over three streams; the buffers talk to the converter over two. The
messages are the buffers' own ([shot buffers](../../guide/rf/rfshotbuf/index.md)): the example defines
none.

## Messages

| stream | message | fields that matter here |
|---|---|---|
| `cmd`, host to `RfShotTx` | `ShotTxHdr`, then the waveform's words | `opcode` `SHOT_LOOP`, `tid`, `nrepeat` |
| `resp`, `RfShotTx` to host | `ShotTxResp`, one per header | `tid`, `status` (`SHOT_LOADED`), `nsamp_loaded` |
| `win`, `RfShotRx` to host | `CaptureWindowHdr`, then one region's words | `status`, `base_addr`, `n_dropped` |
| `dac`, `adc` | the converter's sample words | two complex samples a word |

`HDR, RESP = shot_tx_schemas(DEPTH, slots_per_word(WORD))` specializes the transmitter's two messages
to this geometry. The header carries no length: the shot is the buffer, 512 words of memory at each end,
1024 complex samples.

## The protocol

Command-response on the transmitter: the host sends one load (`load_frame`), the header and then the
sequence, and the transmitter answers it once with its `tid` and `SHOT_LOADED`
(`test_the_load_is_answered_and_played`). `SHOT_LOOP` plays the buffer round and round until another
command; with absolute indexing a playout starts at the next buffer boundary, so the sequence's first
sample always leaves at a DAC sample that is a multiple of the buffer.

The receiver needs no command: it captures continuously into two regions of the buffer, and each time
a region completes it announces it, so the host receives two whole windows of 256 words per buffer.

## From a window to sample indices

Each window's header alone says where its samples sit in time: `window_abs_index(w, n_dropped,
region_words)` turns the window's ordinal and the cumulative drop count into the absolute word index
of its first word, and `captured` turns that into a map from ADC sample index to sample. The host never
counts words to know where it is, so a dropped window cannot shift the ones after it.

## Errors

A short load, a bad opcode or a load while busy is answered with its own status, not `SHOT_LOADED`; a
receiver that could not place a word counts it in `n_dropped`, and under absolute indexing a drop costs
a whole window. The sounder asserts the clean case: one answer, `SHOT_LOADED`, and nothing dropped
(`test_the_loop_ran_clean`).
