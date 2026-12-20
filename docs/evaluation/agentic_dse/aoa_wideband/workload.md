---
title: The workload
parent: Wideband AoA detection study
grand_parent: Agentic design-space exploration
nav_order: 2
summary: "The data. The first scene is the site study's Denver pool: 6,422 positions ray-traced by Sionna RT, every path kept, but nearly line of sight from the 40 m mast (95% with line of sight, 85% a single path, delay spread under 1 ns at the 90th percentile) -- the easy end. Emitters per scene: a Poisson number, each at a pool position, over a log-uniform band at a uniform start, with a transmit power uniform over 5 to 30 dBm spread over its band. Splits by position, later by scene. A rich-multipath scene is next."
---

# The workload

## The first scene: Denver

The first scene is the one the [site study](../../../examples/aoa_detect/site_study.md) uses: a site in the
Denver scene, three sectors on a 40 m mast, traced once with NVIDIA Sionna RT by
`examples/aoa_detect/rt_pool.py` into `examples/aoa_detect/data/denver_pool.npz`. The trace placed 9,000
candidate positions on a 10 m grid, 100 m to 2 km from the mast and 1.5 m above the ground, 3,000 per sector;
6,422 are heard by some sector and kept. For each position and sector the pool stores **every path the
solver found** -- its amplitude (the sector's element pattern included), delay and direction of arrival. The
solver ran with a maximum depth of 3, specular reflection and transmission, no diffraction and no diffuse
scattering.

**Denver is nearly line of sight.** From the home sector:

| | |
|---|---|
| positions with line of sight | 95% |
| positions with exactly one path | 85% |
| positions with three or more paths | 91 of 6,422 |
| strongest path's share of the power, 10th percentile | 96% |
| delay spread, median / 90th percentile | 0 / under 1 ns |

So each Denver emitter is close to one frequency-flat direction: the easy end of the workloads, where
detection and angle precision matter and multipath does not. No conclusion of the study will rest on it
alone.

Two effects of the geometry the scoring has to allow for:

- **Front and back.** Some positions reach a sector from behind. A planar array cannot tell a direction from
  its mirror in the array's plane, so it sees them at the mirrored azimuth; the truth is built from the
  steering vectors and so agrees with what the array sees.
- **Endfire.** Near +-90 degrees of azimuth a half-wavelength array cannot tell the two sides apart.

## Emitters

Per scene and sector (the checks' defaults; to be fixed with the bench):

- the number of emitters is **Poisson**, mean 3 (1 and 6 also checked);
- each sits at a position drawn from those with a path to the sector;
- its band is an interval of bins, of width **log-uniform** from 4 bins to the whole band, at a uniform start;
  bands may overlap;
- its transmit power is **uniform over 5 to 30 dBm**, spread evenly over its band, so a narrow emitter is
  stronger per bin than a wide one of the same power;
- the noise is the pool's (`rt_pool.NOISE_DBM` over the band), one unit per element and bin.

With these, about 43% of bins hold an emitter, and the per-element INR per bin has a median of -0.7 dB and a
90th percentile of 26 dB ([check 1](checks.md#1-nulling-capacity)).

## Emitters in time and frequency (for continuous monitoring)

For a receiver that monitors continuously, the scene has a time axis too. `studies/aoa_wideband/tfscene.py`
draws it with the time-frequency model of the TRACER spectrum-sensing project (`RandTFSource` in
`sdrangan/tracerspecsense`): emitters arrive at a fixed rate at uniform times; each has a bandwidth
log-uniform over a range and a uniform position in the band; its number of degrees of freedom `M` is
exponential and its duration is `T = M / B`, so narrow emitters last longer. In place of that project's
random SNR and angle, each emitter sits at a pool position with a transmit power, so its path loss, paths
and INR come from the trace. Emitters are kept whose strongest path arrives within +-60 degrees, the
sector's own coverage (beyond it, near endfire, the 4 x 4 array aliases).

**The waveforms are made in the time domain** (`render`), as TRACER's `TimeFreqSource` makes them: complex
Gaussian noise at `fs / 2^n` with `n = floor(log2(fs / B))`, gated to the emitter's interval; a Remez
low-pass to its digital bandwidth; `n` stages of up-sampling by two through one Remez half-band filter (40
taps, transition 0.04, TRACER's defaults); a shift to its center. However narrow an emitter, this costs
about one sample of work per output sample. Gating at the low rate gives bursts natural ramps, and the
filters give bands a roll-off. Each frame of 256 samples then goes through the receiver's FFT, rectangular
or Hann window, so a strong emitter leaks into its neighbours' bins, and the array and the paths are applied
per bin (`X[k, f] = sum_e S_e[k, f] u_e(f) + noise`, exact while the paths' delays are far below a frame).

**The truth is nominal**: each emitter's designed band `[fc - B/2, fc + B/2]` and interval `[t0, t1]`, flat,
with the fraction of each bin and frame it covers. The data keep the roll-off and the leakage; a monitor has
to see past them, and reporting leakage around a strong emitter as occupied spectrum is scored as a phantom.
The window is the receiver's choice -- part of the design, not of the workload.

Defaults (`SceneConfig`; to be fixed with the bench): 50 ms scenes of 256-bin frames (8.3 us each), 1,500
arrivals a second, nominal bandwidth from 120 kHz to half the band, mean `M` of 5,000, transmit power
uniform over 5 to 30 dBm. One scene (seed 1): 75 emitters, about 10 active at once, 23% of the time-frequency
tiles occupied, median duration 2.1 ms, median bandwidth 1.6 MHz, per-element INR from -7 dB (10th
percentile) to 36 dB (90th).

![A 50 ms scene with a rectangular window: the received power, and each emitter's nominal band and interval](images/tfscene_rect.png)

![The same scene with a Hann window](images/tfscene_hann.png)

*One scene (seed 1), rendered with a rectangular window (top) and a Hann window (bottom): left, the power
per element and bin, noise at 0 dB; right, each emitter's nominal band and interval coloured by the azimuth
of its strongest path as the array sees it, fainter when weaker. The rectangular window's leakage spreads
strong narrow emitters across the band; the Hann window confines it to a few bins.*

`studies/aoa_wideband/checks/tfscene_check.py` checks the waveforms against their nominal parameters: noise
renders at 1.00 per bin and element with either window; inside the band, the power matches the nominal INR
within 0.1 dB (1.7 dB low for a 150 kHz emitter, which covers only fractions of two bins); a burst's power
per frame follows the fraction of the frame it covers; and the leakage of a 30 dB emitter, 5 bins outside
its band, is 4 to 10 dB above the noise with a rectangular window against -14 to -26 dB with Hann.

![One 30 dB emitter, three bandwidths: rendered power per bin with each window, against the nominal band](images/tfscene_check.png)

## Splits

Training and validation scenes are drawn from one set of positions; the held-out test scenes from positions
neither arm sees, so a design cannot memorize the emitters. Once there is a second scene, the test also
holds out a scene. The held-out positions and seeds are kept outside this repository.

## Next scenes

A scene with rich multipath comes next: a denser urban or indoor scene, or Denver traced again with
diffraction, diffuse scattering and a greater depth. It is where pooling across frequency to separate paths
matters, and where the trade between pooling wide (to separate paths) and narrow (to keep band edges) is real.
