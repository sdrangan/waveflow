---
title: The sounder's results
parent: A channel sounder in a ray-traced street
nav_order: 7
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
| the taps compared | lags 23 to 37, and 43 and 44 | `test_channel_mode_recovers_the_ray_traced_taps` |

## Channel mode, pysim

| | value | source |
|---|---|---|
| taps recovered | every tap within 30 dB of the strongest, at its own lag, within 0.5 dB | `test_channel_mode_recovers_the_ray_traced_taps` |
| the strongest tap's level | −10 dBFS at the ADC | `test_channel_mode_the_strongest_tap_sits_at_the_target_level` |
| the loop's latency | 384 samples; no other latency within a block either way passes | `test_channel_mode_only_the_declared_latency_passes_ac7` |
| the interpolator's error, taps above the window | 0.125 dB at `filt_len` 256; 1.49 dB at the default 64 | `test_documented_numbers.py` |

## Source mode

| | value | source |
|---|---|---|
| the signal | sent at 30 dBm, a 7 dB noise figure, the strongest tap at −10 dBFS | `RtSourceTB` |
| pysim | the DAC plays the ADC-quantized source bit for bit, behind the declared startup | `test_source_mode_the_capture_is_the_quantized_source_shifted_by_the_declared_latency` |
| RTL | every word that reaches the sink is the quantized source's, in order; drops 169 of the 1024 words, in 9 gaps, and 6 data blocks reach the sink, among 31 grid periods | xsim, the RF loopback's RTL; `test_source_mode_replays_through_the_rtl_word_for_word` |

The tool version of the RTL replay is not recorded on its gate; it is the RF loopback's RTL, built by
`rf_dut_build`.

## What is open

- **No calibration and no interfaces page.** The example has no kernel of its own: its timing is the
  converter model's grid and a declared latency, and its edges are on [Architecture](architecture.md).
- **No timeline.** A pysim timeline of channel mode (the converter grids and the channel's blocks) is
  not drawn yet.
- **Channel mode runs in pysim only.** At RTL a channel is a replayed bundle, as in source mode.
- **One antenna each end, a static street.** The channel file holds every antenna pair and each path's
  Doppler, but this example sounds a single pair of a scene that does not move.
