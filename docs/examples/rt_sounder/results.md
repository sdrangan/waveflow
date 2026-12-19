---
title: The sounder's results
parent: A channel sounder in a ray-traced street
nav_order: 8
---

# Results

Every number the example quotes, with where it comes from. The numbers in prose on these pages are
rebuilt from their sources by `tests/docs/test_documented_numbers.py`; the tap table is the example's own
output, run by `tests/docs/test_doc_snippets.py`.

## The channel

| | value | source |
|---|---|---|
| the scene | `simple_street_canyon` at 3.5 GHz, the transmitter 20 m up, the receiver 72.6 m away | `SPEC`, the committed channel file |
| the paths | five; four arrive within 13.2 ns, the fifth at 355.0 ns | `test_the_channel_has_a_cluster_and_a_distant_echo` |
| the taps compared | lags 23 to 37, and 43 and 44 | `test_the_sounder_recovers_the_ray_traced_taps` |

## The sounder, pysim

| | value | source |
|---|---|---|
| the buffers | 512 words of memory at each end, 1024 complex samples | `DEPTH`, `NSAMP` |
| the load | answered once, `SHOT_LOADED`, and played round and round | `test_the_load_is_answered_and_played` |
| the loop | nothing dropped at either edge, in the channel or at the receiver | `test_the_loop_ran_clean` |
| taps recovered | every tap within 30 dB of the strongest, at its own lag, within 0.5 dB | `test_the_sounder_recovers_the_ray_traced_taps` |
| the strongest tap's level | −10 dBFS at the ADC | `test_the_strongest_tap_sits_at_the_target_level` |
| the loop's latency | 384 samples; no other latency within a block either way passes | `test_only_the_declared_latency_passes_ac7` |
| the interpolator's error, taps above the window | 0.125 dB at `filt_len` 256; 1.49 dB at the default 64 | `test_documented_numbers.py` |

## What is open

- **No system run at RTL.** Each shot buffer is gated at RTL in its own example at Vitis / Vivado
  2025.1; the sounder as a whole is planned for the lab machine ([RTL](rtl.md)).
- **No calibration page.** The example has no kernel of its own: its timing is the converter model's
  grid and a declared latency.
- **No timeline.** A pysim timeline of the run (the converter grids, the playout and the windows) is
  not drawn yet.
- **One antenna each end, a static street.** The channel file holds every antenna pair and each path's
  Doppler, but this example sounds a single pair of a scene that does not move.
