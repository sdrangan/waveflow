---
title: Workload
parent: A channel estimator for 5G NR uplink
nav_order: 2
summary: "Channels ray-traced once with NVIDIA Sionna RT at 3.5 GHz and committed: a street canyon (RMS delay spreads 5-56 ns) and central Munich (39-234 ns, echoes to 2.5 us), a 4-element base station and 8 users at street level; synthetic exponential profiles at 30, 100 and 300 ns for sweeps; SNR from -5 to 30 dB. Every scenario is seeded; four named ones drive pysim and RTL: test, stream, bad_table (another user's table, fatal) and calib."
---

# Workload

## Scenarios

A scenario is fixed by its seed, its channel (a ray-traced environment, or a synthetic delay spread),
its SNR and its number of slots: the symbols sent, the channel, what each antenna received
(`workload.make_scenario`). The golden, pysim and the RTL run on the same ones, so their outputs can be
compared word for word. The hardware runs four, named in
[`chest.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest.py) (`SCENARIOS`):

| scenario | environment | SNR | slots | tests |
|---|---|---|---|---|
| `test` | street canyon | 20 dB | 2 | the estimate, word for word |
| `stream` | Munich | 10 dB | 4, back to back | throughput and latency, slot after slot; the timeline |
| `bad_table` | street canyon | 20 dB | 3, the last with another user's table | the error path: `BAD_TABLE`, then stop |
| `calib` | street canyon | 20 dB | 3, the last with another user's table | each stage's timing, fitted alone at RTL |

Slot `i` is user `i mod 8` of the environment's channel file. The golden's curves sweep the SNR from -5
to 30 dB in 5 dB steps, on both scenes and on the synthetic channels.

## Where the data comes from

**Ray-traced, with [NVIDIA Sionna RT](../rt_sounder/index.md)** (`rt_channels.py`): two of Sionna's
scenes at 3.5 GHz. A base station with a 4-element array (half a wavelength apart) sits above the roofs
near the middle; 8 users are dropped at random (seeded) at street level, under open sky, 30 to 250 m
away. Reflections to depth 4 and edge diffraction; the receiver synchronized to each user's first path,
its power controlled.

| scene | Sionna scene | cell | RMS delay spread across the users |
|---|---|---|---|
| street canyon | `simple_street_canyon` | small | 5-56 ns |
| Munich | `munich` | macro | 39-234 ns, echoes to 2.5 us |

The two bracket an easy and a hard channel for an interpolator. They are traced once and committed under
`examples/chest_kr/data/` as channel files (`waveflow.rfenv.PathSet`: every path's amplitude, delay and
Doppler for each antenna pair), so everything after needs only numpy. Retrace them with
`python -m examples.chest_kr.rt_channels` (needs `pip install -e ".[sionna]"`);
`test_retracing_the_environments_gives_the_committed_channel_files` checks the retrace reproduces them.

**Synthetic**, for what the traces do not cover: 24 paths with an exponential power-delay profile at a
set RMS delay spread (30, 100, 300 ns), independent Rayleigh per antenna.

**Traffic**: a continuous uplink, every slot a full allocation -- the worst case for throughput.

## What a scenario exercises

- `test` and `stream` check the estimate and the timing; `stream` runs four slots with no gap, so a stage
  that falls behind shows as a latency that grows each slot.
- `bad_table` is the error case, in the workload from the start: the host loads the last slot with
  another user's table. The estimator answers the slot with `Resp` and `BAD_TABLE`, sends no estimate, and
  stops ([Interfaces](interfaces.md)). Fatal, so it is the last slot.
- `calib` is what each stage's timed phases are fitted on ([Calibration](calibration.md)): three slots,
  the last a `BAD_TABLE`, so its spans are fitted too.

The tests: [`test_chest_kr_workload.py`](https://github.com/sdrangan/waveflow/blob/main/tests/examples/test_chest_kr_workload.py)
(the numerology, the seeding, the noise at its SNR, the committed channel files).
