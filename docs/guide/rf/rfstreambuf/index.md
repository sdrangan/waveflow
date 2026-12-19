---
title: RfStreamBuf
parent: RF converters
nav_order: 3
audience: python
summary: "The continuous sample buffer: for a transmitter that loads the next waveform while the current one plays. A family name for RfTxStream, finished and RTL-gated. There is no streaming receiver to choose: RfShotRx already captures continuously. RfSampBufRx / RfSampBufTx are the older pair rf_blk_delay still uses. Not yet written in full."
---

# RfStreamBuf

**Under construction.**

`RfStreamBuf` is the **continuous** sample buffer — load the next waveform while the current one
plays. (Draining a capture while still capturing is [`RfShotRx`](../rfshotbuf/rx.md): it captures into
two regions without stopping and reports every loss.) It buys unbounded duration and data you can change
mid-flight, and pays for them with headroom, a reverse channel, and a strictly larger failure
surface.

> **`RfStreamBuf` is a family name, not a class.** There is no `RfStreamBuf` to import, and there
> never has been.
>
> | | class | module | status |
> |---|---|---|---|
> | **transmit** | `RfTxStream` | `waveflow/hw/rf_tx_stream.py` | built, RTL-gated by `tests/examples/test_rf_circ_play_xsi.py` |
> | **the older pair** | `RfSampBufRx`, `RfSampBufTx` | `waveflow/hw/rf_samp_buf.py`, `rf_samp_buf_tx.py` | built and RTL-gated; the BRAM-and-progress-channel design `rf_blk_delay` uses. Not for new designs |
>
> `RfTxStream` is the finished, stream-based transmitter (`plans/rf_samp_new.md` Stage 1). The
> stream-based receiver that plan's Stage 2 would have built is not needed: `RfShotRx` captures
> continuously.

Until this section exists, the material that covers it is:

- [Choosing a sample buffer](../choosing.md) — what this family costs that the shot family does not.
- [Rfdc](../rfdc/) — the converter underneath, and the raw AXI-Stream interface this family sits on.
