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
and INR come from the trace. Times and bands snap to the receiver's frames and bins.

Defaults (`SceneConfig`; to be fixed with the bench): 50 ms scenes of 256-bin frames (8.3 us each), 1,500
arrivals a second, bandwidth from one bin (120 kHz) to half the band, mean `M` of 5,000, transmit power
uniform over 5 to 30 dBm. Over three seeds: 61 to 75 emitters a scene, 9 to 11 active at once on average,
20 to 21% of the time-frequency tiles occupied, median duration 2 to 3 ms, median bandwidth 1.4 to
1.8 MHz, per-element INR from about -10 dB (10th percentile) to 30 to 35 dB (90th).

![A 50 ms scene: per-element INR in each time-frequency tile, and each emitter coloured by its azimuth](images/tfscene.png)

*One scene (seed 1): left, the interference power per tile; right, each emitter as a rectangle coloured by
the azimuth of its strongest path as the array sees it, fainter when weaker.*

## Splits

Training and validation scenes are drawn from one set of positions; the held-out test scenes from positions
neither arm sees, so a design cannot memorize the emitters. Once there is a second scene, the test also
holds out a scene. The held-out positions and seeds are kept outside this repository.

## Next scenes

A scene with rich multipath comes next: a denser urban or indoor scene, or Denver traced again with
diffraction, diffuse scattering and a greater depth. It is where pooling across frequency to separate paths
matters, and where the trade between pooling wide (to separate paths) and narrow (to keep band edges) is real.
