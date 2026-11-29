# The Denver scene

A ray-tracing scene of an urban area of Denver, Colorado, and the Python that places a three-sector
base station and moving UEs in it, traces their paths with `waveflow.rfenv` (Sionna RT) and turns
the paths into channel values. Several examples can share it. Only the scene is committed: a drop
is fixed by its seed, so anyone with the `.[sionna]` extra can regenerate any drop.

## Files

| File | What it is |
| --- | --- |
| `denver.xml` | The Mitsuba scene (Sionna RT 2.x format): ITU materials (`itu_brick`, `itu_wood`, `itu_medium_dry_ground`, ...) and one `shape` per mesh. |
| `meshes/` | The 2,573 PLY meshes the XML names (about 1.5 MB), one per building element and material. |
| `scenario.py` | The drop geometry and the tracing: coverage grid, `bs_position`, `sector_points` (the placement rule), `make_drop(seed, grid)`, `trace_links` (any one-element `SceneSpec`, with a per-path line-of-sight flag), `trace_drop`, `load_drop`; runnable as a script. |
| `channel.py` | From a traced drop to channel values: any `n x n` sector array, the frequency response on a band's grid, per-UE power control. |
| `.gitignore` | Un-ignores `denver.xml` (the root `.gitignore` drops `*.xml`) and keeps locally traced `drops/` out of git. |

## The scenario

All the constants are in `scenario.py`. They follow the SALSA LTBF paper's code.

- **Carrier**: 3.5 GHz.
- **Base station**: one site, 40 m above the 10 m coverage-grid point nearest the scene's origin, with
  three sectors at yaws 0, 120 and 240 degrees. Each sector is a planar tr38901 array, V polarization,
  half-wavelength spacing.
- **UEs**: ten per sector, uniform on the coverage grid between 100 m and 2 km from the base station,
  outside buildings and inside the sector's 120-degree wedge, 1.5 m above the ground. Each has a V
  dipole pointed at the base station, a speed uniform in 0 to 100 km/h and a uniform heading.
- **Tracing**: the UEs transmit. `PathSolver` with `max_depth` 3, `samples_per_src` 1e5,
  `max_num_paths_per_src` 100, specular reflection only (no diffraction, no diffuse reflection), so a
  trace is deterministic.
- **Snapshots**: two per drop, snapshot 0 at the drop and snapshot 1 10 ms later (`T_LT`) with every
  UE moved by `velocity * T_LT`.

The coverage grid (`coverage_grid`) casts vertical rays from below and above the scene on a 10 m
grid; a point is a building where the top and bottom surfaces differ by more than 1 m.

## One element traced, any array applied

Each sector is traced with **one** element, and each path's arrival direction `k_rx` is kept.
`channel.channel(drop, snapshot, n, band)` then applies an `n x n` array exactly as Sionna's
synthetic array does (`exp(j 2 pi / lambda * r_ant . k_rx)`, element positions from Sionna's own
`PlanarArray.rotate`), so 8x8, 16x16 and 32x32 arrays are all one trace and a drop is a few tens of
kilobytes.

## Running a drop

```bash
pip install -e ".[sionna]"       # CPU is fine
python -m examples.data.denver.scenario --first 1 --count 10    # drops 1-10 into examples/data/denver/drops/
python -m examples.data.denver.scenario --first 1 --count 10 --out my_drops   # elsewhere
```

A drop takes about ten seconds on a CPU. Drops that already exist are skipped, so a run can be
resumed.

## Drop files

`drop_<seed>.npz` holds:

| Array | Shape | Meaning |
| --- | --- | --- |
| `gnb_pos` | (3,) | base-station position [m] |
| `yaws` | (3,) | sector yaws [rad] |
| `ue_pos`, `ue_vel` | (30, 3) | UE positions [m] at snapshot 0 and velocities [m/s] |
| `ue_sector` | (30,) | the sector each UE was dropped in |
| `a<s>` | (3, 30, P) | complex path coefficient, snapshot `s` in {0, 1}, per sector, UE, path |
| `tau<s>` | (3, 30, P) | absolute path delay [s] |
| `valid<s>` | (3, 30, P) | whether the path exists (P is padded) |
| `k_rx<s>` | (3, 30, P, 3) | arrival direction of each path (unit vector) |

Each link's paths are sorted by delay, invalid ones last, and paths of equal delay by arrival
direction, so a retrace of the same seed writes the same arrays. `drop_<seed>.json` records the seed, the `rfenv` spec hash of each snapshot, the tool
versions and the scene path.

## Getting channel values

```python
from examples.data.denver import scenario as sc, channel as ch

grid = sc.coverage_grid()                    # needs Sionna; once per session
sc.trace_drop(1, grid)                       # or point load_drop at existing drops
drop = sc.load_drop(1)
h = ch.channel(drop, snapshot=0, n=16, band="100MHz")   # H[sector, antenna, ue, freq]
pc = ch.power_control(h, target=(-6.0, 14.0))           # serving sector, outage, scale
h = ch.scaled(h, pc)                                     # noise normalised to unit variance
```

`band` is `"1.44MHz"` (69 points over one 12 x 120 kHz resource block) or `"100MHz"` (66 samples
over 792 subcarriers at 120 kHz); pass `freqs=` (baseband Hz) for any other grid. The channel needs
Sionna only for the array's element positions.

## Provenance

- **Scene**: `denver.xml` and `meshes/` from the SALSA LTBF paper's code (`salsa/salsa/data/Denver/`;
  the `denver.blend` it was exported from is not included), copied into
  `examples/ltbf_cg_mem_dse/data/denver/` for the LTBF CG DSE study (`plans/ltbf_dse/ltbf_dse.md`
  step 0.4) and from there to here unchanged. **The scene's upstream origin and license are not
  recorded yet**: if its buildings come from OpenStreetMap, the data is under the ODbL, which
  requires attribution. Record both here before the scene is used outside this research repository.
- **Code**: `scenario.py` is `examples/ltbf_cg_mem_dse/scenario.py` with the paths moved; `channel.py`
  is the study-independent part of `examples/ltbf_cg_mem_dse/ltbf_link.py`. The study still uses its
  own copies, to be migrated to these.
- **Check**: drop 1 retraced from this directory (sionna-rt 2.2.0, mitsuba 3.9.1, drjit 1.5.0, on
  Windows) is bit-identical to the study's `drop_00001.npz` (traced on Linux) in every path array;
  one of the 90 velocity components differs by one unit in the last place (a `sin`/`cos` rounding).
  That check predates the direction tie-break (2026-11-29), which changes a drop only where two
  paths of one link have exactly equal delays.

## Users

- `examples/ltbf_cg_mem_dse/` (its own copies, to be migrated).
- `examples/aoa_detect/rt_pool.py`: the emitter detector's ray-traced pool, 2,000 positions in sector 0
  traced to one tilted element (`plans/aoa_sionna_workload.md`).

## Tests

`tests/examples/test_denver_data.py` (no Sionna needed): every mesh the XML names is present, a
drop's placement obeys the rules above and is fixed by its seed, `channel` equals the direct
sum over paths, and power control serves, drops and scales as stated.
