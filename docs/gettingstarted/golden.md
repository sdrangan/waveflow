---
title: The golden
parent: Get started
grand_parent: Waveflow
nav_order: 5
summary: "Step 5 of the Get started conversation: the golden model, in floating point and then bit-exact fixed point. The researcher replaced the agent's metric (channel NMSE) with the one a receiver feels, the SNDR loss of an MMSE equalizer (target under 0.25 dB); on ray-traced channels the first answer's Gaussian kernel regression lost 0.4 to 2.3 dB, and after the researcher pointed to their teaching material the estimator became a profile-aware Wiener filter (0.13 to 0.30 dB). The hardware stays one FIR with a host-loaded table; the fixed point costs 0.001 dB."
---

# The golden

The **golden** is the design's arithmetic in plain Python, with no notion of time: first in floating point,
to choose the algorithm, then bit-exact in the hardware's fixed point, to check the formats. Every later
step is checked against it. This step is where the conversation mattered most.

## The prompt, and the metric

> **You:** What's next?

The agent built the floating-point golden, the first answer's least squares and Gaussian kernel
regression, and judged it by the **channel NMSE**, the usual error between the estimate and the true
channel.

> **You:** For this step, I think a better metric than channel NMSE is the SNDR, the signal to noise and
> distortion ratio, with the distortion being from the channel error. [...] Then you can see the loss in
> SNDR. Typical commercial estimators try to keep that to < 0.25 dB. It is more operational than NMSE since
> it ties to the concrete performance.

The full message gave the formulas: equalize with the true channel and with the estimate, compute the
effective SNR of each, and take the difference.

## What came back: the algorithm fails its target

The agent rewrote the measure, here for an **MMSE equalizer combining the 4 antennas**:
`SNDR = rho² / (1 − rho²)` with `rho² = |E[x̂* x]|² / (E|x|² E|x̂|²)`, over the data resource elements. The
**SNDR loss** is the SNDR with the true channel minus the SNDR with the estimate.

On the ray-traced channels, the Gaussian kernel regression, even with its best width picked for each case,
lost **0.4 to 0.7 dB in the street canyon and 1.2 to 2.3 dB in Munich**: real, symmetric weights cannot
follow a channel whose delay profile is long and lopsided.

> **You:** Hmm... That loss seems high. Let me show you the results I use in teaching. [a link to a
> lecture on channel estimation, and its MATLAB demos]

The agent read the slides and demos and came back with options, among them an interpolator that knows each
user's delay profile.

> **You:** Profile-aware Wiener

## The estimator that came out

- **A profile-aware Wiener filter.** The host estimates each user's power-delay profile from that user's
  earlier pilots (an inverse FFT of the pilots, the noise floor removed) and solves the LMMSE filter over
  the 65 nearest pilots.
- **The hardware is unchanged in kind**: one FIR with a table the host loads. The taps are now complex.
  Away from the band edges a row depends only on whether the subcarrier is odd or even, so the table is
  130 rows, not 3,276.
- **It meets the target**: 0.13 to 0.18 dB in the canyon and 0.21 to 0.30 dB in Munich, from 0 to 20 dB
  SNR. Above that the loss grows: estimation noise, not the receiver's noise, caps the SNDR.

![SNDR loss against SNR for linear interpolation, Gaussian kernel regression, the profile-aware Wiener filter and the genie bound](../examples/chest_kr/sndr_loss.png)

## Then the fixed point

With the algorithm chosen, the agent went on to the bit-exact golden. It computes the same in the hardware's arithmetic: least squares by adds and subtracts,
every product and the 65-tap sum at full precision, one rounding at the end. Its
cost against floating point: **0.001 dB**, against a target of 0.01. The formats are in a table at the top
of [`golden.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/golden.py); the curves
are made by [`curves.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/curves.py).

## What to notice

- **The researcher brought the algorithm; the agent brought the hardware.** The metric and the estimator
  came from your field. No skill would have produced them, and none should: this is the knowledge you bring.
  The agent made it cheap to act on, rebuilding the golden and its curves in minutes, and kept the hardware
  the same shape.
- **Choose the metric before the algorithm.** NMSE ranked the estimators; only the SNDR loss said whether
  any of them was good enough.
- **Floating point chooses, fixed point checks.** The algorithm was settled in floating point; the fixed
  point only had to prove it costs nearly nothing.
- **The brief records it.** Its open question on the kernel's width was struck through: neither fixed nor
  adapted, a Wiener table per user.

**Next:** [a timed model](pysim.md).
