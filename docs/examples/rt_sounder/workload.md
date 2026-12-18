---
title: The sounder's workload
parent: A channel sounder in a ray-traced street
nav_order: 2
---

# Workload

## The street

Sionna RT's `simple_street_canyon` at 3.5 GHz, with the transmitter 20 m up over an open cross
street and the receiver at street level in the canyon, 72.6 m away (`SPEC` in
`examples/rt_sounder/rt_sounder.py`). The trace finds five paths:

| path | delay | gain |
|---|---|---|
| line of sight | 242.1 ns | −80.5 dB |
| | 244.9 ns | −97.7 dB |
| | 252.6 ns | −83.8 dB |
| | 255.3 ns | −99.9 dB |
| | 355.0 ns | −105.2 dB |

Four paths arrive within 13.2 ns, so at 122.88 MSa/s they blur into a cluster of taps over lags 23
to 37; the fifth is a separate echo at lags 43 and 44. A sounder has to resolve both
(`test_the_channel_has_a_cluster_and_a_distant_echo`).

## Where the data comes from

`rt_sounder_build.py` traced the scene into the committed `examples/rt_sounder/data/street_canyon.npz`
and `.json`: a `PathSet`, every path's amplitude, delay and Doppler for the antenna pair. Nothing else
in the example needs Sionna; `channel()` loads the file and checks it still describes `SPEC`
(`test_the_committed_channel_belongs_to_the_scene`).

```bash
python -m examples.rt_sounder.rt_sounder_build    # needs pip install -e ".[sionna]"
```

The build skips the trace while the file still describes the scene and the installed tracer. On another
version of sionna-rt, Mitsuba or Dr.Jit it traces again and rewrites the committed file, which then
shows as a change to review.

## The signals

- **Channel mode.** The DAC plays a Zadoff-Chu sequence of length 1021 at half full scale, period after
  period (`zc_words`, written as a stream bundle by `write_scenario`). `gain_db` puts the strongest tap
  at −10 dBFS at the ADC; noise is off.
- **Source mode.** `RtSignalSource` puts what the receiver hears onto the ADC edge: the same sequence
  sent at 30 dBm, through the channel, with a 7 dB noise figure, and the strongest tap at −10 dBFS. It
  runs at the RF loopback's I/Q geometry, 128 MSa/s, 8 blocks of 256 samples, so its rendered bundle
  can be replayed through that design's RTL. The noise is drawn from the source node's name, so both
  backends name the testbench the same.
