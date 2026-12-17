---
title: The workload
parent: Get started
grand_parent: Waveflow
nav_order: 4
summary: "Step 4 of the Get started conversation: the test signals every later step runs on. Asked for realistic channels, the agent traced two of NVIDIA Sionna RT's scenes (a street canyon and central Munich) at 3.5 GHz for a 4-antenna base station and 8 users, committed the channel files so nothing else needs Sionna, and made seeded scenarios that the golden, the timed model and the RTL all reuse."
---

# The workload

## The prompt

> **You:** Can we generate a few environments in Sionna? NVIDIA is a collaborator, and Sionna is the way the
> whole community is moving.

The next step was the workload, the test signals; this asked for them on ray-traced channels.

## What came back

- **Two scenes traced with [NVIDIA Sionna RT](../examples/rt_sounder/index.md)** at 3.5 GHz: a base station
  with a 4-element array and 8 users at street level. A **street canyon**, with RMS delay spreads of 5 to
  56 ns, and **central Munich**, 39 to 234 ns with echoes out to 2.5 µs. The two bracket an easy and a hard
  channel for an interpolator.
- **Traced once and committed** as channel files (every path's amplitude, delay and Doppler for each
  antenna pair). Everything after this step needs only numpy; retracing needs the optional Sionna extra.
- **Seeded scenarios.** A scenario is fixed by `(seed, environment, SNR, slots)`: the transmitted symbols,
  the received samples on each antenna, the noise. The golden, the timed model and the RTL all run on the
  same scenarios, so their results can be compared word for word. Three are named: `test` (two canyon
  slots), `stream` (four Munich slots, back to back) and `bad_table` (a slot loaded with another user's
  table, to check the error path).

The code: [`workload.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/workload.py) and
[`rt_channels.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/rt_channels.py).

## What to notice

- **One workload for every step.** If the golden were judged on one set of channels and the hardware tested
  on another, a mismatch would mean nothing. Here the RTL, at the end, is checked word for word against
  pysim on these same scenarios.
- **An error case from the start.** `bad_table` is in the workload, not added later: the design has to say
  what it does when the host loads the wrong table (it reports `BAD_TABLE` and stops).
- **Realistic channels change conclusions.** On the next page, the interpolator that looked fine on paper
  loses too much in Munich's long echoes.

**Next:** [the golden](golden.md).
