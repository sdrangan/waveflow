---
title: Workload
parent: Interference covariance by Newtonized OMP
nav_order: 2
summary: "The job stream: a 100 MHz NR uplink carrier (122.88 Msps, 30 kHz, 273 RBs, 0.5 ms slots); 30 interfering UEs of 3 neighbouring cells at ray-traced positions, their power set by uplink power control to their own cell; schedulers filling random loads with contiguous allocations that persist; a job per unused RB of our cell, its sample covariance over 168 snapshots and its exact truth. Two scenes -- Denver, near line of sight, and Munich, rich multipath -- with more to come. Statistics: 65 to 167 jobs a slot, 0 to 3 directions a job (more in Munich)."
---
# Workload

## The setting

| | |
|---|---|
| carrier | 100 MHz NR uplink: 122.88 Msps, 30 kHz subcarriers, 273 resource blocks (RBs) of 12 subcarriers |
| slot | 14 symbols, 0.5 ms |
| array | one sector of a three-sector site: 4 x 4 elements, half-wavelength spacing |
| job | an RB that our cell left unused in a slot: 12 subcarriers x 14 symbols, L = 168 snapshots |

**The interferers** are uplink UEs of 3 neighbouring cells, 10 each, at positions drawn from a ray-traced
scene's pool among those whose strongest path reaches our sector within +-60 degrees. Each keeps every path
the trace found -- amplitude, delay and direction. Uplink power control sets a UE's power for its own cell,
which is nearer to it than we are, so at our array its per-element interference-to-noise ratio per subcarrier
is the power control's target, 10 dB, less how much farther from us it is, drawn once per UE uniformly over
0 to 20 dB: -10 to +10 dB.

**The schedulers.** Each slot, each neighbouring cell draws a load (30 to 90% of the RBs) and fills it with
contiguous allocations, 4 to 64 RBs long (log-uniform), one to each of a random choice of its UEs; an
allocation is kept into the next slot with probability 0.7, so interference lasts several slots. Our own cell
draws its load the same way, and what it leaves unused are the jobs.

**The signal.** Neighbouring cells are synchronized, as TDD networks are, and their UEs arrive within the
cyclic prefix, so on each subcarrier `f` and symbol, `y = sum_e x_e u_e(f) + n`: unit-power symbols `x_e` of
the interferers on `f`, each one's array response `u_e(f) = sum_p alpha_p a(theta_p) exp(-j 2 pi f tau_p)`
over its paths, and unit noise. A job's input is its sample covariance `R`; its truth, exact here, is

    Q = I + (1/L) sum over its symbols, subcarriers f and the interferers e on f of u_e(f) u_e(f)^H.

A multipath interferer's paths are coherent on each subcarrier and rotate against each other across the
subband, so `Q` has rank above 1 for it when its delay spread is large enough.

![40 slots: the neighbouring cells' allocations, and our cell's used RBs and jobs](images/workload_grid.png)

*40 slots of the schedulers (seed 1): left, the neighbouring cells' allocations, a colour per cell; right, our
cell's used RBs (grey) and its jobs, the unused RBs (blue).*

## The scenes

Each scene is a ray-traced pool of positions (`examples.aoa_detect.rt_pool`'s format), and more scenes may be
added: a pool file and an entry in `workload.POOLS`.

| | Denver | Munich |
|---|---|---|
| source | `examples/aoa_detect/data/denver_pool.npz` | `examples/cov_nomp/bench/data/munich_pool.npz` |
| site | 40 m, positions 100 m to 2 km | 40 m at the scene's origin, positions 50 to 500 m, buildings to 97 m |
| solver | depth 3, specular reflection and transmission | depth 5, specular reflection, refraction, edge diffraction |
| from the home sector: line of sight | 95% | 10% |
| paths a position, median | 1 | 5 (the 24 strongest kept) |
| delay spread, median / 90th percentile | 0 / 20 ns | 272 / 784 ns |

The Munich pool is Sionna RT's Munich scene, traced by `python -m examples.cov_nomp.bench.munich_pool` (1,200
candidates, 433 kept, about 6 minutes on 2 CPU threads; Sionna RT 2.2).

