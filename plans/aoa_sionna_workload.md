# Plan: the emitter detector's workload from a ray-traced scene (Sionna RT)

**Status: BUILT in pysim, 2026-11-29** (`claude/tender-dijkstra-vg12rz`): the three-sector site at
`C = 12`, its pool, workload, metric and v4 space. At RTL: `plans/aoa_site_c12_rtl.md` (the lab). Next:
the accuracy phase on it (the handoff's step 3), and the benchmark's workload by `scan.py`'s rule
(step 4), whose pysim sweeps are running. The user's direction: the study's submitted dataset comes from
Sionna RT rather than the synthetic geometric model, and the DSE benchmark's workload is chosen on it,
not tuned on the synthetic one.

## Why

The timing workload (`examples/aoa_detect/workload.py`, mode `geometric`) places emitters by a
free-space model: a plane wave per emitter, path loss from distance, an element pattern. A ray-traced
scene gives each emitter its multipath: delays, reflections and blockage, and a direction of arrival that
is not always the line of sight. It is what a reviewer from the wireless side will expect, and Waveflow
has the machinery (`waveflow/rfenv/`, `docs/guide/rf/rfenv/`, `examples/rt_sounder/`).

## The user's decisions (2026-11-29)

1. **Three sectors, one emitter per frequency for all three.** The Denver site's three sectors (yaws
   0, 120, 240°) each watch the same frequency channels; at most one emitter is on a frequency at a time,
   anywhere on the site, and it reaches every sector it has a path to. Three sectors are what a wireless
   reader expects.
2. **`C = 12`**: three sectors of four frequency channels, stream `j = s * 4 + f`. The line rate is then
   1.47 sample words a cycle (12 x 256 words a 2,083-cycle block), more than the capture's one word a
   cycle, so **the capture takes two words a cycle** (option A of four considered: two words a cycle, a
   front end per sector, `C = 6`, or two sectors at `C = 8`), into banks of 2 x 512 or 4 x 256 bits.
   Hardware: `plans/aoa_site_c12_rtl.md`.
3. **The ring's `R` is 2, 4 or 8** (option 1; no ring in BRAM): at `C = 12` a 16-slot ring is 96 URAM and
   the part has 80.
4. **The metric** (below): detected when correct in any sector, with a tolerance of one grid cell; the
   per-sector (stream-level) loss reported beside.

## The scene as it landed

