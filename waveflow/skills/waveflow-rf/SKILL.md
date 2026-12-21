---
name: waveflow-rf
description: Put a Waveflow design beside the RF data converters -- the converter model (Rfdc) with its two sides, the RF side's RFSampIF block edges and the AXI-Stream side's packed words; the sample word (RfdcSampWord, Rfsoc4x2SampWord, samp_per_word, effective and container bits, justify), real or I/Q (iq_mode and complex_samp), channels (n_rx, n_tx, one AXIS port each), the sample rate on the edge's clock, the epochs t0_rx / t0_tx and a loop's declared block latency; how the logic reaches a converter (a sample buffer, RfShotTx for load-then-play, RfShotRx for capture (continuous, two regions) with absolute indexing, RfTxStream to load the next waveform while one plays, or the stream itself through a never-stall ingress) and the dropped words that go wrong otherwise; the RF environment (RfDataSource / RfDataSink, RfSampDelay, RtChannel and RtSignalSource on a ray-traced PathSet, load_or_trace and a committed channel file, the sionna marker); and the tests that count losses, in pysim and at RTL (XSI, Vitis / Vivado 2025.1). Use whenever a Waveflow design touches an ADC or a DAC, an RFSoC, an Rfdc, RFSampIF, a sample buffer, a channel sounder, a waveform to play or a capture to take, or a ray-traced channel.
---

# Waveflow beside the RF converters

An **`Rfdc`** is Waveflow's emulation of AMD's RF Data Converter: one module carrying both
directions, an **RF side** of sample blocks on `RFSampIF` edges (simulation only, no RTL) and a
**fabric side** of ordinary AXI-Stream ports, one per channel (`rf/index.md`, `rfdc/index.md`). In the
architecture it is an adaptor (`systems/devices.md`). Your logic never meets the RF side; it meets
the AXI-Stream, and almost always through a **sample buffer** between it and the converter. This
skill is which buffer, how to wire the converter, the environment on the far side, and the tests that
prove nothing was lost. The kernel behind the buffer is `waveflow-kernel` (its HLS body
`waveflow-kernel-hls`); the system and its build DAG are `waveflow-system`.

## The pieces

| piece | what it is | import |
|---|---|---|
| `Rfdc` | the converter: `n_rx` ADC + `n_tx` DAC datapaths, `word`, `full_scale`, `t0_rx`, `t0_tx` | `waveflow.hw.rfdc` |
| `RfdcSampWord`, `Rfsoc4x2SampWord`, `pack`, `unpack` | the sample geometry as a type; samples to words and back | `waveflow.hw.rfdc_samp_word` |
| `RFSampIF` | the RF edge: `samp_clk`, `n_ch`, `blksize`, `n_blk`, `depth`, `complex_samp`; its counters | `waveflow.hw.rf_sample_if` |
| `RfShotTx` / `RfShotRx` | the **shot** buffers: play a stored waveform / capture into two regions | `waveflow.hw.rf_shot_tx`, `waveflow.hw.rf_shot_rx` |
| `RfTxStream` | the **streaming** transmitter: load the next waveform while one plays | `waveflow.hw.rf_tx_stream` |
| `RfSampBufRx`; `RfSampBufTx` | the older BRAM pair `rf_blk_delay` uses; not for new designs | `waveflow.hw.rf_samp_buf`, `waveflow.hw.rf_samp_buf_tx` |
| `RfDataSource`, `RfDataSink`, `RfSampDelay` | file-backed RF source and sink; a bulk delay node in whole samples | `waveflow.simulation.rf_tb` |
| `RtChannel`, `RtSignalSource` | ray-traced multipath between a DAC edge and an ADC edge; what a receiver hears | `waveflow.rfenv.nodes` |
| `PathSet`, `taps`; `load_or_trace`, `TraceChannelStep`; `SceneSpec` | the channel file; its cache; the scene | `waveflow.rfenv`, `waveflow.rfenv.cache`, `waveflow.rfenv.sionna_backend` |

`RfShotBuf` and `RfStreamBuf` are **family names, not classes**: never import them.

## The rules

1. **A converter cannot be back-pressured.** Whatever the fabric does not take when it is presented
   is gone, with no protocol signal (`rfdc/rules.md` rule 1). So the stage holding a converter's
   port fires **one word in, one word out**, `TREADY` low for at most a cycle. A stage that reads a
   whole block before writing it drops words however deep its FIFO: the loopback lost 72 of 512 at
   RTL, and still 62 when split into two tasks. "Two tasks" is not the claim; "the task on the port
   fires in one word" is (rule 2).
