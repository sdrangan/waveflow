---
title: The correlator's workload
parent: An FFT correlator from library FFTs
nav_order: 2
---

# Workload

## Scenarios

`scenario(kind)` in `examples/fft_corr/fft_corr.py` returns a scenario's commands, each a list of frame
pairs. Every scenario has its own seed, so every later step -- the golden, pysim, the RTL, the
calibration -- runs on the same data.

| scenario | seed | commands | what it tests |
|---|---|---|---|
| `test` | 1 | a lagged copy; two noise pairs; a loud pair; three pairs, the lagged copy in the middle | the correlation, the multiply's saturation, commands of 1 to 3 frames |
| `long` | 4 | twelve noise pairs in one command, then a lagged copy | more frames than the chain holds: the tag link at its steady state |
| `early` | 3 | one pair; two pairs whose burst ends half-way through the second frame; one pair | `TLAST_EARLY`: the padded frame, and nothing answered after it |
| `bad_n` | 2 | one pair; `n = 0`; one pair | `BAD_N`: a `Resp` with no data, and nothing answered after it |
| `stream` | 5 | eight one-pair commands back to back, noise and a lagged copy alternating | what a command costs between commands |
| `calib` | 6 | commands of 1, 2, 1, 3 and 1 frames, then `n = 0` | each stage's timed phases, fitted alone ([Calibration](calibration.md)) |

## Where the data comes from

The data is generated, not recorded: `signal(rng, amp)` draws `L` complex samples, each component uniform
in `±amp` (0.25 by default) on the input format's grid. A **lagged copy** is `y = np.roll(x, 37)`, so its
correlation peaks at index `L - 37`; a **noise** pair is two independent draws; the **loud** pair is drawn
at 1.9 a component, so its products saturate the multiply on purpose ([Golden](golden.md#the-scale)).
Nothing is committed: each run regenerates the scenarios from their seeds.

## What a scenario exercises

- **The correlation.** Every lagged copy must peak at its lag, and every frame must match the golden bit
  for bit.
- **The two errors.** `bad_n` and `early` put an error between two good commands. The command after it
  must never be answered: each stage stops on the error ([Interfaces](interfaces.md#errors)).
- **The rate.** `long` streams twelve frames in one command; `stream` streams eight commands. Together
  they show the cost of a frame (256 cycles) and of a command boundary (8 cycles more).

The tests (`tests/examples/test_fft_corr.py`) compare every output word with the golden and **count the
bursts** on both outputs: a stage that hangs after an error would otherwise look like a run that ended.
