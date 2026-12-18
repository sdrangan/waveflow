---
title: A timed model
parent: Get started
grand_parent: Waveflow
nav_order: 6
summary: "Step 6 of the Get started conversation: the golden becomes a timed simulation (pysim). Two free-running kernels, bit-exact with the golden, each tested alone and then together. The researcher set the latency target (one slot); a sweep over the FIR's multiply-accumulates a cycle found 8 is the smallest that keeps up (0.43 ms), and the timeline of a run showed the price: the equalizer must hold a slot of data, about 5.9 Mbit. The timing is a plan, every assumed number labelled, until the RTL."
---

# A timed model

## The prompt

> **You:** What's next?

## What came back: the design as kernels

The agent split the golden into the two blocks the hardware will have, as Waveflow **kernels**: free-running
modules that read and write streams and fire once per message.

- **`rx`** takes each symbol's subcarriers as the FFT delivers them, sends least squares on the pilots to
  the filter, and passes the data symbols on to the equalizer.
- **`fir`** applies the slot's table from the host at **P** complex multiply-accumulates a cycle, and
  answers each slot with the estimate and a status (`OK`, or `BAD_TABLE` for a table loaded for the wrong
  user).

Each kernel was tested alone in its own harness, then the two together, on the workload's scenarios:
**bit-exact with the golden**, word for word. Every test asserts the counts, so a dropped word or a hung
stage fails rather than passes quietly.

The timing is **a plan**. Each stage's delays are estimated from how its hardware will be built (a word a
cycle on the links, `ceil(4 × 65 / P)` cycles a subcarrier in the filter) and two numbers are assumed,
each labelled as such: a pipeline depth of 16 cycles in the filter and 2 in `rx`. [The RTL](rtl.md) will
replace them.

## The questions it asked

> **Agent:** The latency target: the estimate one symbol after the DMRS, or within a slot?

> **You:** One slot latency

With a slot to work in, the agent swept P, the filter's multiply-accumulates a cycle, on four Munich slots
back to back:

| P | cycles a subcarrier | latency after the DMRS | |
|---|---|---|---|
| 4 | 65 | grows every slot | holds back the FFTs: samples lost |
| 6 | 44 | grows every slot | falls behind |
| **8** | **33** | **0.43 ms, every slot** | **meets the one-slot target** |
| 16 | 17 | 0.22 ms | |

> **Agent:** P = 8 meets the target with the fewest multipliers, but the equalizer then holds a slot of
> data. Fewer DSPs, or less memory?

> **You:** Keep P 8 one slot

## The timeline of a run

The agent recorded the run's activity, with no change to the model, and drew it: each stream's transfers
over time, for four Munich slots at P = 8. It is live below: scroll to zoom, drag to pan, hover a span.

<iframe src="../examples/chest_kr/timeline.html" title="Four Munich slots at P = 8, the pysim timeline" width="100%" height="560" loading="lazy" style="border: 1px solid #d0d7de; border-radius: 6px;"></iframe>

[Open it full screen](../examples/chest_kr/timeline.html).

The timeline shows what the latency costs. The equalizer cannot start a slot until its estimate is out, so
it holds every data symbol that comes first: at P = 8, a whole slot, about **5.9 Mbit**, some 20 of the
chip's UltraRAMs. The multipliers saved are paid in memory. At P = 16 the latency halves and the buffer is
8 symbols, for twice the multipliers.

The code: [`chest.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest.py) (the
kernels) and [`timeline.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/timeline.py)
(the sweep and the figures).

## What to notice

- **The model is the golden plus time.** Each kernel calls the golden for its arithmetic, so the timed model
  cannot disagree with it on values, only add when each value moves.
- **Assumed numbers are labelled.** A plan is useful before any hardware exists, as long as it says which of
  its numbers are guesses. The next two pages replace them.
- **A tradeoff you would not have asked about.** Nobody asked how much memory the equalizer needs; the
  timeline showed it.
- **For this design, a formula would do.** The latency is a lead plus 3,275 × 33 cycles. A timed model
  earns its keep when the timing depends on the data, as in the [Overview](../overview/)'s example.

**Next:** [the RTL](rtl.md).
