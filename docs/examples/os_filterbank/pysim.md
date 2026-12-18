---
title: The filter bank in pysim
parent: One FFT shared by every channel
nav_order: 6
---

# pysim

All of it is in `examples/os_filterbank/os_filterbank.py`: the [messages](interfaces.md), the
[golden](golden.md), the [scenarios](workload.md), the three stages and the bank
([Architecture](architecture.md)). Tests in `tests/examples/test_os_filterbank.py`.

## The modules

Each stage is a `FreeRunMod` with its own workload and golden, tested alone before the bank, both with its
ports at the boundary and behind internal FIFOs as in the bank
(`test_each_stage_alone_matches_the_golden`, on `test` and `calib`):

| stage | one firing |
|---|---|
| `OsFront` | a job: its `Job`, then per block a credit, the 12 new words, the frame (`Tag`, the 4 kept words, the 12 new) |
| `OsPre` | a frame: the arbiter's index, the frame's tag and words; the direction to the FFT, the tag to `post`, the words to the FFT |
| `OsPost` | the filters once; then a frame from the FFT with its tag: pass 0 multiplied and fed back, pass 1 answered with a `Resp`, a `Status` after a job's last block, a credit |

`front` is a module per channel: `ch` is a template argument of its body, so each channel's front has its
own top and its own calibration record.

## The bank

`OsFilterBank` is the three fronts, the arbiter, `pre`, the FFT, `post` and the three demuxes, and their
links at the depths in `DEPTH`. On both scenarios every block is answered, every job's status is counted,
and every word equals the golden (`test_the_bank_matches_the_golden`).

## The deadlock witness

With the credit made ineffective (`CR = 100`) and the loop's links shortened, `post` blocks writing the
feedback while the arbiter is stuck pushing a new block into the FFT: a cycle of full FIFOs. The bank
answers only some of its jobs, and **the simulation still ends cleanly**: no error, no hang. The loop
check warns on the short link (`LoopDepthWarning`), and only the counts show the failure
(`test_without_the_credit_the_loop_deadlocks_and_the_run_still_returns`). That is why every test of the
bank asserts counts.

## Timing

The example's own stages are timed by their timed phases, each fitted alone at RTL
([Calibration](calibration.md)); the arbiter and the demuxes by the packaged platform's records; the FFT by
its library's. With all of them, each channel's last status lands within 3% (`test`) and 1% (`long`) of
the RTL's cycle (`test_pysim_timing_is_within_tolerance_of_the_rtl`, no vendor tools needed).

## A run

![The bank in pysim on the test scenario](images/timeline.svg)

The `test` scenario in calibrated pysim, a lane per link, as the data flows round the loop: the channels'
inputs, the frames into and out of the FFT, the feedback frames, the answers and the statuses. Every
block crosses the FFT twice; the feedback lane is the second pass going back in. The FFT's lanes have
gaps: it waits on `post` ([what binds the loop](rtl.md#what-binds-the-loop)). Zoom and hover on
[the interactive timeline](timeline.html), which has every link and every timed phase.
`python -m examples.os_filterbank.timeline` writes both.
