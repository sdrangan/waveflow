---
title: Complex — runtime addresses and a complex datapath
parent: Custom Hooks
nav_order: 4
audience: hls
api: [MemRStream, read_stream_lane, write_stream_lane, cmult, cshift, cx_requantize]
summary: "The complex hook pattern, in the free-running flow: when where to read depends on a command's fields, the kernel computes the address and sends it to a MemRStream as a read command (it never drives m_axi itself); when the datapath is complex fixed point, the hand-written body is a lane loop through the generated routines with full-precision complex_utils calls and one quantization. Walked through fir_block's framer and fft_corr's conjugate multiply."
---

# Complex — runtime addresses and a complex datapath

The [block](./block.md) and [stream](./stream.md) patterns cover an operand you can name up front or
one that arrives in order. This page covers the two harder cases a hand-written body meets:

- **the address depends on the command**: a base address, a length, a stride from the command's
  fields;
- **the datapath is complex fixed point**: products and scales whose precision has to match the Python
  golden bit for bit.

In the free-running flow both have one answer each, and neither is hand-built pointer arithmetic on an
`m_axi` port.

## Runtime addresses: send the address, let the adaptor read

A Waveflow [kernel](../systems/kernels.md) works on streams only. When the data it needs sits at an
address its command names, the kernel **computes the address and sends a read command** to a
[`MemRStream`](../interface/axi_mm/master.md#memrstream-in-band) adaptor, which runs the burst and
streams the words back. The address arithmetic stays in the kernel, where the command is; the bus stays
in the adaptor, which is generated.

The worked example is the block FIR's framer,
[`examples/fir_block/fir_cmd_rx_task.h`](../../../examples/fir_block/fir_cmd_rx_task.h): it reads a
`FirCmd`, turns its sample count into a word count, and sends one `MemRCmd` with the command's
descriptor riding behind it:

```cpp
const int LW = fir_au::lane_capacity<MEM_DW>();   // samples a word, from the generated routines
MemRCmd memr;
memr.addr = c.src_off;                              // the address the command named
memr.len = ((int)c.n + LW - 1) / LW;                // n samples is ceil(n / LW) words
memr.fwd_bursts = 1;                                // relay the descriptor that follows
memr.write_framed_stream<MEM_DW>(cmd_out);
```

The rules that come with it:

- **Addresses are in the adaptor's units**, not bytes
  ([Addressing](../interface/axi_mm/master.md#addressing--element-coordinates-not-bytes)); only the
  schema-aware kernel knows how many samples a word holds, so it does the conversion.
- **Strided rows or a gather are a read command each**: a loop in the kernel that sends one `MemRCmd`
  per row, at `base + i * stride`. [`SystolicEngineMem`](../dsp/systolic/systolic_engine_mem.md) computes
  the address of each tile of `A`, `B` and `C` from the bases in its job descriptor this way.
- **The descriptor rides with the data** (`fwd_bursts`), so the stage that receives the burst knows what
  it is without a side channel ([The in-band protocol](../interface/axi_mm/master.md#memrstream-in-band)).

## A complex datapath: full precision, one quantization

The worked example is the conjugate multiply of the FFT correlator,
[`examples/fft_corr/src/conj_mult_task.h`](../../../examples/fft_corr/src/conj_mult_task.h). Per word it
takes four bins of each spectrum and writes four samples of `xhat * conj(yhat) / 2^SH`:

```cpp
corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_x, a);   // the generated lane routines
corr_cx_spec::read_stream_lane<CORR_W_SPEC>(s_y, b);
for (int q = 0; q < PF; ++q) {
#pragma HLS UNROLL
    const auto p = complex_utils::cmult(a[q], complex_utils::conj(b[q]));
    z[q] = complex_utils::cx_requantize<in_c, req_t>(complex_utils::cshift<-CORR_SH>(p));
}
corr_cx_in::write_stream_lane<CORR_W_X>(z, m_z);
```

Three things make it bit-exact with the Python golden:

- **Every call has a Python twin.** `cmult`, `conj`, `cshift` and `cx_requantize` in `complex_utils.hpp`
  are the HLS side of `waveflow.utils.complexutils` and `fixputils`; the golden makes the same calls in
  the same order ([the scale](../../examples/fft_corr/golden.md#the-scale)). No re/im formula is written
  by hand.
- **Full precision until the end.** The product is exact (`ap_fixed<56,28>`); `cshift` moves the binary
  point, so the division by `2^SH` costs no hardware; the **one** lossy step is `cx_requantize` into the
  next block's format, with the overflow mode chosen (`AP_TRN, AP_SAT`: saturate, never wrap).
- **Lanes through the generated routines.** The body never slices a word: `read_stream_lane` and
  `write_stream_lane` of each element type unpack and pack the `PF` lanes
  ([the lane loop](../vectorization/hls/loop_optimization.md#the-lane-loop-several-samples-per-word-packing-and-unpacking)).

The formats are chosen on the golden first ([The correlator's golden](../../examples/fft_corr/golden.md));
the HLS body only repeats the calls.

## The traps

- **A library multiply that rounds early.** `ssr_fft_hls::ssr_cmul` rounds each partial product into
  its first operand's type; a product of two spectra overflows that type and wraps. The exact `cmult`
  followed by a single requantize does not.
- **A blocking read at the head of a free-running loop.** `conj_mult_task` runs free on two streams and
  reads only when `empty()` says both have a word. A blocking read there strands a burst's last words
  in the pipeline ([a free-running element
  stage](../vectorization/hls/loop_optimization.md#a-free-running-element-stage-a-word-whenever-its-inputs-have-one)).
- **A hand-packed word.** Packing lanes with shifts and masks drifts from the schema the first time a
  format changes; the generated routines do not.

The full walk-through, with the timing of frames back to back, is the correlator's
[RTL page](../../examples/fft_corr/rtl.md#the-multiply).

## When to use it

- the **address comes from the command** (a base, a length, a stride): compute it in the kernel and send
  a `MemRCmd`;
- the **datapath is complex fixed point** whose intermediates must match the golden: a lane loop of
  `complex_utils` calls with one quantization;
- for an operand that is a simple resident block, use [block](./block.md); for one that arrives in order
  on a stream with no address, [stream](./stream.md).

## See also

- [Kernel transfer reference](./reference.md) — the transfer calls in one place.
- [Master side — streaming memory kernels](../interface/axi_mm/master.md) — `MemRStream` and `MemWStream`.
- [The correlator's golden](../../examples/fft_corr/golden.md) — the formats, chosen on the golden.
- [`examples/fir_block/fir_cmd_rx_task.h`](../../../examples/fir_block/fir_cmd_rx_task.h) and
  [`examples/fft_corr/src/conj_mult_task.h`](../../../examples/fft_corr/src/conj_mult_task.h) — the two
  worked bodies.
