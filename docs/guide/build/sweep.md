---
title: Sweeping a design
parent: Build System
nav_order: 8
audience: python
api: [ParamGrid, Stage, SweepRunner, SweepResult, sweep_cli]
summary: "Running a design at every point of a parameter grid and keeping what the steps measured. Three pieces: ParamGrid is the points, in declaration order; SweepRunner runs them, owning resume, incremental save and per-point failure isolation, through one or more Stages; sweep_cli is the entry point. An example supplies its axes, its DAG factory and its platform — the parts that are about the design."
---

# Sweeping a design

In many scenarios, you will want to repeat one or multiple stages of a build process with different
parameters. This process is called **sweeping**. Sweeping is used, for example, in
[calibration](../calib/), where one measures cycle times or resource utilization for a hardware module
as a function of its parameters or the parameters of a workload. Since sweeping is used widely,
Waveflow provides a simple method for performing such sweeps.

The basic syntax for performing sweeps in Waveflow can be illustrated by example. The following code
(`examples/fir_block/fir_block_sweep.py`, shortened) initiates a sweep over three parameters, `ntap`,
`samp_w` and `unroll_lane`, for the [block FIR](../../examples/firblock/resource_fit.md):

```python
GRID   = ParamGrid(ntap=(8, 16, 32), samp_w=(8, 12, 16, 24), unroll_lane=(False, True),
                   mem_dwidth=(32,), samp_i=(2,))
RUNNER = SweepRunner(dag_factory=build_fir_block_dag, root_dir=HERE,
                     platform="zynq7020_fir_sweep", platforms_root=HERE / "calib" / "work",
                     part="xc7z020clg484-1", clk_freq=100e6)

def main(argv=None):
    return sweep_cli(RUNNER, GRID, description="Sweep fir_block resource points",
                     stages=[Stage("resources")],
                     dry_run_stages=[Stage("codegen_dut", use_platform=False)], argv=argv)
```

That is a whole sweep script.

**Everything a sweep needs beyond those declarations, you get for free.** Resume after an
interruption, a summary written after every point, a failing point recorded rather than aborting the
run, progress output and a meaningful exit code are all supplied by `SweepRunner` — you do not write
them, and you cannot forget one. They are properties of *sweeping*, not of any particular design,
which is why they live in the framework.

The rest of this page is the API of the three pieces, using the script above as the running example.

## `ParamGrid` — the points

```python
ParamGrid(**axes, _workload=())
```

| parameter | meaning |
|---|---|
| `**axes` | `name=values` per axis. **Declaration order is iteration order** — the first named is the outer loop |
| `_workload` | names of axes that vary the *workload* rather than the hardware (see below) |

| member | returns |
|---|---|
| `len(grid)` | number of points |
| `iter(grid)` | one `dict` per point, in declaration order |
| `grid.label(point)` | a filesystem- and log-safe name, e.g. `ntap8_samp_w16_unroll_laneoff` |
| `grid.subset(**overrides)` | a narrowed grid; `None` leaves an axis alone |
| `grid.build_axes` / `grid.workload_axes` | the two kinds, separated |

{: .note }
> `_workload` carries a leading underscore not because it is private but because `**axes` swallows
> every other keyword — an axis could legitimately be called `workload`, so the framework's own
> parameters need names an axis cannot collide with.

### Order is worth choosing

```python
ParamGrid(ntap=(8, 16), samp_w=(8, 16))
# ntap is the OUTER loop:
#   {ntap: 8, samp_w: 8}, {ntap: 8, samp_w: 16}, {ntap: 16, samp_w: 8}, ...
```

Put outside the axis a partial run should cover whole: a grid organised along a cost's regimes (the
block-RAM knee, say) names the regime axis first, so a stopped run covers whole regimes rather than a
slice of each.

### A single-value axis is a constant

`samp_i=(2,)` rides into every point without branching — how a design says "this one is held fixed"
without a second concept for it. Constants stay out of labels, where they could only pad every log
line.

### Build axes versus workload axes

```python
ParamGrid(dwid=(32, 64), nwords=(128, 512), _workload=("nwords",))
```

A **build** axis is a `HwParam`: changing it produces different hardware, so everything from
elaboration onward re-runs. A **workload** axis is a runtime input — the hardware is unchanged and
only the simulation repeats.

This is not bookkeeping. Utilization does not depend on workload at all —
[`ResourceModel.get_params`](../calib/model.md) drops `**runtime` for exactly that reason — while a
timing corpus is mostly workload points against one build. A sweep that could not tell them apart
would re-synthesize for a change in `nwords`.

