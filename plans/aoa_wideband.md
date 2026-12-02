# Plan (proposal): wideband multi-source detection and tracking, and its design study at scale

**Status: PROPOSAL, 2026-12-02.** Written with the user as a successor to the emitter-detection study
(`plans/aoa_buffer_pool.md`, `docs/examples/aoa_detect/site_study.md`) and as a proposal for a collaboration
with NVIDIA (Jakob Hoydis) on agentic design-space exploration at scale (`plans/agentic_dse_at_scale.md`).
Nothing here is built. **The partitioning problem (below) is open on purpose**: it needs experiments, not a
decision on paper.

## Why

The present detector assumes **one emitter per fixed frequency channel** and reports its strongest
direction. That is enough for one site and one traffic model, but not for what makes a design study
convincing: many environments, rich multipath, several emitters, overlapping bands and interference. A
detector that **finds every source -- its direction and the band it occupies -- and tracks it** makes a wide
sample of Sionna RT environments and traffic and interference loads meaningful. It is an interesting wireless
problem in its own right, and its design space is large and irregular enough that how it is explored matters:
the setting where a fast, faithful simulator should change *what* a designer (or an agent) finds, not only how
fast.

## The model

Per sector and per block, an `n_fft`-point FFT on each of the `n_rx` antennas gives

    X = U B + N,   X in C^{n_rx x n_fft}

- each column `u_k` of `U` (`n_rx x n_src`) is a source's spatial signature: `a(theta_k)` under line of sight,
  a mixture of steering vectors under multipath;
- each row `b_k` of `B` (`n_src x n_fft`) is its spectrum, supported on an **interval** `[f1_k, f2_k]`;
- the intervals may **overlap** (co-channel sources, interference);
- `N` is the noise.

So `X` is low rank, and each rank-1 term is a signature times an interval-supported spectrum. The fixed
channels of the present study go away: which frequencies are occupied, and from which directions, is the
output.

## The algorithm (greedy; to be settled in stage 1)

Per block (acquisition), a greedy loop:

1. **The beam-frequency map** `P(theta, f) = |a(theta)^H x_f|^2` on a direction grid: one matrix product
   `(L x n_rx)(n_rx x n_fft)`. A source occupies a **rectangle** of it: its band, around its direction.
2. **Detect the strongest source** as a rectangle with the GLRT of **Rasteh and Rangan, "Computationally
   efficient signal detection with unknown bandwidths", IEEE Open Journal of the Communications Society 7,
   997-1018 (2026)** (doi 10.1109/OJCOMS.2026.3656868; and Asilomar 2025): detection from non-coherent power
   measurements of a signal on an unknown interval or hypercube; the statistic is a normalized average energy
   per candidate set; the O(N^2) exhaustive search replaced by an O(N) binary search per dimension; bounds on
   the false-alarm and missed-detection probabilities. It decides both where the source is and whether
   anything is there.
3. **Refine and estimate**: the direction off the grid by a few gradient steps; the spectrum `b_k` on its band
   by least squares, jointly with the sources whose bands overlap it (a small solve per bin).
4. **Deflate** `X` on the band, and repeat until the GLRT finds nothing.

Per block after acquisition (**tracking**): warm-start every source's direction, band edges and spectrum from
the last block and update them with a few iterations; re-run the acquisition on a schedule, or when the
residual energy rises, so that sources appear and disappear. Acquisition and tracking are the same engine
with different starting points and iteration counts: a **gradient-descent engine with programmable initial
conditions and iterations**.

Baselines to compare against: a grid-only detector (no refinement), orthogonal matching pursuit on `X`
without the interval structure, and the present single-source detector on the same workloads.

## The partitioning problem (OPEN)

How the measurements are partitioned among sources is the crux, and is left open for experiment:

- **Overlapping supports**: where two sources share bins, how the greedy loop assigns energy to each -- in what
  order sources are detected and deflated, whether deflation is by projection, by subtraction of the
  estimated `u_k b_k`, or by a joint re-fit of every source after each new one (a step back from pure greed).
- **Correlated cells**: the GLRT's statistics assume independent measurements. Across frequency bins that
  roughly holds; across directions it does not -- neighbouring beams overlap through the array's beam pattern,
  so one source lights up a spread of directions. Options: a coarse, nearly orthogonal direction grid for
  detection (refinement then finds the angle); a threshold corrected for the correlation; detection on the
  whitened or deflated residual.
- **Multipath**: whether one source is one rectangle (its paths merged into one signature `u_k`) or several
  (one per path, sharing a band), and how the metric counts it.
- **The rectangle's shape**: a source's footprint in direction is the beam's width (or the paths' spread),
  not a free interval; whether to search a direction interval at all or a single direction with a known
  footprint.