2. **So the default is a sample buffer at each converter** (`rf_blk_delay`, pattern B): the buffer
   owns never-stall, its ingress writes a BRAM that cannot refuse, and your logic behind it may block
   as long as it likes. Consume the stream directly only for logic that processes samples as they
   arrive (a filter, a detector, a decimator) and whose port task is the one-word firing above.
3. **Pick the buffer by one question: does anything read it while something else writes it?**
   (`rf/choosing.md`.) **No** -- load then play, capture then read -- the **shot** family: the whole
   memory is payload, nothing to size, a command in and a verdict out. **Yes** -- unbounded duration,
   a waveform changed mid-flight without a gap, a live block delay -- the **streaming** family, at the
   cost of headroom, a reverse channel and a rate contract. Do not take the streaming one because
   "continuous" sounds more capable.
4. **Port capacity is not design capacity.** `Rfdc` refuses `samp_rate > samp_per_word * f_axis` at
   `pre_sim`; that is the port. Check the design yourself: `samp_per_word * f_axis /
   cycles_per_word` of the **slowest** stage (rule 4; skipping it lost 1695 of 4096 samples).
5. **The counters are the contract.** A run that lost a quarter of its samples still finishes with
   well-formed data (a starved DAC emits zeros). Assert on every converter-connected run:
   `adc_if.assert_clean()`, `dac_if.assert_clean(startup_blocks=...)` with the declared latency,
   `StreamIF.dropped == 0`, and the buffer's own loss check. Drive each counter off zero at least once
   (`source.start_delay`, `sink.stall_after`) and assert the **predicted** count (rule 5).
6. **Timestamp from the sample index, never from arrival.** Sample *n* is at `t0 + n / samp_rate` in
   both backends; arrival times differ between pysim and RTL and move when unrelated things change
   (rule 6). Address windows by sample index (`RxCmd`, absolute indexing), compare by index.
7. **No depth on a boundary port.** `#pragma HLS STREAM depth=` on a top-level argument is ignored
   (`HLS 214-387`); `composite_top_spec` refuses it. Elastic buffering is a task plus an **internal**
   channel (rules 3 and 7).
8. **Never pack a sample word by hand.** `pack(Word, stored)` / `unpack(Word, words)` in Python, after
   `from_real(x, Word.samp_type())` (`waveflow.hw.fixpoint`) quantizes at `bits_per_samp`; the
   generated array utils in HLS. Slot order and `iq_order` are invisible at one sample a word: a
   hand-packing bug passes every test at `samp_per_word == 1` and fails at four.

## The converter

Read `rfdc/quickstart.md` first: the whole receive path is one `Rfdc`, one `RFSampIF` on the RF side
and one `StreamIF` per channel on the fabric side.

- **Two sides.** RF: `rfdc.rx_rf` / `rfdc.tx_rf`, one `RFSampIF` per direction carrying every
  channel as one `(n_ch, blksize)` block per event. Fabric: `rfdc.rx_streams[i]` (masters) /
  `rfdc.tx_streams[i]` (slaves), one AXI-Stream per channel, **indexed even at one channel**
  (`rfdc/channels.md`, `rfdc/converter.md`). Only the stream endpoints cross the cut; at RTL the
  converter is a C++ model in the testbench, and the DUT is your logic and its buffers.
- **The word is a type** (`rfdc/word.md`). `Rfsoc4x2SampWord.specialize(samp_per_word=4)` is the
  RFSoC 4x2 preset: 14 effective bits (`bits_per_samp`, the quantizer) in a 16-bit slot
  (`bits_per_samp_pack`), oldest sample in the lowest slot. `samp_per_word = samp_rate / f_axis`, a
  whole number (1 GSa/s into 250 MHz is 4). Read the width as `rfdc.axis_bitwidth`, never restate
  it. `justify` (`"left"`) and `iq_order` (`"i_low"`) are **unconfirmed** defaults awaiting the lab.
- **Real or I/Q** (`rfdc/iqmode.md`). `iq_mode` on the word (bus packing; halve `samp_per_word` to
  keep 64 bits) and `complex_samp` on the edge (signal representation). The rule is
  `iq_mode => complex_samp`; `(iq_mode=1, complex_samp=0)` is refused. The RF environment is complex
  baseband, so `RtChannel` and `RtSignalSource` need an I/Q word.
- **Channels.** `n_rx`, `n_tx` (`n_rx=0` or `n_tx=0` is a receive- or transmit-only converter, not an
  error); the edge's `n_ch` must equal it.