At RTL the same split goes one level further down. A workload point leaves the elaborated XSI
snapshot and the compiled testbench untouched, so a stage that runs
[`RtlSimStep`](../timing/trace_steps.md) pays, after the first point, only the simulation —
[`XsiSnapshot`](./xsi.md#building-once-running-many-times) skips the rest by content. For that to
hold, the point's scenario must live in its vectors, sizes included (`vectors/run.json`), never in
the generated testbench. `examples/mem_copy/mem_copy_workload_sweep.py` is the worked case: fifty
job lengths, each checked bit-exact at RTL, in 36 s.

## `SweepRunner` — running them

```python
SweepRunner(*, dag_factory, root_dir, summary=None, platform=None,
            platforms_root=None, part=None, clk_freq=None, extra_params=None)
```

| parameter | meaning |
|---|---|
| `dag_factory` | zero-arg callable returning the assembled `BuildDag` — called fresh per point |
| `root_dir` | build root, passed to every `BuildConfig` |
| `summary` | log path; defaults to `<root_dir>/results/sweep.json` |
| `platform`, `platforms_root` | the work-tier library measurements are filed into (see [Two tiers](#two-tiers)) |
| `part`, `clk_freq` | the device identity a record is keyed by |
| `extra_params` | params every point carries but that are not swept, e.g. `{"live_output": False}` |

```python
runner.run(grid, stages, *, resume=False, verbose=True) -> SweepResult
```

`stages` is a single `Stage` or a sequence of them. `SweepResult` carries `.points`, `.grid`,
`.total_seconds`, `.complete`, `.failures` and `.ok`.

{: .note }
> `complete` means **coverage, not success**: a sweep that attempted every point is complete even if
> some failed, because the failures are recorded. What must never read as complete is a run that
> stopped early.

### `Stage` — one pass through the DAG

```python
Stage(through, name="", when=None, use_platform=True)
```

| parameter | meaning |
|---|---|
| `through` | run the DAG up to and including this step |
| `name` | label in the log; defaults to `through` |
| `when` | `callable(point) -> bool`; skip this stage for points it rejects |
| `use_platform` | attach the platform for this stage — `False` for a dry run |

A resource sweep is one stage per point: synthesize, attribute, file. A **timing** sweep is two, and
deliberately at different cadences:

```python
runner.run(grid, stages=[
    Stage("pysim_collect"),                                  # cheap: whole grid, every edit
    Stage("rtl_collect", when=lambda p: p["dwid"] == 32),    # expensive: a subset
])
```

[`TimingModel`](../timing_model/component_residual.md) keeps its `rtl/` and `pysim/` trees apart
because RTL is Vitis-expensive and pysim is every-edit-cheap, joining them at fit time on the feature
point. Two useful things fall out of stages rather than needing modes of their own:

- **a stage can skip a point** (`when`) — that is the RTL-subset case;
- **resume is per `(point, stage)`**, so re-running after a change to the cheap side does not re-run
  the expensive one.

`use_platform=False` is for a dry run: nothing was synthesized, so there is no report to file, and
attaching a platform would only invite a half-written library.

### What you get for free

| behaviour | why it is not yours to write |
|---|---|
| a `BuildConfig` per point, with or without a platform | identical everywhere |
| the DAG run `through` the stage, with `force=True` | ditto |
| **a failing point is recorded, not raised** | losing fifteen good points to one bad one is the wrong trade |
| **the summary is written after every point** | see the warning below |
| `--resume` skipping `(point, stage)` pairs already `ok` | hours of synthesis should not be lost to one crash |
| progress and the exit code | so a sweep is usable in a script |

{: .warning }
> **Incremental save is not tidiness.** Writing only at the end means an interruption at point 15
> saves nothing **and** leaves the previous run's file in place — a stale summary that reads as a
> fresh one. That lesson was learned once, in one example's docstring, and the other two sweeps did
> not have it. It lives here now.

A failing point looks like this, and the sweep carries on:

```text
[7/24] ntap8_samp_w24_unroll_laneoff resources ...
    FAILED  csynth: II not met
[8/24] ntap8_samp_w24_unroll_laneon resources ...
    ok  54.1s  filed 4
```

A point that fails to synthesize is information about the design space; a sweep that quietly covered
19 of 24 points and reported 24 would put a hole in the fitted region exactly where an agent would
later be told it was interpolating.

### The summary is a log, not a corpus

```json
{"point": {"ntap": 8, "samp_w": 16, "unroll_lane": false},
 "stages": {"resources": {"ok": true, "elapsed": 54.1, "filed": ["fir_compute-…", "fir_cmd_rx-…"]}}}
```

What was attempted, what failed, how long it took, and **pointers** to what was filed. The numbers
themselves live in the [record store](../calib/corpus.md#it-is-derived-never-authoritative); carrying
them here too would make a second copy, with the untracked one easy to leave stale.

That also settles where **failures** belong. A corpus row is a *measurement*, and a point that failed
to synthesize produced none — encoding it as a null row would make every reader forever, `fit()`
included, responsible for knowing that some rows are not data. So failures stay in the log, which is
also why `--resume` reads the summary rather than the store: a failed point is invisible in a store,
and a store-only resume would retry it on every run.

### Two tiers: sweep, then publish {#two-tiers}

A sweep writes to an **untracked work tier** and a deliberate act promotes it:

```bash
waveflow_calib publish examples/fir_block/calib/work/zynq7020_fir_sweep \
                       examples/fir_block/calib/platforms/zynq7020_bfm_100mhz --apply
```

A sweep churns and re-runs freely; a library is reviewed. Naming a tracked library directly would let
`Platform.resolve` find it and write into it, which only `publish` may do — see the
[work → publish flow](../platform/workflow.md).

{: .warning }
> **Setting a platform at all is what makes a sweep produce records.** Without one,
> `InspectSynthStep` attributes the report and has nowhere shared to file it, so the measurements
> survive only as numbers a human copies into source. That is not hypothetical: it is how the first
> sweep's corpus (a vector multiply, since archived) began life.

## `sweep_cli` — the entry point

```python
sweep_cli(runner, grid, *, description, stages, dry_run_stages=None,
          extra_args=(), grid_from_args=None, argv=None) -> int
```

| parameter | meaning |
|---|---|
| `runner`, `grid` | what to run, and over what |
| `description` | shown in `--help` and in the opening progress line |
| `stages` | the normal stage list |
| `dry_run_stages` | what `--dry-run` runs instead; omitting it makes `--dry-run` an error |
| `extra_args` | `[(flags_tuple, kwargs_dict), ...]` — example-specific flags |
| `grid_from_args` | `callable(grid, args) -> grid`, for a flag that maps onto an axis |
| `argv` | for testing; defaults to `sys.argv` |

Returns a process exit code — non-zero if any stage of any point failed, so a sweep is usable in a
script without parsing its output.

The sibling of [`run_dag_cli`](./corecomp.md), one level up. It supplies `--dry-run`, `--resume`,
`--out`, and **one `--<axis>` flag per numeric or string axis, derived from the grid**:

```bash
python -m examples.fir_block.fir_block_sweep --dry-run       # codegen only, no toolchain
python -m examples.fir_block.fir_block_sweep --ntap 8 --resume
python -m examples.fir_block.fir_block_sweep --ntap 8 16 --realization unroll
```

### A flag that is not an axis

Boolean axes get no automatic flag, because `--unroll-lane 0 1` is a worse interface than a named
choice. That is what `extra_args` and `grid_from_args` are for:

```python
_REALIZATIONS = {"serial": (False,), "unroll": (True,), "both": (False, True)}

sweep_cli(..., extra_args=[(("--realization",), {"choices": tuple(_REALIZATIONS), ...})],
          grid_from_args=lambda g, a: g.subset(unroll_lane=_REALIZATIONS[a.realization]))
```

`serial` and `unroll` are *this design's* vocabulary for what the flag selects, so the mapping belongs
with the design rather than in the framework.

{: .note }
> **A label must not change when the grid is narrowed.** `--ntap 8` leaves that axis with one value,
> which makes it *look* like a constant — and a label recomputed from the narrowed grid would drop it.
> `--ntap 8 --resume` would then look for `samp_w8_unroll_laneoff` in a summary written as
> `ntap8_samp_w8_unroll_laneoff`, match nothing, and silently re-run every point it already had. `ParamGrid` carries its label axes through
> `subset()` for this reason; it was a real bug, found by running the CLI rather than by reasoning
> about it.

## See also

- [Core Components](./corecomp.md) — the `BuildDag` and `BuildConfig` a sweep drives.
- [The corpus](../calib/corpus.md) — what the filed records become, and why it is derived rather than
  maintained.
- [The `fir_block` sweep](../../examples/firblock/resource_fit.md) — a real 24-point grid and the fit
  it produced.
