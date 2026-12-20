---
title: The problem
parent: Wideband AoA detection study
grand_parent: Agentic design-space exploration
nav_order: 1
summary: "A sector's 4 x 4 array measures a blank frame (interference only). Per frequency bin the receiver reports the emitters it hears, each a direction and a per-element power, as intervals of bins. The truth is the large-scale spatial covariance Q(f) = I + sum over the active paths of P a a^H: the small-scale phases averaged out, so it depends only on powers, path losses and angles and changes only at band edges. The score rebuilds Qhat from the report and sums over bins the log-eigenvalue distances of Q^-1 Qhat (sum |ln lambda| and sum ln^2 lambda), normalized so 0 is exact and 1 is reporting nothing. Why not nulling capacity, GOSPA or the Gaussian KL."
---

# The problem

## The measurement

One sector of a three-sector site receives with a **4 x 4 array** (16 elements, half-wavelength spacing) at
3.5 GHz over 30.72 MHz, split by an FFT into `n_fft` bins (256 in the checks; open). The receiver measures a
**blank frame**: no scheduled user transmits, so what it hears is interference and noise. The frame gives
**one snapshot per bin**, `x_f`, a 16-element vector; time is left out for now (one frame, no tracking).

Emitters are on or off over the frame. Each occupies a band of bins, an interval `[f1, f2)`, and reaches the
array over one or more ray-traced paths. Per bin, all of an emitter's paths carry the same symbol `s_f`:

    x_f = sum over emitters k active at f of  s_{k,f} u_k(f)  +  n_f,
    u_k(f) = sum over paths p of k of  alpha_p a(theta_p) exp(-j 2 pi f tau_p),

with `a(theta)` the array's steering vector for a direction `theta = (azimuth, elevation)`, and noise of unit
power per element. So per bin an emitter contributes a single (rank-1) vector, even with several paths; its
paths separate only across bins, where their phases rotate.

## What the receiver reports

The report is **parametric**: a list of entries `(f1, f2, azimuth, elevation, p)` -- an interval of bins, a
direction and a power `p` per element relative to the noise. An emitter may be reported as one entry or as
several (one per path, or split in frequency); nothing in the score depends on the grouping. The report
format is part of the [bench](bench.md).

Requiring parameters, rather than any estimate of a covariance, keeps this a detection and estimation
problem: a receiver that could report an arbitrary matrix would be scored on covariance estimation, which a
loaded sample covariance already does well (see why not nulling, below).

## The truth: the large-scale spatial covariance

Per bin, the truth is

    Q(f) = I + sum over emitters k active at f, over paths p of k, of  P_p a(theta_p) a(theta_p)^H,

with `P_p` the path's power per element relative to the noise. It is the covariance with the small-scale
phases averaged out: it depends only on transmit powers, path losses and angles, it is **piecewise constant
in frequency** (it changes only where an emitter's band starts or ends), and its rank is the number of
distinct directions present -- the emitters, in line of sight; their paths, under multipath.

To estimate it a receiver has to pool bins where it is constant **and** where the path phases have rotated,
over a bandwidth of about `1 / delta_tau` for paths `delta_tau` apart. When the delay spread is small no
receiver can separate the paths. That limits every design alike and is part of the problem. Paths closer in
angle than the array resolves (its beam is about 25 to 30 degrees wide) cannot be separated either.

## The score

The report is turned into `Qhat(f) = I + sum p a(theta) a(theta)^H` over the entries covering `f`, and
compared with `Q(f)` through the eigenvalues `lambda_i` of `Q(f)^-1 Qhat(f)`:

    d1(f) = sum_i |ln lambda_i|          d2(f) = sum_i ln^2 lambda_i

`d2` is the squared affine-invariant (Fisher-Rao) distance between covariance matrices; `d1` is its L1
counterpart and reads as a total error in dB (times 10 / ln 10). Both are summed over the bins and normalized
by the score of reporting nothing (`Qhat = I`), so **0 is the truth's own parameters and 1 is an empty
report**. Both are reported; which leads is open.

What they do:

- **A miss and a phantom cost the same**: an emitter of INR `p` missed, or reported where there is none,
  costs `ln(1 + p)` in `d1` (its square in `d2`).
- **Errors count in dB**: a 3 dB power error costs about the same at 10 dB as at 40 dB. An angle error costs
  according to the energy it leaks relative to the noise, which grows with the logarithm of the INR, so on a
  strong emitter a degree matters.
- **Weak components weigh little**, smoothly: missing a path at INR 0.1 costs 0.095 in `d1`, 0.009 in `d2`.
  No detection threshold is built into the score.
- **Invariant** to a change of basis of the array and to the noise scale.

## Why not the alternatives

- **Nulling capacity.** The study first scored a whitening matrix `G` by the capacity of desired users it
  might serve, averaged over the sector. With 16 elements and a few interferers an extra null costs almost
  nothing, so over-estimating is free; a fixed-window sample covariance comes close to the oracle and the
  best design is regular -- Gram matrices and an inverse per bin ([check 1](checks.md#1-nulling-capacity)).
- **GOSPA per bin**, on angles. It needs a detection threshold and a rule for which emitters count, it does
  not see power errors, and with the costs tried "report nothing" scored as well as real detectors
  ([check 2](checks.md#2-gospa-per-bin)).
- **The Gaussian KL**, `tr(Qhat^-1 Q) - log det(Qhat^-1 Q) - N`. A miss costs about the INR itself, so the
  strongest emitters dominate and every detector scores near 0 against an empty report; and a miss costs far
  more than a phantom ([check 3](checks.md#3-covariance-reconstruction-per-resource-block)).

## Open

- `n_fft` (256 or 512).
- Whether the noise level is known to the receiver or must be measured.
- A cap on the INR in the score, so that extreme emitters do not dominate `d2`.
- Which of `d1`, `d2` is the primary score.
- Time: several frames, emitters arriving and leaving, tracking.
