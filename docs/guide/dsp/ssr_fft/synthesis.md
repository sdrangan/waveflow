---
title: Synthesizing the SSR FFT
parent: The SSR FFT
grand_parent: DSP Blocks
nav_order: 4
audience: hls
api: [SsrFft, write_sources, render_config, render_wrappers, task_instances, kernel_task]
summary: "How SsrFft becomes RTL: generic hand-written task bodies (a stage, a commutator, the reorder, an input register, two lane adaptors) and a generated configuration per FFT (edge adaptors over the generated array utils, per-stage formats, twiddle ROMs, one wrapper per task). The stage body is AMD's arithmetic with its quantization points spelled out; the commutator ticks in whole groups decided by a one-bit flag; the reorder's frame buffer is a stream_of_blocks pair or a single ping-pong task, measured at L/R + 5 and L/R. The traps found only at RTL -- a blocking read at a loop head strands a burst's tail, a sample count in the commutator's decision broke timing, and so did a commutator fed straight from a top-level port -- and what csynth reports."
---

# Synthesizing the SSR FFT

## Generic bodies, generated configuration

The C++ splits along what changes with the configuration:

- **Hand-written, generic** (`waveflow/dsp/ssr_fft/src/ssr_fft_tasks.h`): one body per *kind* of
  task -- a stage, a commutator, the two reorder variants, the input register, the two lane adaptors
  (for `lanes=True`) -- each a template.
- **Generated, per configuration** (`hls.py`, from the same `Geometry` the model uses):
  `ssr_fft_<config>.h` -- per edge an adaptor struct (`value_type`, width, `read`/`write` over the
  generated `<elem>_array_utils`), per stage a struct with its formats, its sub-transform length and
  its twiddle ROM -- and `ssr_fft_<config>_tasks.h`, one plain wrapper function per task.

So a format is written once, in Python, and both backends read it; and no body hand-packs a word.
The bodies are not extracted from the Python: they are written in the vocabulary the hardware needs
(`ap_fixed` temporaries at AMD's quantization points, skewed banks, a lane switch), which is not one an
extractor has. The Python twin of each body is the model function for that block, and the twins of the
commutators' *algorithms* are `cycle_ref.BufferedCommutatorTask` and `cycle_ref.CommutatorTask` (the
delay-line form), kept statement for statement in step with the C++ and tested against the model.

## The stage

One butterfly per word, then the rotation -- the vendor's arithmetic, with every quantization point
explicit, because that is where the bits are decided:

```cpp
// The library's complexMultiply: partial products truncated into T1, combined in T1, then cast to TP.
template <typename T1, typename T2, typename TP>
inline std::complex<TP> ssr_cmul(const std::complex<T1>& a, const std::complex<T2>& b) {
    T1 r1 = a.real() * b.real();
    T1 r2 = a.imag() * b.imag();
    T1 rr = r1 - r2;
    ...
    return std::complex<TP>(TP(rr), TP(ii));
}
```

A "cleaner" expression -- a full-precision complex product and one cast -- computes different bits
(measured wrong in 18 of 24 real parts). The stage's word counter `m` addresses its twiddle ROM at
`m·q` for output lane `q`; the ROM holds only the entries this stage reads.

### The direction per frame

