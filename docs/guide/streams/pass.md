---
title: StreamPass
parent: Stream Blocks
nav_order: 6
audience: python
api: [StreamPass, StreamPassStep, shell_of]
summary: "StreamPass: one stream in, the same stream out, every word unchanged, a word a cycle -- framed or a plain word stream. It exists for the FIFO it puts between two things: a calibration shell (harness(..., context=\"internal\")) puts one on every port of the module it calibrates, so the module's ports are internal FIFOs, as they are inside the composite it is used in. Its body (templated on width, a copy index and the port word types), its build step and its RTL gates."
---

# StreamPass

```python
from waveflow.streams import StreamPass, StreamPassStep

p = StreamPass(name="p", sim=sim, bitwidth=128)                  # framed: TLAST carried
q = StreamPass(name="q", sim=sim, bitwidth=184, framed=False)    # a plain word stream, framed by count
```

One input, `s_in`; one output, `m_out`. Every word read is written unchanged, TLAST included. The block
decides nothing and knows no message format.

| parameter | meaning |
|---|---|
| `bitwidth` | the data width of both ports |
| `framed` | `True` (default): framed ports, TLAST carried; `False`: plain word streams |
| `has_tlast` | a plain stream's TLAST pin at a top's port: carried, never used |

## What it is for

A pass changes nothing in the data. What it adds is the FIFO between it and its neighbour. Its use is the
**calibration shell** ([`shell_of`](../timing_model/composites.md#2-calibrated-on-the-patterns-it-will-see)):
calibrating a stage in a build of its own puts the stage's ports at the top's AXI-Stream ports, with
Vitis's register slices on them. Inside the composite where the stage is used, the same ports are internal
FIFOs, and its loops are not timed the same there. A shell puts a pass on every port, so the stage sits on
internal FIFOs as it does in the composite, and the passes take the top's ports.

## In pysim

`run_iter` is `copy_burst(s_in, m_out)`: a burst copied as its words arrive (cut-through, as the HLS body
forwards a word a cycle).

## In HLS

`stream_pass_task.h`, copied into a build by `StreamPassStep`:

```cpp
template <int W, int K, typename TI, typename TO>
static void stream_pass_task(hls::stream<TI>& s_in, hls::stream<TO>& m_out);      // framed
template <int W, int K>
static void stream_pass_raw_task(hls::stream<ap_uint<W> >& s_in, hls::stream<ap_uint<W> >& m_out);
```

`TI` / `TO` are the ports' word types, supplied by the generator where the block sits, as for
[`StreamBroadcast`](broadcast.md). The body is a free-running element stage: one `while (1)` loop at
`PIPELINE II=1` that copies a word whenever one is waiting (`loop_optimization.md`, *A free-running element
stage*). One word per firing, unpipelined, would take two cycles a word into a top's AXI-Stream port; the
loop takes one, in either direction, which the shell needs: a stage behind a pass at half rate would be held
back by it.

`K` is the block's copy (`HlsCopy`, `waveflow/build/hls_copies.py`; [two FFTs in one top](../dsp/ssr_fft/build.md#the-fft-as-your-top-or-inside-it)): the body keeps no state, so `K` changes
nothing but the function's name. Two passes of one width and framing in one top would otherwise be one
function instanced twice, which Vitis names `_U0` and `_U1` in an order the trace manifest cannot predict;
with a copy each is its own instance. The shell numbers them. `K` is always given, as the port types
follow it.

It declares `drains_inputs`: it reads whenever its output has room.

## Its gates

`waveflow.streams.rtl` builds it in its own harness; the output's recording at RTL equals pysim's, burst for
burst, framed and plain (`tests/streams/test_pass.py`, `-m xsi`).

```bash
python -m waveflow.streams.rtl work/pass --block pass
python -m waveflow.streams.rtl work/passr --block pass_raw
```

## See also

- [Timing a composite](../timing_model/composites.md) -- calibrating a stage on the ports it has in its
  composite.
- [`StreamFramer`](framer.md), [`StreamBroadcast`](broadcast.md) -- the other one-word-a-firing blocks.