`examples/data/denver/` (`c73941fc`, from the user's laptop agent): `denver.xml` and 2,573 meshes,
`scenario.py` (the 10 m coverage grid, `make_drop(seed, grid)`, `trace_drop`, `load_drop`: a
three-sector site 40 m above the grid point nearest the origin, UEs 100 m to 2 km out, outside
buildings, one tr38901 element traced per sector with each path's `k_rx` kept) and `channel.py`. The aoa
workload reuses the grid, the placement rule and the one-element trace, and has its own time-domain
application. Shared helpers added to `scenario.py` (the drops unchanged): `bs_position`,
`sector_points` (the placement rule), and `trace_links` (any one-element `SceneSpec`, with a per-path
line-of-sight flag from `Paths.interactions`, paths of equal delay ordered by direction so a retrace is
bit-identical).

## The design, as built

1. **The receivers.** Each sector one tr38901 element (8 dBi) at the base station, 40 m up, facing its
   boresight, **tilted down 6°** (Sionna orientation `(yaw, +6°, 0)`; in an empty scene the gain is
   `array.element_gain_db(phi, eps, 6°)` plus the UE's 1.76 dBi dipole to 0.02 dB within ±60°, and to
   0.3 dB in the back lobes, where the model's tilt as a shift in elevation is approximate). The 4 × 4
   URA per sector, half-wavelength, its plane vertical, applied from each path's `k_rx` with the golden's
   `array.steering` in that sector's frame.
2. **The pool** (`examples/aoa_detect/rt_pool.py`). 3,000 candidates per sector drawn without
   replacement from `sector_points` (seed 1), 1.5 m above the ground, each a transmitter with the drops'
   V dipole pointed at the site; the drops' solver (depth 3, specular reflection and transmission, no
   diffraction or diffuse reflection, deterministic); 90 scenes of 100 transmitters and three receivers.
   Kept: **every** candidate with a path above the noise floor at 30 dBm in some sector, so a uniform
   draw from the pool is uniform over the ground an emitter can be heard from. Committed:
   `examples/aoa_detect/data/denver_pool.npz` (451 kB) and `.json`. 158 to 185 s on 4 CPU threads
   (Sionna RT 2.2.0, Mitsuba 3.9.1, Dr.Jit 1.5.0, numpy 2.5.3).
3. **The traffic process** (`WorkloadConfig(mode="rt", C=12, n_sect=3)`; `dse.oracle`'s `site`): the
   timing workload's on/off process, bursts and pulsing **per frequency channel** (four). A new emitter
   draws a position uniformly and a transmit power uniform in 5 to 30 dBm (`accuracy_workload(...)`:
   its best sector's per-element SNR uniform in [−20, 30] dB). Static emitters (no Doppler).
4. **The samples.** Per emitter and sector, `rt_pool.EmitterSignal`: each path's delay after the
   emitter's earliest path to any sector (one time reference for its three sectors) applied by
   `waveflow.rfenv.apply.ChannelApplier`, then the steering vectors and the path coefficients; **one
   waveform** reaches all its sectors. The applier is primed with the emitter's own signal, so it is in
   steady state from its first block. Equal to the applier on the full 16-channel `PathSet` to 1e-10.
5. **The per-element SNR** in a sector: transmit power plus `Pool.element_gain_db` (the mean received
   power per element, paths within a sample adding coherently) less the noise. `Emitter.snr_db` is the
   best sector's; `sector_snr_db` every sector's.
6. **The truth, per sector.** The line of sight's direction from the geometry in that sector's frame
   when it has a line-of-sight path (a valid path with no interaction); else its strongest path's
   direction of arrival; no truth (NaN) where it has no path. `Emitter.home` is the sector it was drawn
   in.

## The metric (`score.score_sectors`)

- **A correct detection**: an arrival decision in stream `(s, f)` while the emitter is on, whose grid
  cell is within **one cell** (3.75° in azimuth, 1.875° in elevation) of the cell of its truth in sector
  `s`'s frame, unclipped. A sector whose view the emitter lies more than a cell outside cannot detect it
  correctly: a side lobe at the grid's edge does not count.
- **Detected**: correct in at least one sector. The delay and the angular error are the first correct
  detection's (ties in a block go to the home sector). Further detections are neither credited nor
  penalized in the accuracy; their searches load the hardware, which the timing shows.
- **The loss** (the objective and the hard limit): of the emitters the fixed-point golden detects
  correctly in some sector, the fraction the system detects correctly in none.
- **The stream-level loss**, reported beside and the strictest timing-fidelity check: of the (emitter,
  sector) streams in which the golden made any arrival while the emitter was on, the fraction the system
  did not.
- **p99** stays over all arrival jobs, side lobes included.
- **False alarm**: an arrival in stream `(s, f)` while nothing is on frequency `f`; **early stop**: a
  departure there while its emitter is on.

Why not "every sector the golden detected" (the user's question): a side-lobe detection carries no
direction the application can use, and requiring it would weight emitters by how many sectors hear them
(70% of emitters are heard in two or more). With the angle check, only emitters within about a cell of a
sector boundary (about 5%) have a second chance, so "any sector" is close to "home sector".

## What the pool measures

All on the committed pool, Sionna RT 2.2.0 on the CPU.

- **Line of sight to the home sector: 94.9% of the pool** (6,093 of 6,422). Of the 6,525 candidates with a
  path, 93.4%; of all 9,000, 67.7%. **2,475 candidates (27.5%) have no path to any sector**: 752 in
  sector 0's wedge, 147 in sector 1's, 1,576 (53%) in sector 2's, which terrain blocks. The user's
  description of the site, mostly line of sight, holds for the positions an emitter can be heard from.
  The Denver README calls the area urban; buildings cover 2.7% of the coverage grid within 2 km, and the
  terrain in sector 0 spans 7 to 43 m against the site's 13.8 m, so blockage is terrain as much as
  buildings.
- **Sectors**: 6,417 positions have a path to all three sectors, 5 to one; 2 have none to their home
  sector. With the transmit power uniform in 5 to 30 dBm, an emitter is above the golden's 90%-detection
  SNR (−12.8 dB per element) in 2.14 sectors on average (one 30%, two 24%, three 45%).
- **Multipath is light**: to the home sector, one path for 85%, two for 13%, up to four; RMS delay spread
  0 / 0.3 / 197 ns at the median, 90th and 99th percentiles (a sample is 33 ns).
- **The emitters are stronger than the geometric model's**: the best sector's per-element SNR −2.4 /
  12.6 / 27.6 dB at the 5th, 50th and 95th percentiles, against −13.1 / 1.0 / 15.5 dB; 9% below 0 dB
  against 46%. The site reaches 2 km, not 5, and the array is 40 m up, not 25.
- **Elevation** to the home sector: −6.1 / −1.9 / −0.5° (5th / 50th / 95th); 44 positions (0.7%) below the
  golden's grid floor of −15°.

**The first runs** (pysim, uncalibrated at `C = 12`; 1,000 blocks of `site`, seed 1): the fixed-point
golden detects 459 of 466 emitters, every first correct detection in the home sector, median angular
error 1.08° (90th percentile 1.84°); 1.12 searches a block against v3's 0.81 at `C = 8`. With four 16 × 16
search units the DUT misses 14% of them on 500 blocks: the channel blind time of `results.md`, on 12
streams and one-block pulses. The load is chosen by `scan.py`'s rule (below), not by these runs.

## What pysim found that the golden does not show (2026-11-30)

The golden finds the site easy: it detects 98% of the emitters, first in their home sector, at a median
angular error near 1°. The hardware does not, and only the timed model shows why (all pysim, 1,000 to
2,000 blocks; `cache/v4/`):

1. **The first scan passed at no load** (`scan1_fed_kpulse4/`): the pulsing regime's `k_pulse = 4`
   pulsed every frequency at `C = 12`. Set to half the frequencies (2 of 4, as at `C = 8`).
2. **Still no load passed.** Every miss was a one-block pulse arriving while its home stream still had a
   search in flight for a block 4 to 6 blocks earlier; without pulsing the best designs lose nothing.
   A search takes about 1.25 blocks, and **each emitter starts about 2.1 searches**, one per sector that
   hears it, of which only the home sector's can give a correct angle.
3. **Sector gating** (the user's decision): an arrival counts only in the sectors within 3 dB of a
   frequency's strongest (`golden.sector_gate`, `gate_shift` 1). The golden's searches halve (1.03 to
   0.50 a block) with the same detections; on 48 sampled designs the median loss falls from 53% to 11%
   at full load (`gate_sample48.json`).
4. **What remains is a floor that the load scan cannot lower.** The best designs miss one-block pulses
   that come while their stream is busy (no late reads, no drops), and the scan scales how often pulsing
   episodes come, not how intense one is, so the fraction lost barely moves with the load.

So the benchmark's difficulty is a hardware one -- search latency against the pulse spacing, and the
search load the sectors multiply -- invisible in the untimed golden, and found by pysim. The user's
choice: keep the pulses, and restate the rule for `C = 12` (a loss target the pulse floor allows, and
resource levels for its ring sizes) from the full gated scan at 2,000 blocks (`scan --site --prefix
siteg --blocks 2000`), before any arm runs.

## The rule restated, and the load it chose (2026-11-30)

`scan.py`'s `RULE_V4`, fixed before the seeds 2 and 3 ran and before any arm: resource levels 0.5 /
0.65 / 0.8 (the block-RAM ring's sizes; the 30% level holds no design that meets the loss target),
loss at most **5%** (the user's target) averaged over trace seeds 1, 2, 3, at least 20 designs
qualifying at the lowest level and a front of at least 3 steps, on 2,000 blocks of the gated site
(`siteg`), the heaviest load that passes. `python -m examples.aoa_detect.dse.scan --v4` →
`cache/scan_v4.json` (pysim at the model of `claude/tender-dijkstra-vg12rz` before the lab's C = 12
refits; utilization by the block-RAM model; all 336 fitting designs at every load and seed):

| load | qualifying at 0.5 / 0.65 / 0.8 | best p99 at 0.5 / 0.65 (cycles) | front | lowest mean loss | designs ≤ 5% | passes |
|---|---|---|---|---|---|---|
| 1 | 0 / 23 / 35 | -- / 6,714 | 2 | 1.7% | 35 | no |
| 0.75 | 0 / 12 / 24 | -- / 6,763 | 2 | 3.0% | 24 | no |
| 0.5 | 0 / 14 / 26 | -- / 6,649 | 2 | 3.3% | 26 | no |
| 0.35 | 0 / 18 / 30 | -- / 6,617 | 2 | 2.7% | 30 | no |
| **0.25** | **24 / 144 / 216** | **6,374 / 4,526** | **3** | **0.6%** | **240** | **yes** |

**The chosen load is 0.25** (`siteg_load0.25`). Between 0.35 and 0.25 the benchmark changes regime: the
median design's loss falls from 10% to 3%, and the designs under 5% from 30 to 240. Above it the pulse
floor of the section above holds whatever the load. The pick is pysim's before the lab's C = 12 refits
(the capture's end of block, the controller's messages, the search unit by 1 to 42 cycles); after merging
them, one load is rerun at seed 1 to see whether anything moves (recorded below, the rule not changed).

**After the refits** (`lab/aoa-site-c12` Parts A and B merged, `950ba149`): `siteg_load0.25`, seed 1, all
336 designs re-simulated without the cache. The loss changes on 2 designs (at most 0.3 points); p99 by a
median 0.2%, at most 4.9%; the designs qualifying at seed 1 are the same 60 / 180 / 252 at 0.5 / 0.65 /
0.8, the best p99 6,373 → 6,388 and 4,700 → 4,715 cycles. The choice stands. (Part C's search-unit
refit, 1 to 42 cycles, merged since, `07ac20d0`, is smaller than these.)

## The trace length: the loss at 2,000 blocks is not settled (2026-11-30)

The handoff's step 4 sets the trace length and tail statistic from the bootstrap interval. On the chosen
load (`siteg_load0.25`) the ten best qualifying designs at 2,000 blocks were run at 5,000 and 10,000
blocks, seeds 1 to 3 (pysim with the lab's Part A and B refits; `cache/v4/pysim.siteg_load0.25.b{5000,10000}.jsonl`):

| design (all 2 x 512, 16 x 16) | util | mean loss 2k / 5k / 10k | mean p99 2k / 5k / 10k | p99 interval at 10k |
|---|---|---|---|---|
| 1 search, 1 check, R 4, n_cred 4 | 0.39 | 2.5 / 7.5 / 6.6% | 6,374 / 6,383 / 6,391 | ±0.8% |
| the same, catch-up | 0.39 | 1.6 / 4.6 / 4.0% | 6,450 / 7,256 / 7,299 | ±14% |
| 2 search, 1 check, R 2, n_cred 4 | 0.51 | 3.2 / 8.0 / 7.1% | 4,526 / 4,451 / 4,453 | ±3.0% |

(the other seven are copies of these with more check units or credits, to the same loss.)

- **The tail statistic settles**: p99 within about 3% at 5,000 blocks for all but one design (a two-mode
  tail: one search queued behind another, 6.4k against 8.4k cycles); p90 within 0.1% across seeds.
- **The loss does not settle at 2,000 blocks.** At load 0.25 a pulsing episode starts with
  `p_pulse_enter` = 1/800 a block and lasts about 20 blocks: a 2,000-block trace holds about 2.5 episodes,
  a 10,000-block one 12.5. The misses are mostly the episodes' pulses, so the 2,000-block loss is a few
  random events; on all three seeds it is about a third of the long traces'. The emitter rate itself is
  steady (165 to 195 golden detections a 1,000 blocks at every length).
- **So the rule's pick does not survive a longer trace**: at 10,000 blocks one of these designs meets 5%
  (4.0%); the rule's 20 at the lowest level would not. **The rule is not changed here** (the user's): the
  choices are recorded for the user in the handoff.

## The late reads: what the RTL's cost would change (2026-11-30)

The lab's Part D (`plans/aoa_site_c12_rtl.md`) found that a search unit whose read arrives late skips
the scan at RTL, while the study's `units._Unit.run_iter` charges it a full search; design 5 lost 38.7% in
pysim against 21.2% at RTL (xsim 2025.1). A fix that charges a late search the RTL's cycles
(`SearchUnit.LATE_CYCLES`, measured per (A, depth, n_banks): 670 to 1,758) gives design 5 the RTL's counts.
**It is not applied**: it changes the C = 8 results too, and it is the user's decision. To show what it
would change, seed 1 was re-run at 2,000 blocks on all five loads with the fix, uncached, in a scratch
worktree (pysim with the lab's Part A to C refits), against the committed seed-1 records:

| load | designs whose loss moved | largest drop in loss | qualifying at 0.5 / 0.65 / 0.8, now → fixed | best p99 at 0.5 / 0.65, now → fixed | front |
|---|---|---|---|---|---|
| 0.25 | 112 | 12 points | 60/180/252 → 72/192/264 | 6,373/4,700 → 4,820/3,090 | 2 → 2 |
| 0.35 | 159 | 22 | 6/30/42 → 0/24/36 | 8,307/6,583 → –/6,610 | 3 → 2 |
| 0.5 | 137 | 33 | 15/68/103 → 15/68/103 | 6,376/4,437 → 6,394/4,454 | 4 → 4 |
| 0.75 | 218 | 49 | 0/18/30 → 0/19/31 | –/6,858 → –/6,885 | 2 → 2 |
| 1 | 206 | 58 | 4/28/46 → 6/30/48 | 8,621/6,572 → 7,680/6,599 | 3 → 3 |

(one seed, so the front is one trace's, not the rule's three-seed mean.)

- **The load would stand.** No heavier load reaches 20 qualifying designs at the lowest level with the fix
  either, so on seed 1 the rule would still pick 0.25.
- **The optimum would not.** The fix lowers loss only on designs that read late, by up to 58 points at
  full load, and raises no design's loss more than 0.6 points. At load 0.25 it lets a design that waits
  less qualify: two banks, A = 16, R = 2. At the lowest level, one search unit and n_cred 16 has p99
  4,820 against 6,373. At 0.65, two search units and n_cred 4 have 3,090 against 4,700: a third lower at
  both levels. The v4 sweeps' optimum, and anything scored against it, depends on this decision.
- p99 elsewhere moves by a median 0.2%. At the heavy loads (0.75 and 1) the median falls 8 to 10%,
  because late searches no longer hold a unit for a full scan.

## Gates

`tests/examples/test_aoa_rt_workload.py`: 19 fast, 2 `sionna` (`WANT_SIONNA_GATES` 22 → 24). All pass.

| Gate | What | Marker |
|---|---|---|
| The pool | the first batch retraced gives the committed spec hash, positions, home sectors and paths bit for bit | `sionna` |
| The signal | an emitter alone in an empty scene, every sector: one line-of-sight path, its direction the geometry's, its gain FSPL + `element_gain_db` + 1.76 dBi | `sionna` |
| The file | counts and line-of-sight fraction match the metadata; every position in its home wedge with a path above the floor; paths sorted, the line of sight first at the geometric delay | fast |
| The truth | per sector: the line of sight's from the geometry, else the strongest path's, NaN with no path; sector frames 120° apart | fast |
| The samples | one path is the plane wave exactly; paths then array equal the applier on the full array; no path, no signal; the measured power is the logged SNR, with one path and with coherent paths | fast |
| The mode | fixed by its seed; every sector's truth logged; idle frequencies noise in all sectors, a busy one its emitter at its SNR and one waveform in two sectors; one sector draws only its own positions; the accuracy twin's SNR uniform | fast |
| The metric | side lobes outside a sector's view do not count, one cell off does, two cells do not; both sectors at a boundary; false alarms; the golden on 300 blocks detects in the home sector | fast |
| C = 12 in pysim | the ring at two words a cycle (2 x 512, 4 x 256, padded to a power of two); the whole DUT with units to spare answers as the golden at both bank counts | fast |
| The golden | detects the site's emitters at the accuracy `param.md` states, or the change is recorded | next (step 3) |

## Then, in order

1. **The accuracy phase on the site** (the handoff's step 3): done, `site_accuracy.py` /
   `site_accuracy.json` (`param.md`).
2. **The benchmark's workload** (step 4): the load is chosen, 0.25 (above). Next: the trace length and
   tail statistic from the bootstrap interval on `siteg_load0.25`, written into the pre-registration
   before any scored run.
3. **The hardware at C = 12** (`plans/aoa_site_c12_rtl.md`), then the v4 sweeps and the replay
   calibrated on it.

## Open (the user's)

- **The transmit power range.** 5 to 30 dBm, the geometric model's, makes the site's emitters about
  11 dB stronger and leaves 9% below 0 dB. Keep it, or set it from the site by a rule fixed before any
  arm runs.
- **The elevation grid.** 0.7% of positions lie below the golden's −15°. Widen it, or leave them as the
  near edge (a `param.md` decision, for step 3).
- Moving emitters (Doppler).
- **The trace length** (above): the loss at 2,000 blocks rests on about 2.5 pulsing episodes. Keep the
  rule as it is, re-scan at 10,000 blocks, or fix the episode schedule (a set number per trace).
- **The late-read model** (above): apply the RTL's cost of a late search, which moves the C = 8 results too,
  or keep the study's full charge and record the difference.

## History

The first version (same day, `30453d5`) traced one sector only (2,000 positions, 91.9% line of sight,
`C = 8`); the user's decisions above replaced it.