- **Rate and clocks** (`rfdc/axis_side.md`, `rfdc/sampling.md`). The sample rate is declared once, on
  the `RFSampIF`'s `samp_clk`; the converter reads it at bind. `f_axis` is the fabric `StreamIF`'s
  clock (the RF examples use 250 MHz on the xczu48dr). `blksize` trades speed for time resolution.
- **Epochs.** `t0_rx` and `t0_tx` are owned by the converter and pushed onto its edges at bind
  (`rfdc/rf_side.md`); a second owner raises. They are tile epochs (what MTS fixes), equal unless a
  tile deliberately starts late. **Never buy a pipeline's latency by staggering `t0_tx`.**
- **Loop latency is declared.** A loop ADC -> fabric -> DAC costs at least one block index; the
  pipeline declares it (`blk_latency`, at least 1 for a block-processing module) and the DAC edge's
  startup underruns are checked against it with `assert_clean(startup_blocks=...)`. A loop declaring
  zero is refused.
- **Mixing in the fabric.** The converter's own NCO / mixer is not modelled (below). To translate a
  channel's frequency in the fabric -- an offset set per command, phase carried across bursts, a tone
  for a DAC -- use the library's `Nco` (`dsp/nco.md`, the `waveflow-blocks` skill) on the I/Q samples
  after the converter; with `samp_per_word` lanes a word, build it with `s` equal to that.
- **What the model cannot see** (`rfdc/fidelity.md`): pysim's `dropped == 0` means the consumer keeps
  up block for block, not within a block. A stall inside a block period is visible only at RTL.

## The shot buffers

`rfshotbuf/index.md`, then `rfshotbuf/tx.md` and `rfshotbuf/rx.md`; options in
`rfshotbuf/tx_options.md`. Build each with `for_word(word, depth=..., blk_words=..., absolute_index=...)`,
**never the constructor** (a type cannot be an `HwParam`).

- **`RfShotTx`**: ports `s_in` (a `ShotTxHdr`, then the payload on the same stream, `TLAST` on the
  last word), `resp_out` (one `ShotTxResp` per header), `samp_out` (to `rfdc.tx_streams[0]`). The
  shot **is** the buffer: `depth` words, no length field. `SHOT_LOAD` plays `nrepeat` passes and goes
  quiet; `SHOT_LOOP` plays forever and a new load preempts it (with a gap of filler); `SHOT_END` is a
  fence. Verdicts `SHOT_LOADED`, `SHOT_SHORT`, `SHOT_BAD_OPCODE`, `SHOT_BUSY` (the only one a retry
  repairs). The verdict answers the **load**, not the playout. Read `nsamp_loaded` on every response.
- **`RfShotRx`**: ports `samp_in` (from `rfdc.rx_streams[0]`) and `w_out` (one frame per window: a
  `CaptureWindowHdr` with `status`, `base_addr`, cumulative `n_dropped`, then the samples). `depth` a
  power of two, split into `N_REGION = 2`; it never stalls the ADC and never overwrites an unread
  region, so a reader that falls behind costs counted drops. It is **not** pre-trigger capture (not
  built).
- **Absolute indexing** (`absolute_index=1`, build-time, on both halves): an address becomes a
  timestamp modulo `depth`, so with one converter's epochs a channel delay is a **difference of
  addresses** (`rf_shot_loopback`; `window_abs_index()` turns a header into a position). TX defers a
  playout to the next buffer boundary (up to one pass of latency); RX turns a drop into a hole and
  skips a busy region whole. Default `0`.

## The streaming buffers

**Continuous capture is `RfShotRx`**: it fills one region while the reader drains the other, without
stopping, and reports every loss. There is no streaming receiver to choose and none is planned.
`RfTxStream` (`waveflow/hw/rf_tx_stream.py`) is the finished stream-based transmitter, for loading the
next waveform while one plays. `RfSampBufRx` / `RfSampBufTx` are the older BRAM-and-progress-channel
pair, built and gated. `rf_blk_delay` uses `RfSampBufRx` and `RfSampBufTx`:
its kernel reads block *k* by sample index (`RxCmd`) and writes it at `(k + delay) * 256` (`TxCmd`).
`rfstreambuf/index.md` is a short page: read `rf/choosing.md`, the classes' docstrings and
`rf_blk_delay` before using them, and say so when a design depends on their internals.

## The RF environment

`rfenv/index.md`, whole, before wiring one.

