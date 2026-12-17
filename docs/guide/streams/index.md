---
title: Stream Blocks
parent: Reference
nav_order: 10.6
has_children: true
audience: python
summary: "Waveflow's own stream blocks: small, general free-running modules that move framed streams between a design's kernels, so a stream-only design does not rewrite them. Each is framework code -- a Python model, an HLS body templated on its ports' word types (so one body serves the block at a top, at a composite's boundary and inside one), a build step that copies the body, and an RTL gate in its own harness. Today: StreamBroadcast (one stream in, n copies out), StreamArbiter (n streams into one, a frame at a time, its winner on a side stream), StreamDemux (one stream out to n, by a side stream or a header field), StreamFramer (TLAST put back on a stream framed by count), StreamDispatch (one job stream out to a pool of n workers, each job to a worker holding a credit) and StreamPass (the same stream out, for the FIFO it adds: a calibration shell's ports)."
---

# Stream Blocks

A stream-only design -- kernels that read and write only streams, joined by streams
([Stream-only modules and adaptors](../systems/streams.md)) -- keeps needing the same few pieces
between its kernels: one stream to several stages, several streams into one. These are those pieces,
written once, verified once, in `waveflow.streams`.

Every block here follows the same shape:

- **a Python model** -- a `FreeRunMod` whose `run_iter` moves whole bursts, so its framing in pysim is the
  RTL's;
- **an HLS body** in `waveflow/streams/src/`, templated on the data width and on each port's **word type**.
  The generator supplies the type where the block sits (`KernelTask.framed`): `axi4s_word<W>` on a top's
  port, `framed_word<W>` on an internal FIFO. So one body serves the block as the top of its own harness,
  at a composite's boundary, and deep inside one;
- **a build step** that copies the body into a design's `include/` -- a `StreamBodyStep` subclass naming its
  body in `KEY`;
- **an RTL gate in its own harness** (`waveflow.streams.rtl`): every output recorded at RTL equal to
  pysim's.

| block | what it does |
|---|---|
| [`StreamBroadcast`](broadcast.md) | one framed stream in, `n_out` copies out: every word to every output, TLAST included |
| [`StreamArbiter`](arbiter.md) | `n_in` framed streams into one, a whole frame at a time, strict priority or round-robin; the winner's index on `m_sel` |
| [`StreamDemux`](demux.md) | one framed stream out to `n_out`, a whole frame at a time, to the output `s_sel` or a header field names |
| [`StreamFramer`](framer.md) | a stream framed by count alone into a framed one, TLAST every `frame_words` words: so a demux can sit after `SsrFft` |
| [`StreamDispatch`](dispatch.md) | one framed job stream out to a pool of `n_out` identical workers, each job whole to a worker holding a credit, first-free or round-robin; credits back as a worker's index on `s_free` (an arbiter's `m_sel`) |
| [`StreamPass`](pass.md) | one stream in, the same out, a word a cycle: the FIFO a calibration shell puts on each port of the stage it calibrates |
