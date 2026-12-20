---
title: Floating-point checks
parent: Wideband AoA detection study
grand_parent: Agentic design-space exploration
nav_order: 5
summary: "Four floating-point checks on Denver that chose the problem and the metric. 1: scoring a nulling matrix by capacity, suppression is worth about a quarter of the capacity on interfered bins, but a pooled sample covariance recovers 70 to 85% of it with one to four snapshots -- too forgiving. 2: per-bin GOSPA on detected angles shows a real gap but rewards reporting nothing. 3: scoring the covariance rebuilt from the report, the Gaussian KL is dominated by strong emitters; the log-eigenvalue distances separate designs. 4: against the large-scale covariance, B1 scores 0.55, B2 (true intervals) 0.40, and angle precision dominates what is left. Each with its script."
---

# Floating-point checks

Four checks on the Denver pool, run 2026-12-19 and 2026-12-20, that led to the
[problem](problem.md) as stated. Each is a script in `studies/aoa_wideband/checks/`, run with
`python studies/aoa_wideband/checks/<script>.py <mean emitters>`. They are small: one sector, 256 bins, 20 to
60 scenes, thresholds and windows chosen on the same scenes. They are evidence for choosing a problem, not
results.

The emitters are those of the [workload](workload.md#emitters) throughout.

## 1. Nulling capacity

`feasibility.py`. The receiver commits a whitening matrix `G` per bin from the blank frame, before any user
is scheduled, and is scored by the capacity `log2(1 + min(gamma, 25 dB))` of a desired user averaged over
the sector (azimuth over 120 degrees, elevation -13 to -0.5 degrees, per-element SNR uniform over -15 to
20 dB, on a fixed grid), against the oracle `G = Q^-1`. Regret on the bins that hold interference (oracle
4.51 b/s/Hz):

| `G` | regret (b/s/Hz) |
|---|---|
| `I` (no suppression) | 1.23 |
| sample covariance, 1 snapshot, pooled over +-32 bins, loaded | 0.34 |
| the same, 4 snapshots | 0.18 |
| the same, 16 snapshots (+-8 bins) | 0.09 |
| the same, 64 snapshots | 0.05 |

Suppression is worth about a quarter of the capacity, but the metric forgives: with 16 elements and a few
interferers an extra null costs little and a weak interferer missed costs little, so a fixed-window estimate
recovers most of it, and the best design is regular. Dropped.

## 2. GOSPA per bin

`detection.py`. The receiver reports directions per bin; per bin the truth is the set of active emitters at
their strongest path's direction; GOSPA (cutoff 10 degrees) on the angular distance, with emitters of
band-integrated SNR between 5 and 15 dB, or beyond +-70 degrees of azimuth, "don't care". Per-bin GOSPA
(lower is better):

| mean emitters | report nothing | best simple detector | genie (bands known) |
|---|---|---|---|
| 1 | 1.10 | 0.78 (miss 12%) | 0.55 (miss 1%) |
| 3 | 2.03 | 1.98 (miss 31%) | 2.14 (miss 9%) |
| 6 | 4.83 | 4.96 (miss 44%) | 5.74 (miss 20%) |

A real gap in misses, but "report nothing" ties or wins as the load grows, and the score depends on choices
-- the prices of a miss and a false alarm, the don't-care rule -- that are hard to make well. Splitting an
emitter in frequency costs nothing per bin, which is kept.

## 3. Covariance reconstruction per resource block

`covscore.py`. The report rebuilt as `Qhat = I + sum p a a^H`, compared with the per-bin covariance averaged
over 16-bin blocks; normalized so 0 is exact and 1 is reporting nothing, mean 3 emitters:

| reported | `d2` | `d1` | KL |
|---|---|---|---|
| true strongest-path angles and powers | 0.02 | 0.04 | 0.001 |
| best simple detector (grid) | 0.26 | 0.66 | 0.001 |
| genie (bands known, grid) | 0.32 | 0.66 | 0.004 |

The KL is unusable (a miss costs about the INR, so the strongest emitters dominate); the log-eigenvalue
distances separate designs and "report nothing" can no longer win. The truth here still depended on the
averaging block, which check 4 removes.

## 4. The large-scale covariance and the baselines

`largescale.py`. The truth as in the [problem](problem.md#the-truth-the-large-scale-spatial-covariance), the
baselines as on the [bench](bench.md#the-baselines), 40 scenes, best threshold per row (`d1` / `d2`):

| mean emitters | B1 (best w = 2) | B2 (true intervals) |
|---|---|---|
| 1 | 0.56 / 0.26 | 0.47 / 0.18 |
| 3 | 0.55 / 0.25 | 0.40 / 0.16 |
| 6 | 0.65 / 0.33 | 0.55 / 0.25 |

Where B2's error comes from (mean 3, 20 scenes, `d1`): the true directions with powers fitted from the pooled
covariance score 0.07; the true powers with the directions rounded to the 2 degree grid, 0.25. **Angle
precision dominates**: a degree's error on a strong emitter leaks well above the noise. The room above B1 is
in finding the intervals (0.55 to 0.40 at three emitters) and above all in refining angles off the grid
(0.40 toward 0.07) -- work that depends on how many directions are found and how strong they are.

On Denver pooling wider than +-2 bins hurts B1: the bands blur and there is almost no multipath to separate.
A multipath scene should change that.