- **Bench stand-ins**: `RfDataSource(in_bundle=...)` and `RfDataSink(out_bundle=...)` are
  file-backed, so the pysim and RTL runs start from the same bytes; `RfSampDelay(delay_samp=...)` is a
  bulk delay on a **node**, never on an edge (an edge only records; a path delay must stay distinct
  from an epoch offset).
- **`RtChannel`** sits between a DAC edge and an ADC edge of **one** `Rfdc` (`dac_if.bind("tx",
  rfdc.tx_rf)`, `dac_if.bind("rx", chan.rf_in)`, `adc_if.bind("tx", chan.rf_out)`, `adc_if.bind("rx",
  rfdc.rx_rf)`): every path's amplitude, sub-sample delay and Doppler per antenna pair, plus thermal
  noise (`noise_figure_db`). It is **pysim-only**. Its interpolator adds `filt_len / 2` samples,
  declared as `latency_samp`; a loop subtracts the converter hop plus that, once.
- **`RtSignalSource`** puts what a receiver hears on an ADC edge (`waveform=` `ZadoffChu`, `Pn`,
  `Tone` or `ArrayWaveform`; `tx_power_dbm`; `gain_db`, e.g. from `gain_db_for_dbfs`). At RTL its
  twin is `RfFileSource` replaying `render_bundle()`; give the node the same name in both backends,
  since noise is keyed by name.
- **Where the channel comes from**: `pathset=`, `channel=` (a committed `<stem>.npz` + `.json`), or
  `spec=` a `SceneSpec`, resolved `mode="cached"` through `load_or_trace(spec, channel,
  retrace=...)` (`"if_stale"`, `"never"` for a committed file, `"always"`) or `mode="live"` at
  `pre_sim`. **Tests use a committed channel file with `retrace="never"`: it needs only numpy, never
  Sionna.** Tracing needs `pip install -e ".[sionna]"` (CPU is fine).
- **The `sionna` marker**: tests that trace carry it; `pytest -m sionna` is a gate session (a skip
  fails it, and so does collecting fewer than `WANT_SIONNA_GATES`). The usual loop deselects it.

The channel sounder (`rt_sounder`) is the shot buffers with a ray-traced channel between them: the
host loads one period of a sequence into `RfShotTx` (`SHOT_LOOP`), `RfShotRx` announces windows whose
headers place every sample by index (`window_abs_index`), and the loop latency is declared as the
converter hop plus `RtChannel.latency_samp`.

## Testing, and the RTL rungs

- **pysim, no toolchain**: the edges' `assert_clean`, `StreamIF.dropped`, and each buffer's own
  checks -- `RfShotRx.assert_no_loss()`, `assert_windows_contiguous()` (drive a ramp: a gap in the
  numbers is a gap in the capture), `assert_windows_absolute()`; `RfShotTx.assert_handover()`,
  `assert_finite_completed()`; `RtChannel.assert_ran()`, `RfSampDelay.assert_ran()`. Count every
  verdict, every window, every word; a test that only checks the data that arrived cannot fail.
- **RTL (XSI)**, `-m xsi`, Vitis HLS / Vivado xsim **2025.1**, xczu48dr at 250 MHz: the
  within-block stall pysim cannot see, the converter models' word-level counts, exact cycle counts
  (`rf_shot_tx`: 359 DAC words, 0 zero-filled blocks; `rf_shot_rx`: 640 words captured, 0 dropped).
  A skipped `-m xsi` gate fails the session. Name the tool version beside any number. Follow the
  build rungs of the matching example (`systems/rtl.md` for the system flow).
