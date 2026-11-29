# Plan: the emitter detector's workload from a ray-traced scene (Sionna RT)

**Status: DRAFT, 2026-11-29**, from the cloud planning session. The user's direction: the study's
submitted dataset comes from Sionna RT rather than the synthetic geometric model, and the DSE benchmark's
workload is chosen on it, not tuned on the synthetic one.

## Why

The timing workload today (`examples/aoa_detect/workload.py`, mode `geometric`) places emitters by a
free-space model: a plane wave per emitter, path loss from distance, an element pattern. A ray-traced
scene gives each emitter its multipath: delays, reflections and blockage, and a direction of arrival that
is not always the line of sight. It is what a reviewer from the wireless side will expect, and Waveflow
already has the machinery (`waveflow/rfenv/`, `docs/guide/rf/rfenv/`, `examples/rt_sounder/`).

## What exists

- `waveflow.rfenv.sionna_backend`: `SceneSpec` (a scene, the carrier, transmitters, receivers, arrays,
  solver) and `trace()` into a `PathSet` (amplitude, absolute delay and Doppler per path, per antenna
  pair). Deterministic and hashed.
- `waveflow.rfenv.cache.load_or_trace`: a committed channel file stands in for a new trace while it still
  describes the scene, and needs only numpy.
- `waveflow.rfenv.apply`: a `PathSet` applied to samples block by block, with fractional delays.
- Checked here: Sionna RT 2.2.0 on the CPU traces 40 emitters to a 4 × 4 array in the built-in Munich
  scene in 11 s.

## The design

1. **The scene and the receiver.** Sionna's built-in **Munich** scene at **3.5 GHz**. The 4 × 4 URA
   (half-wavelength spacing, isotropic elements) on a rooftop mast, its boresight tilted down 6°, as the
   geometric model has it.
2. **A pool of emitter positions, traced once.** Draw candidate positions on the ground (1.5 m) within
   the coverage radius, and trace them all to the array in one `SceneSpec`. Keep the positions with at
   least one path above the noise floor at the top of the transmit power range, up to about 2,000. The
   pool's channel file is committed, so the benchmark and its tests need numpy only; `-m sionna`
   re-traces it.
3. **The traffic process stays ours.** Activations, bursts and pulsing are the timing workload's
   (`WorkloadConfig`). Each new emitter draws a position from the pool and a transmit power, and its
   signal reaches each antenna through its traced paths (`rfenv.apply`), plus the receiver's noise.
   Static emitters first; moving ones (Doppler) later if the study wants them.
4. **The truth.** Each emitter's direction is its line of sight to the array, from the geometry, and,
   with no line of sight, its strongest path's direction of arrival. The truth log records both and
   whether it has a line of sight. Scoring (`score.py`) keeps its rule: an emitter is detected when a
   decision in its channel points within the tolerance of its truth direction.
5. **The mode.** `WorkloadConfig(mode="rt")`, its pool file named in the config. `timing_workload(mode=
   "rt")` and `accuracy_workload(mode="rt")` are the ray-traced twins. The geometric mode stays, for the
   guide's derivations and the earlier results.

## Then, in order

1. **The accuracy phase on the rt workload**: the golden's formats and thresholds (`param.md`) checked
   against float, by the same procedure. Multipath may move the detection threshold or the format margins;
   if so, it is recorded and the golden updated.
2. **The DSE workload, chosen on the rt workload**: the selection rule of `examples/aoa_detect/dse/scan.py`
   (at least 20 designs per resource level meeting the loss target, a front of at least 5 steps, the
   heaviest load that passes), the trace length and tail metric from the bootstrap interval. Then the v3
   sweeps on it, the replay, and the agents (`plans/aoa_agentic.md`).

## Gates

| Gate | What | Marker |
|---|---|---|
| The pool | traced deterministically: the committed file's hash equals a fresh trace's | `-m sionna` |
| The signal | an emitter alone in an empty scene matches the geometric model's plane wave (direction, power) | fast |
| The truth | line-of-sight directions from the geometry; the strongest path's from the `PathSet` | fast |
| The golden | detects emitters of the rt workload at the accuracy `param.md` states, or the change is recorded | fast |

## Open

- The mast's position and height in Munich, chosen for coverage (a rooftop with open streets around).
- The pool's size and the coverage radius (the geometric model uses 100 m to 5 km; Munich's extent is
  about 1 km).
