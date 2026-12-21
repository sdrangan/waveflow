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

## 5. The streaming detector on time-frequency scenes

`streaming.py`, 2026-12-20. The candidate reference algorithm, causal and in floating point, on 20 ms
[time-frequency scenes](workload.md#emitters-in-time-and-frequency-for-continuous-monitoring) (2,400
frames of 256 bins):

1. per frame and bin, the snapshot projected off the directions already tracked there, its power on 80
   coarse beams (a grid in direction cosines), normalized so the noise has mean 1;
2. a dyadic pyramid in time -- level `j` the mean over the last `2^j` frames (`j` = 0 to 6), evaluated
   every `2^j` frames -- over aligned blocks of 4 and 16 bins, each cell tested by the one-sided GLRT of
   Kim, Rasteh, Rangan and Choi against a Gamma tail union-bounded over the cells (`P_FA` 10^-3 a frame);
3. on a detection, the cell's complex samples from a ring buffer of 64 frames: a fine grid then five
   Newton steps on the direction, the power from the projected covariance, the band's edges by the
   interval GLRT at that direction; a new track, or an extension of one at the same direction; its
   direction projected out of those bins and the pyramid's history over them recomputed;
4. per track, an end test over as many frames as it took to find it (at least 8): the power at its
   direction with the other tracks projected out, against a quarter of its own.

The report at each frame is the tracks alive. This check predates the time-domain waveforms: its data
put each emitter's energy straight into its bins, flat, with no roll-off or leakage. Over five scenes (21 to 41 emitters each):

| seed | streaming detector `d1` | B1 over time, 8 / 32 frames (same frames) |
|---|---|---|
| 1 | 0.49 | 1.13 / 1.23 |
| 2 | 0.66 | 1.36 / 1.47 |
| 3 | 0.20 | 0.78 / 0.84 |
| 4 | 0.79 | 1.14 / 1.30 |
| 5 | 0.88 | 1.16 / 1.25 |

Detection delay (to the first track within 10 degrees of the strongest path and on its band), by the
emitter's array SNR per frame over its band (per-element INR + 10 log10(16 x bins)), 153 emitters:

| band SNR | emitters | found | delay p50 / p90 / max (frames) |
|---|---|---|---|
| under 10 dB | 5 | 80% | 12 / 206 / 288 |
| 10 to 20 dB | 16 | 100% | 0 / 40 / 259 |
| 20 to 30 dB | 45 | 93% | 0 / 1 / 100 |
| over 30 dB | 87 | 100% | 0 / 0 / 0 |

It works: it finds 93 to 100% of the emitters above 10 dB, strong ones within the frame they start and weak
ones after the pyramid has integrated them, as designed; and it beats B1 run over time, which sits above
1 here (its fixed windows keep emitters after they end and spread them over their neighbours). But it is
far from the truth's 0, and the scenes vary a lot. What costs (seed 2, by bins): phantoms in empty bins
0.21, errors where emitters are 0.46, the largest single one an emitter near endfire (78 degrees) whose
steering vector nearly aliases one at -72 degrees in the same bins -- physics, not the algorithm. The
known weaknesses: tracks are dropped and reopened (41 to 274 tracks for 21 to 41 emitters), so the end
test needs hysteresis; a strong emitter's angle error leaves a residual that opens weak phantom tracks;
band edges come from one detection. The thresholds, windows and grids are first guesses, untuned.

## 6. The same detectors on time-domain waveforms

`streaming.py --data=flat,rect,hann`, 2026-12-20. Check 5's streaming detector (unchanged) and B1 over time,
on three 20 ms scenes of the current generator (emitters within +-60 degrees), the data made three ways: the
old flat synthesis (each emitter's energy straight into its bins, scaled by the nominal coverage), and the
time-domain waveforms of `tfscene.render` through a rectangular or a Hann window. Scored against the
nominal truth in every case; `d1` over three seeds (0 the truth, 1 reporting nothing):

| data | streaming detector | B1, 8 frames | B1, 32 frames |
|---|---|---|---|
| flat | 0.88 | 1.23 | 1.32 |
| time domain, Hann window | 2.04 | 1.42 | 1.51 |
| time domain, rectangular window | 4.98 | 3.95 | 4.05 |

Both detectors still find the emitters (82 to 100% above 10 dB of band SNR, strong ones in the frame they
start), but on realistic data **both report the leakage as emitters** and score worse than reporting nothing:
the energy a strong emitter spills into its neighbours' bins comes from its own direction, so it passes every
test, and each such bin reported at its measured power costs about `ln(1 + 16 INR)` against a nominal truth
of noise. With a rectangular window the spill reaches tens of bins; with Hann a few, plus the generating
filters' own skirts around the strongest emitters. On the flat data the streaming detector beats B1; on
realistic data it loses its lead, because its edge search grows bands into the spill.

What follows for the reference algorithm: a Hann (or better) window; nulling a track's direction over a guard
band wider than its own, so its spill cannot open new tracks; and edges estimated against the known spill --
the nominal band convolved with the window's response -- rather than by where the power falls to the noise.

## 7. Spatial separation with oracle directions, one frame at a time

`oracle_sep.py`, 2026-12-21. A different architecture: estimate a small set of path directions `A`, separate
each frame `Y` (16 x 256) into path coefficients `Z = G Y` with `G = (A^H A)^-1 A^H`, and read each
direction's spectrum from its row. Under noise alone `z_i ~ CN(0, (G G^H)_ii)`, so `x_i = |z_i|^2 / (G G^H)_ii`
is `Exp(1)`, and `Exp(1 + P_i / (G G^H)_ii)` with a path of per-element power `P_i`: exactly the model of
Ali's paper, per direction. Here the directions are the oracle's (the true paths), the data the time-domain
waveforms through a Hann window, one 20 ms scene, and the estimate the clipped subtraction
`max(|z_i|^2 - (G G^H)_ii, 0)` with **no averaging**: one frame, one bin.

| `A` | strong emitters (20 to 45 dB): mean estimate / true | weak emitters (1 to 13 dB) |
|---|---|---|
| every path active anywhere in the frame (12 to 14 directions) | 0.21 to 0.40 | 0.9 to 12 |
| per bin, only the emitters whose band (+-2 bins) covers it (0 to 5 directions) | 1.03 to 1.05 | 1.03 to 1.14 |

**`A` has to be per bin.** With one `A` for the whole band, 12 to 14 directions in a 16-element array make
`A^H A` nearly singular: the regularization shrinks the estimates of the strong emitters by 4 to 7 dB and the
noise swamps the weak ones. With only the directions present in each bin -- 0 to 5 here -- the estimates are
unbiased (a 140 kHz emitter, covering parts of two bins, reads 0.72). So `G` depends on frequency: piecewise
constant over the segments where the set of active directions is constant, which in practice has to be
estimated too (a first pass with every direction, the supports from it, a refit per segment).

One frame, one bin, the estimate scatters by +-10 dB around the truth -- a single exponential sample -- which
the averaging and the per-direction interval search are for.

![Oracle directions, A per bin: the clipped one-frame estimate of six emitters' power, against their nominal tiles](images/oracle_sep.png)

![The same with one A for the whole band](images/oracle_sep_wholeband.png)
