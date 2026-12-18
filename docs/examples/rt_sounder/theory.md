---
title: The sounder's theory
parent: A channel sounder in a ray-traced street
nav_order: 1
---

# Theory

## Sounding a channel

A channel sounder sends a known sequence `s` and records what arrives, `r = h ⊛ s` plus noise. If `s`
is periodic, one period of `r`, read once the channel has filled, is the **circular** convolution of
`h` with a period of `s`, and dividing their spectra recovers the channel's response:

$$
\hat h = \mathrm{IFFT}\!\left(\frac{\mathrm{FFT}(r_{\text{period}})}{\mathrm{FFT}(s_{\text{period}})}\right).
$$

A **Zadoff-Chu** sequence makes the division safe: its spectrum has constant magnitude, so no bin is
divided by something small, and noise is not amplified anywhere.

## Why the latency must be declared

The deconvolution reads `r` against the period of `s` that produced it. Read against the wrong period,
or a sample early or late, every tap lands at the wrong lag. So the comparison with the ray-traced
channel is only a check if the loop's latency is known in advance, not fitted to make the taps line up.
Here it is declared, from the converter model and the channel's interpolator, and the test asserts that
no other latency within a block either way passes ([pysim](pysim.md#the-latency)).

## What a tap is

A path arrives at a delay that is not a whole number of samples. Sampled, it spreads over neighbouring
lags as a sinc, so a cluster of paths a few nanoseconds apart becomes a cluster of taps, and each path
leaves sidelobes on lags far from it. The reference the sounder is compared with is therefore not the
list of paths but the **taps**: the paths sampled at the converter's rate by an exact sinc
([golden](golden.md)).

## The parameters

| parameter | value | from |
|---|---|---|
| sample rate | 122.88 MSa/s | `SAMP_RATE` |
| converter block | one block of 256 samples | `BLKSIZE` |
| the sequence | a Zadoff-Chu sequence of length 1021 at half full scale | `ZC`, `ZC_AMPLITUDE` |
| level at the ADC | the strongest tap at −10 dBFS at the ADC | `TARGET_DBFS`, `gain_for_target` |
| taps compared | every tap within 30 dB of the strongest | `TAP_WINDOW_DB` |
| the interpolator | `filt_len` 256, a delay of `filt_len` / 2 = 128 samples | `FILT_LEN` |

All are constants in `examples/rt_sounder/rt_sounder.py`.

## Assumptions

- The street is static: one trace, no Doppler between the paths that matters over the sounding.
- Noise is off in channel mode, so the comparison measures the model, not an estimator's noise floor.
- One transmitter and one receiver, one antenna each.