- **Compare pysim and RTL by sample index, after each backend's own transient.** The leading
  transient is loosely timed and differs between backends (`rf_shot_tx`'s pysim filler is longer);
  every sample after it agrees.

## The traps the pages name

- **A read-then-write stage on the converter port** drops words (rule 1); a bigger FIFO does not fix
  it -- `rf_blk_delay`'s trap.
- **Loads closer than a pass apart under `absolute_index=1`**: the earlier armed shot is cancelled
  and never plays, yet every command is answered `SHOT_LOADED`; only the capture shows it. Space
  loads more than one pass apart (four refused frames is the threshold in `rf_shot_loopback`).
- **Aliasing at one buffer**: an address reading is known only modulo `depth * samp_per_word`;
  choose `depth` longer than the largest path delay plus the loop latency.
- **Epoch offset reads as path delay**: start one tile a block late and the reading moves exactly as
  a longer path would. Tie both directions to one `Rfdc`; never stagger `t0` to absorb latency.
- **Startup transient**: the DAC's leading zero-fill is physics on both backends. Declare it
  (`blk_latency`) and allow exactly that (`startup_blocks`), which also checks the grid index, so an
  over-declared latency fails too.
- **A payload left on `s_in`**: send the payload even when you expect `SHOT_BUSY`, or its words
  become the next header. A file-driven driver never reads verdicts, so everything queued behind a
  finite shot is `SHOT_BUSY`.
- **The output is never silent**: the TX player writes filler between shots; a design that stopped
  writing would starve the DAC.
- **A request and a blocking read for its reply on two streams deadlocks at RTL**: poll with
  `read_nb` (`rfshotbuf/tx_internal.md`, *Traps, collected*).
- **Effective vs container bits**: quantize at `bits_per_samp` (14), not the slot (16); with left
  justify, the low two slot bits are not the converter's, so a test ramp steps by 4.
- **What is not built** (say so, never work around it): pre-trigger capture, variable-length shots, a
  two-region (gapless) TX, the stream-based receiver, the converter's own NCO / mixer / decimation
  configuration (a fabric mixer is `Nco`), a loopback closed at RTL, a quadrature-modulator block joining two real channels.

## Which page before which step

| step | page |
|---|---|
| what the converter is and the order to read | `rf/index.md`, `rfdc/index.md` |
| wiring a first RF path, and what to do with the stream | `rfdc/quickstart.md` |
| shot or stream, or neither | `rf/choosing.md` |
| the word: packing, effective bits, justify | `rfdc/word.md` |
| every `Rfdc` parameter and what it refuses | `rfdc/converter.md` |
| channels; real and I/Q | `rfdc/channels.md`, `rfdc/iqmode.md` |
| the RF edge, sources and sinks, `t0`, the counters | `rfdc/rf_side.md`, `rfdc/sampling.md` |
| the AXIS side, the rate checks, boundary depth | `rfdc/axis_side.md` |
| the seven design rules | `rfdc/rules.md` |
| what pysim cannot tell you | `rfdc/fidelity.md` |
| playing a waveform; capturing | `rfshotbuf/tx.md`, `rfshotbuf/rx.md` |
| absolute indexing, loosely timed transients, what is not built | `rfshotbuf/tx_options.md` |
| the tasks, the lock, the measured cycles | `rfshotbuf/tx_internal.md` |
| the streaming family | `rfstreambuf/index.md` |
| a ray-traced channel or source | `rfenv/index.md` |

## Reference examples

`rf_blk_delay` (`rf_blk_delay/index.md`): the default pattern, a kernel between two sample buffers,
four loss counters held at zero, RTL through the system flow. `rf_shot_tx` (`rf_shot_tx/index.md`) and
`rf_shot_rx` (`rf_shot_rx/index.md`): each shot buffer in a harness, every verdict, exact XSI gates.
`rf_shot_loopback` (`rf_shot_loopback/index.md`): both shot buffers on one converter with
`absolute_index=1`, a delay read as an address difference (pysim only). `rt_sounder`
(`rt_sounder/index.md`): the same two buffers around `RtChannel`, a ray-traced channel sounded and
checked tap by tap against Sionna (pysim only). `rf_loopback`: the converter
and the loss counters at their simplest, and where the 72 dropped words came from. Copy their
harnesses (`wire_rf_shot_tx`, `wire_rf_shot_rx`, `RfShotLoopbackTB`, `RtSounderTB`, `RfBlkDelayTB`) rather than
writing your own. If a name is not on these pages, `waveflow_search` it -- **do not guess an API
name.**

## Before you finish, check your own work

- [ ] Every converter port is held by a buffer or by a one-word-per-firing ingress; no stage reads a
      block before writing on a converter port.
- [ ] The buffer family was chosen by the overlap question, and the choice is written down.
- [ ] The word comes from a type (a board preset), the width from `rfdc.axis_bitwidth`, samples packed
      with `pack` / the array utils; `iq_mode => complex_samp` holds.
- [ ] The design's own rate (slowest stage) is checked against the sample rate, not only the port's.
- [ ] Both directions of a loop are on one `Rfdc`; `t0_rx == t0_tx` unless a test means otherwise; the
      loop's block latency is declared, not fitted.
- [ ] Every run asserts the edges' counters, `dropped`, and the buffer's loss checks, and at least one
      test drives a counter off zero to a predicted value.
- [ ] Tests use a committed channel file (`retrace="never"`); anything that traces is marked `sionna`.
- [ ] pysim and RTL are compared by sample index after each one's transient; RTL numbers name
      Vitis / Vivado 2025.1.
- [ ] Anything asked for that is not built is stated, with what was used instead.