## Persistent interferers

The neighbour UEs change with their schedulers, slot by slot. Real uplink interference usually has a steadier
part too: another gNB's downlink landing in our uplink (dynamic TDD, a misaligned operator, atmospheric
ducting), or another system on a mast. It is elevated, fixed, often line of sight between masts, and lasts
hundreds of slots. Without it the interference has no part that past slots predict, and an estimate kept for
later slots is worth little. `NrConfig(n_persist=...)` adds such interferers; there are none by default.

| | value |
|---|---|
| positions | masts 25 m up, traced to our site: Denver 300 m to 2 km (all line of sight, 1 path); Munich 150 to 700 m (98% line of sight, 4 paths at the median) -- `python -m examples.cov_nomp.bench.tower_pool --scene=...`, under a minute each |
| band | a fixed contiguous range of RBs each, its length uniform over 48 to 273 |
| on and off | a two-state Markov chain: on 400 slots, off 200 at the mean |
| power | per-element INR per subcarrier uniform over -5 to 15 dB, plus a slow drift while on: 2 dB standard deviation, correlation time 200 slots |

They draw from their own random stream, so adding them leaves the neighbour UEs, the schedules and the noise
as they were. With three of them on Denver (1,000 slots, seed 1), 51% of jobs see one, and the rank of
`Q - I` reaches 4 in 5.9% of jobs, more than `K_max` = 3 covers.

What the past and the neighbours predict, with three persistent interferers (Denver, 60 slots;
`python -m examples.cov_nomp.checks.residual --persist=3 --group=4 [--ue_persist=0.95]`). Each RB is scored
against a model fitted elsewhere -- the pooled `R` of its 4-RB group in the same slot, or its own fit a median
of 2 slots before -- and the worst-scoring 30% are re-estimated; `d1` over the empty report's:

| neighbour allocations kept a slot | re-estimate every RB | pooled, then the worst 30% | the old model, then the worst 30% | the old model alone |
|---|---|---|---|---|
| 70% | 0.094 | 0.090 | 0.183 | 0.349 |
| 95% | 0.107 | 0.105 | 0.111 | 0.176 |

Pooling over neighbouring RBs and re-estimating the third that score worst matches re-estimating every RB,
with about 55% of the estimates; with steady neighbours an old model does nearly as well.

## What the jobs hold

200 slots of each scene, seed 1 (`python -m examples.cov_nomp.figures`):

| | Denver | Munich |
|---|---|---|
| jobs | 21,121 | 21,121 |
| jobs a slot: median, 10th-90th percentile, max | 94, 65-167, 189 | 94, 65-167, 189 |
| interferers a job, 0 / 1 / 2 / 3 / 4 | 18.5 / 39.6 / 32.6 / 9.3 / 0% | the same |
| rank of `Q - I` (eigenvalues above 0.1), 0 / 1 / 2 / 3 / 4 / 5 | 18.5 / 40.2 / 33.3 / 8.0 / 0 / 0% | 18.9 / 36.8 / 32.3 / 10.6 / 1.4 / 0.1% |

The schedulers are the same in both scenes, so the jobs and their interferers are too; what the scene changes
is how many directions each interferer brings.

![Jobs per slot, and the rank of each job's interference covariance, per scene](images/workload_stats.png)

## Regenerating it

`examples/cov_nomp/bench/workload.py`: `NrConfig` holds every parameter above (cells, UEs, the INR range, loads,
allocation lengths, persistence, the subband size, the scene, the persistent interferers); `generate(cfg, n_slots, seed)` returns the UEs,
the slots and the jobs, each job its slot, subband, `R`, `Q` and interferers. Everything is seeded.
