# Plan: the emitter detector's workload from a ray-traced scene (Sionna RT)

**Status: step 2 BUILT, 2026-11-29** (`claude/tender-dijkstra-vg12rz`); the accuracy phase on it (step
3 of the handoff) is next. The user's direction: the study's submitted dataset comes from Sionna RT
rather than the synthetic geometric model, and the DSE benchmark's workload is chosen on it, not tuned
on the synthetic one.

## Why

The timing workload (`examples/aoa_detect/workload.py`, mode `geometric`) places emitters by a
free-space model: a plane wave per emitter, path loss from distance, an element pattern. A ray-traced
scene gives each emitter its multipath: delays, reflections and blockage, and a direction of arrival that
is not always the line of sight. It is what a reviewer from the wireless side will expect, and Waveflow
has the machinery (`waveflow/rfenv/`, `docs/guide/rf/rfenv/`, `examples/rt_sounder/`).

## The scene as it landed

`examples/data/denver/` (`c73941fc`, from the user's laptop agent): `denver.xml` and 2,573 meshes,
`scenario.py` (the 10 m coverage grid, `make_drop(seed, grid)`, `trace_drop`, `load_drop`: a
three-sector site 40 m above the grid point nearest the origin, UEs 100 m to 2 km out, outside
buildings, one tr38901 element traced per sector with each path's `k_rx` kept) and `channel.py` (any
`n x n` array applied from `k_rx`, the frequency response on an OFDM band). The aoa workload reuses the
grid, the placement rule and the one-element trace; it needs its own time-domain application.

Shared helpers added to `scenario.py` for it (the drops are unchanged, `test_denver_data.py` passes):
`bs_position(grid)` and `sector_points(grid, gnb, yaw)` (factored out of `make_drop`), and
`trace_links(spec)` (factored out of `trace_snapshot`), which also returns a per-path `los` flag from
Sionna's `Paths.interactions` and orders paths of equal delay by direction, so a retrace is
bit-identical (Sionna permuted two equal-delay paths between runs).

## The design, as built

1. **The receiver.** Sector 0 of the Denver site (yaw 0): one tr38901 element (8 dBi) at the site's
   base station, 40 m up, facing boresight and **tilted down 6°** (Sionna orientation `(0, +6°, 0)`;
   the traced gain matches `array.element_gain_db(phi, eps, 6°)` plus the UE's 1.76 dBi dipole to
   0.02 dB). The 4 × 4 URA (half-wavelength, its plane vertical, as the geometric model's) is applied
   from each path's `k_rx`, with the golden's own `array.steering`. Sionna's `k_rx` points towards
   where the path arrives from.
2. **The pool** (`examples/aoa_detect/rt_pool.py`). 3,000 candidates drawn without replacement from
   `sector_points` (seed 1), 1.5 m above the ground, each a transmitter with the drops' V dipole
   pointed at the base station; the drops' solver (depth 3, specular reflection and transmission, no
   diffraction or diffuse reflection, deterministic); 30 scenes of 100 transmitters. Kept, in draw
   order: the first 2,000 with a path above the noise floor at 30 dBm (per-element SNR above 0 dB).
   Committed: `examples/aoa_detect/data/denver_pool.npz` (110 kB) and `.json` (counts, one spec hash
   per batch, versions). The trace takes 39 to 52 s on 4 CPU threads (Sionna RT 2.2.0, Mitsuba 3.9.1,
   Dr.Jit 1.5.0, numpy 2.5.3). `python -m examples.aoa_detect.rt_pool` retraces it.
3. **The traffic process stays ours.** `WorkloadConfig(mode="rt")`, its pool named by `cfg.pool`. Each
   new emitter draws a position uniformly and a transmit power uniform in `pt_dbm` (5 to 30 dBm);
   `accuracy_workload(mode="rt")` draws the per-element SNR uniform in [−20, 30] dB instead
   (`rt_power="snr"`). Static emitters (no Doppler).
4. **The samples.** Per emitter, `rt_pool.EmitterSignal`: the path delays relative to its first path
   applied by `waveflow.rfenv.apply.ChannelApplier` (windowed sinc, a `PathSet` with one channel per
   path), then the steering vectors and the path coefficients; the applier is primed with the
   emitter's own signal, so it is in steady state from its first block. This equals the applier on the
   full 16-channel `PathSet` to 1e-10 (a gate).
5. **The per-element SNR** in the truth log: transmit power plus `Pool.element_gain_db(n_h, n_v, fs)`
   (the mean received power per element, from the applier's own kernels: paths within a sample add
   coherently) less the noise. It differs from the paths' power sum by −13.5 to +4.4 dB at the 1st and
   99th percentiles (median 0).
6. **The truth.** The line of sight's direction from the geometry when the position has a
   line-of-sight path (a valid path with no interaction); else the strongest path's direction of
   arrival. `Emitter.los` and `Emitter.pool_index` record which. Scoring is unchanged.

## What the pool measures

All on the pool above, Sionna RT 2.2.0 on the CPU.

- **Line of sight: 91.9% of the pool** (1,838 of 2,000). Of the 2,357 candidates with any path, 88.2%
  (2,078); of all 3,000 candidates, 69.3%: 643 (21%) have no path at all and 95 only paths below the
  floor. The user's description of the site, rural and mostly line of sight, holds for the positions
  an emitter can be heard from. The Denver README calls the area urban; buildings cover 2.7% of the
  coverage grid within 2 km (2.9% in sector 0), and the terrain in the sector spans 7 to 43 m (5th to
  95th percentile) against the site's 13.8 m, so blockage is terrain as much as buildings.
- **Without a line of sight** (162): 101 are reached only through a structure (with transmission off
  in the solver they have no path), and the strongest path of 90% is within 2.9° of the geometric
  direction (the largest 19°).
- **Multipath is light**: one path for 59% of positions, two for 28%, three for 10%, up to six. Of the
  line-of-sight positions, 57% have nothing else; the rest have a median K-factor of 2.7 dB (10th
  percentile −0.7 dB). RMS delay spread 0 / 19 / 205 ns at the median, 90th and 99th percentiles (a
  sample is 33 ns); the longest path is 5.8 µs after the first.
- **The emitters are stronger than the geometric model's**: per-element SNR −4.6 / 12.2 / 28.3 dB at
  the 5th, 50th and 95th percentiles, against −13.1 / 1.0 / 15.5 dB; 12% below 0 dB against 46%. The
  site reaches 2 km, not 5, and the array is 40 m up, not 25.
- **Elevation**: −6.1 / −1.7 / −0.5° (5th / 50th / 95th); 14 positions (0.7%) are below the golden's
  grid, which spans −15° to 0°.

## Gates

`tests/examples/test_aoa_rt_workload.py`: 11 fast, 2 `sionna` (`WANT_SIONNA_GATES` 22 → 24). All pass.

| Gate | What | Marker |
|---|---|---|
| The pool | traced deterministically: the first batch retraced gives the committed spec hash and paths bit for bit | `sionna` |
| The signal | an emitter alone in an empty scene is the geometric model: one line-of-sight path, its direction the geometry's, its gain FSPL + `element_gain_db` + 1.76 dBi to 0.02 dB | `sionna` |
| The file | the pool's counts, line-of-sight fraction and paths match its metadata; every position in the sector with a path above the floor; paths sorted, the line of sight first at the geometric delay | fast |
| The truth | line-of-sight directions from the geometry (and equal to the path's `k_rx`); the strongest path's without | fast |
| The samples | one path is the plane wave `g a(theta) s` exactly; paths then array equal the applier on the full array; the measured power per element is the logged SNR, with one path and with coherent paths | fast |
| The mode | `Workload(mode="rt")` fixed by its seed, its truth log from the pool; idle channels noise only; the accuracy twin's SNR uniform | fast |
| The golden | detects emitters of the rt workload at the accuracy `param.md` states, or the change is recorded | next (step 3) |

## Then, in order

1. **The accuracy phase on the rt workload** (the handoff's step 3): the golden's formats and
   thresholds (`param.md`) checked against float, by the same procedure, on `accuracy_workload(mode=
   "rt")`. Multipath and the stronger emitters may move the detection threshold or the format
   margins; if so, it is recorded and the golden updated.
2. **The DSE workload, chosen on the rt workload** (step 4): `scan.py`'s rule on
   `timing_workload(mode="rt")`, written into the pre-registration before any scored run. Then the v4
   sweeps, the replay and the agents.

## Open (the user's)

- **The transmit power range.** The rt workload keeps the geometric model's 5 to 30 dBm, which on the
  Denver site makes emitters about 11 dB stronger and leaves fewer near the detection limit. Keep it,
  or set the range from the site (for example so the SNR spread matches)? Either is fixed before any
  arm runs, by a rule that does not look at pysim or RTL results.
- **The elevation grid.** 0.7% of positions lie below the golden's −15° (emitters within about 100 m).
  Widen the grid, or leave them as the near-field edge? A `param.md` decision, for step 3.
- Moving emitters (Doppler) and the pool's size (2,000) remain as before.
