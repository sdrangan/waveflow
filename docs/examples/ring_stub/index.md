---
title: The smallest feedback cycle
parent: Reference examples
nav_order: 8.3
example_dir: examples/ring_stub
summary: "The smallest composite with a cycle: one unit K (Inc, adds 1) used twice per job, its output fed back to its own input frame by frame through Mux and Post, a tag beside K and a credit a job on the loop. Mux takes feedback first and admits a new job only with a credit; Post announces a feedback frame only once it is complete; FMAX = 4 jobs in the loop. Without the credit the loop deadlocks and pysim still returns: assert the counts. Three hand-written HLS bodies, the generated top carries fb and crd as ordinary channels; RTL equals pysim word for word, the loop's last-status cycle pinned (Vitis HLS / xsim 2025.1, xc7z020 at 100 MHz)."
---

# The smallest feedback cycle

## Learning objectives

1. **Build a cycle inside a composite** -- a stage fed back its own output -- with a tag beside the
   shared unit and a credit a job on the loop, so the unit never blocks on its output
   ([a cycle inside a composite](../../guide/systems/shared_kernels.md#a-cycle-inside-a-composite);
   `test_the_composite_matches_the_golden`).
2. **Size the loop so it cannot deadlock**: at most `FMAX` jobs in the loop, every loop link deep
   enough for what they can put there, a feedback frame announced only when complete
   (`test_more_jobs_than_credits`).
3. **Assert counts, because a deadlocked cycle looks like success**: with the credit defeated, pysim
   returns without error and only the missing statuses show it
   (`test_without_the_credit_the_loop_deadlocks_and_the_run_still_returns`).
4. **Model a polling arbiter in pysim** with `wait_any`, feedback first, where its HLS body polls with
   `empty()` (`Mux` in `ring_stub.py`; `test_rtl_recordings_match_pysim`).

## What it shows

The [block diagram](diagram.html) is drawn from `RingStub`; the cycle is sketched below.

Per job, `Job(tx_id, n)` and `n` 64-bit words enter `Mux`; `K` adds 1 to each word; `Post` sends a
pass-0 frame back to `Mux` on `fb` (store and forward) and answers a pass-1 frame -- `Resp`, the words
plus 2, `Status` -- returning a token on `crd`. Output order does not depend on timing, so RTL and
pysim record the same words.

```mermaid
flowchart LR
  in(["s_in"]) --> mux["Mux"]
  mux -- "k_in" --> k["K (Inc)"]
  k -- "k_out" --> post["Post"]
  mux -. "tag, one a frame" .-> post
  post -- "fb: pass-0 frames" --> mux
  post -- "crd: a token a job" --> mux
  post --> out(["m_out, m_status"])
```

## The files

| file | what to copy from it |
|---|---|
| `examples/ring_stub/ring_stub.py` | the schemas (`Job`, `Tag`, `Crd`, `Resp`, `Status`); `Mux` (credit, feedback first, `wait_any`), `Inc`, `Post`; `RingStub` with its `DEPTH` table and `FMAX` |
| `examples/ring_stub/src/ring_mux_task.h` | polling two inputs with `empty()`, feedback first, a whole frame at a time |
| `examples/ring_stub/src/ring_post_task.h` | buffering a feedback frame before announcing it; the credit back |
| `examples/ring_stub/src/ring_inc_task.h` | the unit used twice |
| `examples/ring_stub/ring_stub_build.py` | the composite, `K` alone and `Post` alone through compare (`Mux` has no harness: alone, its interleaving depends on the stand-ins' timing) |

## The trap

A cycle of full FIFOs -- `Post` blocked on `fb`, `Mux` blocked on `K` -- stops the run with no error:
the simulation runs out of events and returns as if finished. The witness test removes the credit and
shortens the loop links: the loop check warns (`LoopDepthWarning`) and fewer statuses come out than
jobs went in. Every test counts the bursts on `m_status`.

## Checked by

| test | level |
|---|---|
| `test_the_composite_matches_the_golden` (`test`, `long`, `late`), `test_each_stage_alone_matches_the_golden`, `test_more_jobs_than_credits`, `test_without_the_credit_the_loop_deadlocks_and_the_run_still_returns`, `test_the_generated_top_carries_the_cycle_as_channels` | pysim, codegen |
| `test_rtl_recordings_match_pysim` (the composite on three scenarios, `K` alone, `Post` alone), `test_rtl_loop_timing_is_exact` (last status at cycle 934, 6,282 and 1,231 for `test`, `long`, `late`) | csynth and XSI, Vitis HLS / xsim 2025.1, xc7z020 at 100 MHz |

All in `tests/examples/test_ring_stub.py`. The same rules at full size, an FFT shared forward and
inverse by every channel, are in [os_filterbank](../os_filterbank/index.md).

## Run it

```bash
python -m pytest tests/examples/test_ring_stub.py -m "not xsi"                 # pysim and codegen
python -m examples.ring_stub.ring_stub_build                                   # the composite through compare
python -m examples.ring_stub.ring_stub_build --through post_compare            # Post alone, at RTL
python -m pytest tests/examples/test_ring_stub.py -m xsi
```