With `direction="runtime"` each stage is `ssr_fft_stage_dir_task`. It reads the frame's direction
from its own FIFO at the frame's first word, and keeps the forward ROMs. For an inverse frame it makes
the two moves that turn the forward arithmetic into the inverse's, exactly
([Parameters](parameters.md#the-direction-chosen-per-frame)):

```cpp
const std::complex<out_t> v = (inv && (q & 1)) ? n[R - q] : n[q];   // outputs 1 and 3 swap
if (C::ROTATE) {
    const tw_t ti = C::tw_im(m * q);
    std::complex<tw_t> w(C::tw_re(m * q), inv ? tw_t(-ti) : ti);   // the conjugate twiddle
    y[q] = ssr_cmul<out_t, tw_t, out_t>(v, w);
}
```

The input register (`ssr_fft_dir_in_task`) reads a frame's direction word together with its first
sample word, then writes one copy to each stage's FIFO before passing the word on. The fixed-direction
bodies are untouched, so a fixed build synthesizes exactly as before.

## The commutator

`ssr_fft_commutator_buf_task` (`src/ssr_fft_tasks.h`), a ping-pong buffer of one group, skewed across `R`
banks ([what a commutator is](architecture.md#what-a-commutator-is)). One free-running task with both
halves inside -- the shape of the ping-pong reorder below, not a `stream_of_blocks` writer and reader,
whose lock is handed over once a block and costs cycles each time, where a block here is a group, as short
as 4 words. A write side and a read side run in the same II = 1 iteration, each on its own half:

```cpp
const bool do_w = !wfull && !s_in.empty();   // take a word whenever one waits and its half is free
const bool do_r = rfull;                     // read whenever a half holds a whole group
if (do_r) { ... v[b] = bank[b][(rhalf ? G : 0) + (b - j) * D + e]; y[l] = v[(l + j) & 3]; ... }
if (do_w) { ... bank[b][(whalf ? G : 0) + wcnt] = x[(b - i) & 3]; ... }
```

There is no decision per group and no flush: a half is read once it is full, whenever that is, so an idle
cycle in is an idle cycle out. The banks are partitioned (`ARRAY_PARTITION ... dim=1`) so each read and
write touches every bank once. Only the dependence **within** an iteration is declared false (a read and a
write in one iteration are always on different halves); the one **between** iterations is real at `D = 1`
-- the word written last is read on the next cycle -- and is left to the scheduler, which still reaches
II = 1. csynth puts the banks in registers at `D <= 4` and in BRAM at `D >= 16`; the commutator's estimate
is 2.662 and 2.066 ns respectively, at every length (Vitis HLS 2025.1, xczu48dr at 250 MHz).

### The delay-line form

`SsrFft(commutator="delay")`, the default until 2026-12-14: two triangles of delay lines and a lane switch,
ticked once a cycle. The switch's slot is a function of the tick count, so **ticks come in whole
groups** of `R·D`: a bubble inserted mid-group would put samples of two groups on the switch at once.
At each group boundary the task decides what the group is:

```cpp
if (cnt == 0) {
    dt = !s_in.empty();          // data, if a word is waiting
    tk = dt || flush;            // else one bubble group, if the last group was data
    flush = dt;                  // else idle: no tick at all
}
if (tk && (!dt || !s_in.empty())) { ... one tick ... }
```

One bubble group is always enough to push the previous group's tail out (a sample leaves at most
`(2R − 1)·D` ticks after its group starts), so the decision needs one flag. An earlier version kept a
**count** of samples inside, decremented on every write: that put the output path in the decision's
timing path, and the commutator missed 250 MHz by 1.29 ns; the flag gives +0.24 ns. Every sample also
carries a valid bit through the delay lines, and only valid words are written -- nothing is written
that was not read.

That group of bubbles is what costs the delay-line build a frame after a gap: at the transposer's last
commutator (`D = L/16`) it is a frame long, and a frame that arrives while it runs waits for it --
`max(2L/R, L/R + g)` ([Timing](timing.md)).

## The reorder: two ways

The digit reversal ends in a frame buffer: one frame written at the permuted word addresses while the
previous one is read out in order. `SsrFft(reorder=...)` builds it either way; both are bit-exact,
both run 500 frames back to back without a stall.

| `reorder` | structure | measured interval (L = 64) |
|---|---|---|
| `"sob"` (default) | writer task `→ hls::stream_of_blocks<ap_uint<W>[L/R], 2> →` reader task | 21 = `L/R` + 5 |
| `"pingpong"` | one task holding both halves, a write side and a read side running every cycle | **16 = `L/R`** |

The `stream_of_blocks` pair costs five cycles a frame (four with `lanes=True`, where the reader
writes an internal FIFO rather than the output port) because its bodies are **single-firing**: a
write or read lock is an RAII object scoped to one frame, so the reader is re-entered -- and its lock
re-acquired -- once a frame. The ping-pong task has no lock and no per-frame entry; its two halves
change hands on two flags. At `L = 1024` the difference is 2%; at `L = 64`, 31%.

## Traps found at RTL

Each passed csim. Each is general to free-running HLS, not to the FFT.

- **A blocking read at a `while (1)` head strands the end of a burst.** Vitis implements these loops
  as stall-style pipelines: when the read at the head waits, the iterations already in flight freeze
  with it. So when a burst ends, its last few words sit in a stage's pipeline registers until more
  input comes; the next commutator waits mid-group for them, and the burst's tail never leaves --
  measured: 8 frames in, 5 out, the first stage having read 128 words and written 125. Vitis refuses
  `style = flp` on these loops ("more than one exit branch"). The fix is in the bodies: **every loop
  head tests `empty()` and reads only when a word is there**, so an iteration with nothing to read
  does nothing and the pipeline keeps draining. Writes stay blocking: a full output must stall the
  task -- that is back-pressure.
- **A commutator straight off a top-level port missed timing.** Its group decision reads its
  input's empty flag; off an internal FIFO that meets 250 MHz with +0.44 ns to spare, but off the
  top-level AXIS port it missed by 0.16 ns. So the `RadixWord` input goes through `in_reg`, a one-word
  register task, first -- a raw copy that puts an internal FIFO in front of the first commutator, for
  two cycles of latency.
- **Csim is not a verdict on `hls::task` + `stream_of_blocks`.** With a commutator back-pressuring
  into the SOB writer, csim corrupted frames; the commutator alone under back-pressure, and the SOB
  pair alone behind other tasks, were each exact. The RTL was exact. The task chain without the SOB is
  gated in csim; the reorder is judged under XSI.

## What csynth reports

At `L = 64`: every loop II = 1; 24 DSPs, the vendor's `12·(S−1)` -- one twiddle rotation per lane per
stage boundary, three DSPs per complex multiply; worst slack +0.06 ns at 250 MHz on the RFSoC 4x2.
At `L = 4096` the worst slack is 0.00 ns -- met, with no margin. Resources per length, against the
vendor core, are in the [example's resource page](../../../examples/ssr_fft/resource.md).

The direction chosen per frame, against the fixed builds at `L = 64` with the ping-pong reorder
(csynth estimates, xczu48dr at 250 MHz, Vitis 2025.1):

| build | DSP | BRAM | FF | LUT | worst slack |
|---|---|---|---|---|---|
| forward (`inverse=False`) | 24 | 6 | 8306 | 10402 | +0.06 ns |
| inverse (`inverse=True`) | 24 | 6 | 8303 | 10402 | +0.06 ns |
| either, per frame (`direction="runtime"`) | 24 | 6 | 9168 (+10%) | 11537 (+11%) | +0.06 ns |

No DSP and no memory: the swap and the twiddle's sign are multiplexers in front of the same
multipliers, and the ROMs are the forward ones. One runtime build costs about 55% of a forward and an
inverse build side by side.
