---
title: SSR FFT architecture
parent: The SSR FFT
grand_parent: DSP Blocks
nav_order: 0.5
audience: python
api: [SsrFft, Geometry]
summary: "How SsrFft is built: the input transposer, the radix-4 stages and their twiddle rotations, the commutators between them, the digit-reversal reorder, as one free-running hls::task each; what a commutator actually is (an R x R block transpose through a ping-pong buffer of one group, skewed across banks, with a worked example; and the delay-line form it replaced); why the digit reversal is a commutator plus a whole-word permutation; why nothing stops between frames; where the arithmetic loses precision and how the output grows; and what each layer of Waveflow contributes."
---

# Architecture

```mermaid
flowchart TB
  subgraph IN["in"]
    direction LR
    sin(["s_in<br/>one RadixWord a beat"]) --> li["in_reg<br/>a one-word register"]
  end
  subgraph TP["input transposer: S − 1 commutators"]
    direction LR
    t0["commutator<br/>D = 1"] --> t1["commutator<br/>D = 4"] --> tn["… commutator<br/>D = L/16"]
  end
  subgraph ST["stages 0 .. S − 2: a stage, then its commutator"]
    direction LR
    s["stage s<br/>butterfly + twiddle rotation"] --> c["commutator<br/>D = L / 4^(s+2)"]
    c -. "s + 1" .-> s
  end
  subgraph LS["last stage and the digit-reversal reorder"]
    direction LR
    sl["stage S − 1<br/>butterfly only"] --> rc["commutator<br/>D = L/16"] --> rb["frame buffer<br/>whole-word permutation"]
  end
  subgraph OUT["out"]
    direction LR
    mout(["m_out<br/>one RadixWord a beat"])
  end
  IN --> TP --> ST --> LS --> OUT
```

A radix-4 decimation-in-frequency FFT has `S = log4 L` **stages**; each applies one radix-4
**butterfly** to four samples and, for all but the last stage, **rotates** each output by a twiddle
factor. The hard part is not the arithmetic but getting each butterfly's four inputs onto one word:

- **The input transposer.** Stage 0's butterfly `m` needs `x[m]`, `x[m + L/4]`, `x[m + 2L/4]`,
  `x[m + 3L/4]` -- samples a quarter-frame apart, which arrive on different words. `S − 1`
  commutators regroup them so that word `m` carries exactly those four, one per lane.
- **The stages.** Each word is one butterfly: lane `p` is its input `p`, and lane `q` of the output
  is its output `q`. The butterfly multiplies by `±1, ±j` only, so it is exact; the twiddle rotation
  after it is the only lossy step.
- **The stage commutators.** Stage `s+1` needs inputs `L/4^(s+2)` apart, so a commutator follows
  every stage but the last.
- **The reorder.** The last stage leaves the bins in digit-reversed order. Turning that into natural
  order takes one more commutator and a frame buffer -- see [the digit reversal](#the-digit-reversal).

Every box is one `hls::task`; every arrow is a stream of one `RadixWord` a cycle. At `L = 1024`
(`S = 5`) that unrolls to: the input register, the transposer's commutators at `D` = 1, 4, 16, 64,
then stage 0, commutator 64, stage 1, commutator 16, stage 2, commutator 4, stage 3, commutator 1,
stage 4, the reorder's commutator (64) and buffer -- 17 tasks with the SOB reorder (its buffer is a
writer and a reader), 16 with the ping-pong one. With `lanes=True` the register is replaced by a
`lanes_in` adaptor (four sample ports joined into a `RadixWord`) and a `lanes_out` adaptor follows the
buffer ([Interfaces](interfaces.md)).

## What a commutator is

A commutator is an **`R × R` block transpose**. View the stream as `R` lanes by time, cut into
**groups** of `R` slots of `D` words each: slot `i`, lane `j` moves to slot `j`, lane `i`. Different
places in the FFT need different `D` -- the transposer uses `D = 1, 4, 16, ...`, the stage
commutators the same sizes in reverse -- but it is one operation, one Python function
(`model.commute`) and one C++ body, templated on `D`.

In hardware it is a **ping-pong buffer of one group**: `R` banks, each two halves of `R·D` words. The
write side fills one half as words arrive; once the half holds a whole group, the read side empties it
in output order while the write side fills the other. A word can only be read once its group is
complete, so every sample comes out one group, `R·D` words, after it went in, plus the task's pipeline.

Each output word takes one sample from each of `R` input words, so the samples are **skewed across the
banks** for every read to hit a different bank: input slot `i`, lane `j`, position `e` is written to bank
`(i + j) mod R` at word `i·D + e`. A write puts each of its `R` samples in a different bank; a read of
output slot `j` takes lane `i` from bank `(i + j) mod R` at word `i·D + e`, again one per bank. Both run
every cycle, at II = 1. The smallest case, `R = 2`, `D = 1`, turns words `(a0, b0), (a1, b1)` into
`(a0, a1), (b0, b1)`:

