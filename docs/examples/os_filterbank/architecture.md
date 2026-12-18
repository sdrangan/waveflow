---
title: The filter bank's architecture
parent: One FFT shared by every channel
nav_order: 4
---

# Architecture

Eight kinds of task round one loop: a `front` a channel, the arbiter, `pre`, the FFT, `post`, and three
demuxes. The **[block diagram](diagram.html)** is drawn from `OsFilterBank` itself: double-click a block
to look inside, hover for its resources. The loop by hand:

```mermaid
flowchart LR
  sin(["s_in_c"]) --> front["front_c (a channel each)"]
  front -- "blk: Tag + block" --> arb["arb: StreamArbiter, priority"]
  arb -- "frame" --> pre
  arb -- "m_sel: whose input" --> pre
  pre -- "s_dir: forward or inverse" --> fft["fft: SsrFft, direction per frame"]
  pre -- "x" --> fft
  pre -- "tag" --> post
  fft -- "y" --> post
  coef(["s_coef: H_c, loaded once"]) --> post
  post -- "fb: X * H_c (input 0)" --> arb
  post -- "ans" --> dans["dmx_ans"] --> out(["m_out_c"])
  post -- "st" --> dst["dmx_st"] --> stat(["m_status_c"])
  post -- "crd" --> dcrd["dmx_crd"] -- "a credit a block" --> front
```

## The stages

| stage | what it does | the pattern's part |
|---|---|---|
| `front_c` (one a channel) | per block: wait for a credit, read the `B` new samples, then send `Tag` + the `P` kept samples + the new ones -- the whole block read first | credits; a frame announced only when complete |
| `arb` | `StreamArbiter`, priority, 4 inputs: input 0 the feedback, 1-3 the channels; 2-burst frames (`Tag`, then the words) | the arbiter, feedback first |
| `pre` | reads the arbiter's index (`m_sel`: 0 is the feedback, so inverse) and the frame; writes the direction to the FFT's `s_dir`, the tag to `post`, the words to the FFT | the direction per frame; the tag beside the unit |
| `fft` | `SsrFft(L=64, reorder="pingpong", direction="runtime")` | the shared unit |
| `post` | loads the three filters once; then per frame: pass 0 multiplies by `H_c` and sends the product back as a feedback frame; pass 1 answers the block, a `Status` after a job's last block, and a credit to the channel | resident data in slots; the unit never blocks on a result |
| `dmx_ans`, `dmx_st`, `dmx_crd` | `StreamDemux(route="header")` on the `ch` field of `Resp`, `Status`, `Crd` | results back to their client |

The three stage bodies are the example's own (`src/os_front_task.h`, `os_pre_task.h`, `os_post_task.h`);
the arbiter, the demuxes and the FFT come from the library.

## Why it cannot deadlock

- **A channel sends a block only with a credit**, `CR = 2` a channel, and `post` returns one per block
  answered. So at most `C * CR = 6` blocks are in the loop, each with one frame in flight.
- **Every link in the loop holds what those blocks can put there.** The feedback link holds six frames
  (`DEPTH["fb"] = 102` words), the tag and index links seven words. So `post` never blocks writing a
  feedback frame, and the arbiter never waits on a frame that is not coming.
- **Feedback first.** Input 0 of the arbiter is the feedback, so blocks already in the loop finish
  before new ones enter.

The witness is on [pysim](pysim.md#the-deadlock-witness): with the credit made ineffective and the loop's
links shortened, the same bank answers only some of its jobs, and the run still ends cleanly.

## The loop in the generated top

The feedback is a channel like any other, at its stated depth: `post` writes it, the arbiter reads it as
input 0, and the FFT is one call in the same top with its `s_dir` fed by `pre`. The top holds the three
fronts, the arbiter, `pre`, `post` and three demuxes as tasks, and the FFT as one call
(`test_the_generated_top_carries_the_loop`).