Experiments, in the golden (stage 1): each option against the GOSPA metric (below) on workloads built to
stress it -- two sources at close angles with overlapping bands, a wideband source beside a narrowband one,
rich multipath, low SNR -- reporting where each option fails.

The **hardware-software partition** -- which steps are HLS kernels, which VecUnit programs, which software on
the processor, and how often acquisition runs against tracking -- is also decided by experiment, in stage 2.

## Workloads

From `waveflow.rfenv` (Sionna RT; the ray-traced site of the present study is the first):

- **Environments**: several scenes, from mostly line of sight to rich multipath; the site's three sectors.
- **Sources**: bandwidths from narrow to a large fraction of the band; overlapping bands; several co-channel
  sources; powers over a wide dynamic range; arrivals and departures; optionally moving emitters (where
  tracking pays).
- **Loads**: traffic (sources per block) and interference (overlap) swept.
- **The truth** per block: each source's direction in each sector (line of sight, else its strongest path), its
  band edges and its power.

## The metric

- **GOSPA** (generalized optimal sub-pattern assignment; Rahmathullah, Garcia-Fernandez and Svensson, FUSION
  2017) per block, over sources described by `(theta, f1, f2)`: the true and estimated sets matched to minimize
  the total error; each matched pair charged its distance, capped at a cutoff `c`; each missed or false source
  charged `c^p / 2`. It decomposes into localization error, missed sources and false sources, each reported.
  The distance: the angle error plus a band term (one minus the bands' overlap over their union); the cutoff:
  a few degrees, or half the band. To be fixed in stage 1, before any design study.
- Beside it: per-bin occupancy error (which bins hold a source, and from which direction), the delay from a
  block to its committed answer (as now), and the computation per block.
- Two references, as now: the truth (what the algorithm achieves) and the golden's answers without hardware
  delay (what the hardware loses).

## What Waveflow already has for it

| step | block | where |
|---|---|---|
| the per-antenna FFT | `SsrFft` | `waveflow/dsp/ssr_fft/`, `docs/guide/dsp/ssr_fft/` |
| the beam-frequency map (a matrix product) | the systolic engine | `waveflow/linalg/`, `docs/guide/dsp/systolic/` |
| the GLRT search, least squares, gradient steps, deflation, tracking | VecUnit programs (iterations and initial conditions in the command) | `waveflow/vecunit/`, as `examples/vecunit_cg/` |
| track management, scheduling | the processor model | `waveflow/cpu/` |
| the workloads | Sionna RT | `waveflow/rfenv/`, `examples/rt_sounder/` |
| the design study, the replay, agents | the DSE harness | `examples/aoa_detect/dse/`, `examples/dse_cg/` |

Mostly new programs on existing blocks. Where the right design needs something missing (a block, an option),
it is proposed as an extension following the closest existing block (`AGENTS.md`).

## Stages

0. **Read the method**: the paper and Ali Rasteh's code, if it is available; reproduce its 1-D results in the
   golden.
1. **The algorithm, in the golden only** (numpy, floating point, then fixed point): the workloads, the metric
   fixed, the partitioning experiments, the baselines; acquisition and tracking iteration counts chosen. The
   wireless result stands on its own here.
2. **The mapping, in pysim**: the hardware-software partition by experiment; each block alone in its harness,
   then the system; pysim against the golden bit for bit.
3. **At RTL**: each block's HLS, calibration, then whole designs against pysim, as in the present study.
4. **The design study**: the design space across environments and loads, in pysim; the replay; the agentic
   study at scale.

## For a collaboration at scale (NVIDIA)

Natural pieces for a collaborator with large agentic and GPU resources:

- **Environments**: many Sionna RT scenes and source populations (GPU), and their traces.
- **The algorithm study (stage 1)**: sweeps of the partitioning options and the algorithm's settings across
  environments and loads, in the golden (CPU); agents proposing and testing variants against GOSPA.
- **The design study (stage 4)**: agentic exploration of the combined algorithm-and-hardware space in pysim
  (the live backend of `plans/agentic_dse_at_scale.md`, E7), with RTL spot checks of the winners from the lab.

The repository's owner builds the pieces each depends on (the workloads' format, the golden's interface, the
live backend) before handing them over.

## Open questions

- The sector's bandwidth and `n_fft`; whether the present four channels become one wideband FFT per sector.
- Whether sources persist across blocks (which justifies tracking), and whether they move.
- Under multipath, whether `U` holds one steering vector per source or a mixture (one angle to refine, or
  several).
- The partitioning problem (above).
- The fixed-point formats, after stage 1.

## Not in scope

The present study's paper (`site_study.md`) stands as it is; this is a separate study.
