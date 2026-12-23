---
title: Workload
parent: Interference covariance by Newtonized OMP
nav_order: 2
summary: "The job stream: a 100 MHz NR uplink carrier (122.88 Msps, 30 kHz, 273 RBs, 0.5 ms slots); 30 interfering UEs of 3 neighbouring cells at ray-traced positions, their power set by uplink power control to their own cell; schedulers filling random loads with contiguous allocations that persist; a job per unused 4-RB subband of our cell, its sample covariance over 672 snapshots and its exact truth. Two scenes -- Denver, near line of sight, and Munich, rich multipath -- with more to come. Statistics: 7 to 37 jobs a slot, 0 to 3 directions a job (more in Munich)."
---
# Workload

## The setting

| | |
|---|---|
| carrier | 100 MHz NR uplink: 122.88 Msps, 30 kHz subcarriers, 273 resource blocks (RBs) of 12 subcarriers |
| slot | 14 symbols, 0.5 ms |
| array | one sector of a three-sector site: 4 x 4 elements, half-wavelength spacing |
| job | an aligned subband of 4 RBs that our cell left wholly unused in a slot: 48 subcarriers x 14 symbols, L = 672 snapshots |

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
cell's used RBs (grey) and its jobs, the unused 4-RB subbands (blue).*

## The scenes

Each scene is a ray-traced pool of positions (`examples.aoa_detect.rt_pool`'s format), and more scenes may be
added: a pool file and an entry in `workload.POOLS`.

| | Denver | Munich |
|---|---|---|
| source | `examples/aoa_detect/data/denver_pool.npz` | `examples/cov_nomp/data/munich_pool.npz` |
| site | 40 m, positions 100 m to 2 km | 40 m at the scene's origin, positions 50 to 500 m, buildings to 97 m |
| solver | depth 3, specular reflection and transmission | depth 5, specular reflection, refraction, edge diffraction |
| from the home sector: line of sight | 95% | 10% |
| paths a position, median | 1 | 5 (the 24 strongest kept) |
| delay spread, median / 90th percentile | 0 / 20 ns | 272 / 784 ns |

The Munich pool is Sionna RT's Munich scene, traced by `python -m examples.cov_nomp.munich_pool` (1,200
candidates, 433 kept, about 6 minutes on 2 CPU threads; Sionna RT 2.2).

## What the jobs hold

200 slots of each scene, seed 1 (`python -m examples.cov_nomp.figures`):

| | Denver | Munich |
|---|---|---|
| jobs | 3,783 | 3,783 |
| jobs a slot: median, 10th-90th percentile, max | 16, 7-37, 44 | 16, 7-37, 44 |
| interferers a job, 0 / 1 / 2 / 3 / 4 | 10 / 34 / 38 / 17 / 1% | the same |
| rank of `Q - I` (eigenvalues above 0.1), 0 / 1 / 2 / 3 / 4 / 5 | 10 / 34 / 40 / 15 / 0.7 / 0% | 11 / 28 / 34 / 20 / 6.2 / 0.6% |

The schedulers are the same in both scenes, so the jobs and their interferers are too; what the scene changes
is how many directions each interferer brings.

![Jobs per slot, and the rank of each job's interference covariance, per scene](images/workload_stats.png)

## Regenerating it

`examples/cov_nomp/workload.py`: `NrConfig` holds every parameter above (cells, UEs, the INR range, loads,
allocation lengths, persistence, the subband size, the scene); `generate(cfg, n_slots, seed)` returns the UEs,
the slots and the jobs, each job its slot, subband, `R`, `Q` and interferers. Everything is seeded.
