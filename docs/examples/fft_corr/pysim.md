---
title: The correlator in pysim
parent: An FFT correlator from library FFTs
nav_order: 6
---

# pysim

All of it is in `examples/fft_corr/fft_corr.py`: the [messages](interfaces.md), the
[golden](golden.md), the [scenarios](workload.md), the three stages and the composite
([Architecture](architecture.md)).

## The modules

Each stage is a `FreeRunMod` with a `run_iter` (one firing a message) and its own `workload` and
`golden`, so each is tested alone before the composite:

| stage | one firing |
|---|---|
| `CorrRx` | a command: `CorrCmd`, then per frame its `NW = 256` words split into `x` and `y`, then the frame's tag; an error stops it |
| `ConjMult` | a frame of each spectrum in, a frame of `zhat` out (`hls_stateless = True`: no state) |
| `CorrTx` | a tag: `Resp` on the first frame, the frame's `z`, the `Status` after the last; an error stops it |

pysim's unit is a burst, not a cycle, so a stage's firing is not its HLS body's loop: `CorrTx` gathers a
command's frames and writes them as the one burst the RTL's TLAST closes, while its HLS body forwards
each word as it comes.

Each is tested alone against its own golden (`test_each_stage_alone_matches_its_golden`, every scenario).

## The system

`FftCorr` is the six children and their links. Its FFTs run either as one process each
(`pysim="flat"`, fast) or with every one of their tasks (`"tasks"`). The test runs every scenario and
compares both outputs with `expected(cmds)` word for word, counting the bursts
(`test_the_correlator_matches_the_golden`).

## Timing

Each stage's cycles come from timed phases declared in `__post_init__` and waited on in `run_iter`,
fitted in the stage's own harness at RTL; the FFTs' latencies come from the platform. The phases and the
fit are on [Calibration](calibration.md): the composite assembled from them lands within 0.14% of its
RTL, and streams one-frame commands at the RTL's interval, one every 264 cycles
(`test_pysim_streams_commands_at_the_rtl_interval`).

A run's activity, every channel a lane, is drawn from the RTL on [RTL](rtl.md#the-activity-of-a-run).
