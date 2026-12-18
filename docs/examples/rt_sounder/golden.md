---
title: The sounder's golden
parent: A channel sounder in a ray-traced street
nav_order: 3
---

# Golden

## Sionna's taps

The reference is not the list of paths but the taps they make at the converter's rate:
`channel_taps(paths, ...)` samples every path with an exact sinc at its delay and gain
(`waveflow.rfenv.taps`). That is what an ideal converter pair would see, and what the sounder's
estimate is compared with.

## The window

`compare_taps` compares every tap within 30 dB of the strongest, at its lag, in dB relative to Sionna's
strongest tap, and also reports the strongest tap the sounder finds outside that set. The pass is
every tap within 0.5 dB, the strongest at the same lag, and nothing at a lag outside the set rising
above the window by more than the same 0.5 dB (`test_channel_mode_recovers_the_ray_traced_taps`).

## The interpolator

A path between two samples spreads into sinc sidelobes, so this channel has taps 30 dB down well away
from its paths. `RtChannel` realizes each delay with a Kaiser-windowed sinc, and the window attenuates
exactly those far sidelobes. So the interpolator's length is chosen by the error it leaves in the
window that is compared: with the default 64 taps, the taps above the window differ from Sionna's
exact sinc by up to 1.49 dB, more than the bound; with 256, by 0.125 dB. The price is the longer
delay, `filt_len` / 2 = 128 samples, in the loop's latency
([architecture](architecture.md#the-latency-budget)).