| step | bank 0 | bank 1 | word out |
|---|---|---|---|
| write slot 0, `(a0, b0)` | `a0` at 0 | `b0` at 0 | |
| write slot 1, `(a1, b1)`: skewed, lane 0 to bank 1 | `b1` at 1 | `a1` at 1 | |
| read slot 0: lane 0 from bank 0 at 0, lane 1 from bank 1 at 1 | | | **`(a0, a1)`** |
| read slot 1: lane 0 from bank 1 at 0, lane 1 from bank 0 at 1 | | | **`(b0, b1)`** |

The buffer keeps no phase and needs no flush: the read side starts when a half is full, whenever that
is. So an idle cycle at the input is an idle cycle at the output, and no more -- the frame interval after
a gap of `g` cycles is `L/R + g`, and a frame's latency is one value whatever arrived before it
([Timing](timing.md)).

**The delay-line form**, `SsrFft(commutator="delay")`, the default until 2026-12-14, is kept for
comparison. It needs no addressing, only shift registers and a switch: lane `j` delayed `j·D` words, a
switch that moves output lane `l` to input lane `(k − l) mod R` as the slot `k` advances every `D` words,
and lane `l` delayed `(R − 1 − l)·D` more. Every sample comes out `(R − 1)·D` words later, `D` sooner
than the buffer's. But it ticks in whole groups and must push a group of bubbles through after its last
data to empty the output triangle, so after **any** idle cycle the FFT loses a frame-time:
`max(2L/R, L/R + g)`. The buffered form costs a group of latency per commutator (about `11L/48` over the
FFT, 221 cycles at `L = 1024`) and a few BRAM to remove that (`plans/ssr_fft_gap_throughput.md`).

A group spans `R·D` words, never more than a frame, so a commutator never mixes frames: output frame
`k` comes entirely from input frame `k`, delayed. That is what lets the Python model treat each
commutator as a pure re-indexing of the frame.

## The digit reversal

The last stage's word `b` holds bins that belong on the *same* lane of four *different* output words,
so the reorder is not a permutation of words. It factors into two steps, both checked at every
length: a **whole-frame commutator** (`D = L/R²`), which puts every bin on its final lane, then a
**permutation of whole words** -- keep the top base-`R` digit of the word index, reverse the rest --
through a frame buffer: one half filled at the permuted addresses while the other is read in order.
At `L = 16` and 64 the permutation is the identity. The buffer has two implementations, chosen with
`SsrFft(reorder=...)`; see [Synthesis](synthesis.md#the-reorder-two-ways).

## How it runs: nothing stops

Every task is a `while (1)` loop at one word per cycle. There is no per-frame function to return
from, no loop bound to reach, no window to drain; a frame exists only as a **counter** -- the word's
position in its sub-transform, which addresses the twiddle ROM, and a commutator's place in its
group. So frames follow each other with no gap, and the interval is `L/R` back to back -- and, with the
buffered commutators, `L/R + g` after a gap of `g`.

That is the whole difference from the vendor core, whose blocks are functions a dataflow region
calls once per frame. [The Vitis FFT](../../vitis_l1/fft/index.md#why-vitisfft-is-far-below-the-architectures-rate)
has the measurements; this module keeps the vendor's arithmetic and replaces only the data movement.

## The numbers

The bits are AMD's, statement for statement, so `waveflow.vitis_l1.fft` -- bit-exact against the
vendor library -- is the reference, and `waveflow.dsp.ssr_fft.model` computes them per stage on the
stream's own word and lane order. Precision is lost in exactly one place: the inter-stage twiddle
rotation, which truncates each partial product into its first operand's format. Everything else
grows -- each stage's two adder levels add a bit -- so the output is wider than the input:

```
OUTPUT_WL = in_W + log2(L) + 1        # ap_fixed<16,2> in, L = 1024  ->  ap_fixed<27,13> out
```

Each edge carries its own width: `ap_fixed<16,2>` through the transposer, then 19, 21, 23, 25 bits
after the stages at `L = 1024`, and 27 out.

## What each layer contributes

| | |
|---|---|
| the bits | `model.py`: the vendor's arithmetic per stage, on the wire order; `Geometry` for everything derived from `L` |
| the commutator, tick by tick | `cycle_ref.py`: the C++ algorithm in Python, tested against the model's re-indexing |
| the module | `SsrFft`: a composite with one child per task; its pysim runs one child per task too |
| the C++ | `src/ssr_fft_tasks.h`, generic and hand-written; formats, ROMs and per-task wrappers generated by `hls.py` |
| the top and the testbench | generated from the module graph and the testbench graph |
| the evidence | `tests/dsp/ssr_fft/`: model, csim (`-m vitis`), RTL (`-m xsi`) |
