# Plan (proposal): wideband interference estimation and its design study at scale

**Status: PROPOSAL, 2026-12-02.** Written with the user as a successor to the emitter-detection study
(`plans/aoa_buffer_pool.md`, `docs/examples/aoa_detect/site_study.md`) and as a proposal for a collaboration
with NVIDIA (Jakob Hoydis) on agentic design-space exploration at scale (`plans/agentic_dse_at_scale.md`).
Nothing here is built. **The partitioning problem (below) is open on purpose**: it needs experiments, not a
decision on paper.

**Revised 2026-12-06**: the algorithm itself is a design variable. A shared, floating-point, hardware-informed
exploration (L0) is followed by two equally resourced implementation arms (L1) and independent RTL evaluation
(L2). This is a proposed study and package, not a claim that its assets or results already exist.

**Revised 2026-12-07**: evaluate interference estimates by their downstream receiver capacity, and explore
the tradeoff between matrix-output bandwidth and capacity. Source detection remains an optional algorithm
and diagnostic, not the required output.

**Revised 2026-12-19**: `VecUnit` is optional, not a common starting block. The common blocks are
`SsrFft`, the systolic engine, the stream blocks and the processor model; programmable or custom for the
low-rate glue is a choice each arm makes (*Programmable or custom*).

**Docs (2026-12-20)**: the reader-facing pages are `docs/evaluation/agentic_dse/aoa_wideband/` (problem, workload, bench, candidates, checks); this plan stays the working document.

**Revised 2026-12-19 (later)**: the metric and the S0 data are settled. `G` is computed from
**interference-only blank frames**, before any user is scheduled or its channel estimated, so it is scored
by its capacity **averaged over the desired users it may later serve**: line-of-sight users over the
120-degree sector, per-element SNR uniform in dB over -15 to 20 dB, SINR capped at 25 dB, the average a
fixed quadrature (*The metric*). The first data are the Denver pool's paths turned into
frequency-selective signatures on a 16-element (4 x 4) array, with `Q` computed analytically from them
(*Workloads*). Stage 0 starts with the Python golden and its bench.

## Why

The present detector assumes **one emitter per fixed frequency channel** and reports its strongest
direction. That is enough for one site and one traffic model, but not for what makes a design study
convincing: many environments, rich multipath, several emitters, overlapping bands and interference. A
receiver that **suppresses interference across frequency and time** makes a wide sample of Sionna RT
environments and traffic and interference loads meaningful. Estimating and tracking sources is one way to
build such a receiver, but the useful outcome is capacity, not a particular source decomposition. This is
an interesting wireless problem in its own right, and its design space is large and irregular enough that
how it is explored matters: the setting where a fast, faithful simulator should change *what* a designer
(or an agent) finds, not only how fast.

## The model

Per sector and per block, an `n_fft`-point FFT on each of the `n_rx` antennas gives

    X = U B + N,   X in C^{n_rx x n_fft}

- each column `u_k` of `U` (`n_rx x n_src`) is a source's spatial signature: `a(theta_k)` under line of sight,
  a mixture of steering vectors under multipath;
- each row `b_k` of `B` (`n_src x n_fft`) is its spectrum, supported on an **interval** `[f1_k, f2_k]`;
- the intervals may **overlap** (co-channel sources, interference);
- `N` is the noise.

The interference term `U B` is low rank under this simplified model, and each rank-1 term is a signature
times an interval-supported spectrum. Sources tend to persist over intervals of time and frequency, but
algorithms may exploit that structure in any way; they need not identify sources. The receiver-facing
output is a beamforming gain operator `G` for each frequency and subframe, represented and communicated
as described below. Multipath and frequency-dependent signatures can depart from the simplified model.

## The first candidate algorithm: greedy GLRT and deflation

One family of several (*The algorithm as a design layer*), the one built on the detection paper. Per block
(acquisition), a greedy loop:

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
conditions and iterations**. To enter the receiver comparison, this family also needs a specified method
for forming and regularizing a covariance estimate from its source estimates, then computing `G`; its
estimation and inversion costs count in the mapping.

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

Experiments, in L0: compare each option against receiver capacity and, where source estimates are available,
the diagnostic GOSPA metric (below) on workloads built to
stress it -- two sources at close angles with overlapping bands, a wideband source beside a narrowband one,
rich multipath, low SNR -- reporting where each option fails.

The **hardware-software partition** -- which steps are HLS kernels, which software on the processor,
whether any runs on a programmable vector unit, and how often acquisition runs against tracking -- is
proposed in L0 and can be revisited in L1.

## The algorithm as a design layer

The persona is a wireless systems engineer working with an agent, without a hardware engineer beside them in
early exploration. The expert and agent can propose algorithm families and mappings; neither is restricted to
a prescribed optimizer. The update each frame is part of the problem: sources appear, move and leave, and
tracking can warm-start from the preceding frame.

| layer | examples |
|---|---|
| algorithm family | covariance estimation and shrinkage; greedy GLRT and deflation; OMP or group-OMP with interval structure; MUSIC or ESPRIT per band plus GLRT; low-rank factorization with interval penalties; sparse Bayesian or atomic-norm methods; unrolled or learned methods trained on Sionna scenes |
| algorithm knobs | direction grid, rank, iterations, deflation, re-acquisition schedule, warm start |
| numerics | tentative formats in L0; fixed-point formats and rounding/saturation in L1 |
| mapping and architecture | assignment to blocks or software, unit counts, lanes, buffers, schedules and matrix-output representation |

### L0: shared agentic, hardware-informed algorithm exploration

Run a shared exploration of multiple algorithm families and configurations using Sionna datasets and PyTorch
evaluation, with floating-point models only. No Vivado or XSI execution takes place in L0. The agent considers
the **same actual characterized hardware blocks** available to both L1 arms, their documented interfaces and
high-level resource and timing estimates, including assumptions about memory, control and communication.
These estimates inform algorithm choices; they are not claims of cycle-accurate feasibility. Record missing
functions, possible new blocks and tentative bitwidths without requiring a bit-exact model.

The L0 package returns multiple candidates, reproducible floating-point models and configurations, training
results, proposed output representations, architectures and block mappings, resource/timing estimates and
assumptions. Preserve
promising diversity rather than pruning prematurely on approximate costs; both L1 arms may revisit L0
algorithms and mappings. This is a wireless agentic DSE result in its own right: compare algorithm quality,
hardware-informed tradeoffs and failure modes under overlap, multipath and changing loads, independently of
whether Waveflow later helps. Acknowledge Jakob Hoydis's relevant work on AI and wireless systems as context
for a possible collaboration, without attributing this proposal or unverified results to him.

### L1: two matched implementation arms

Starting from the same L0 package, design brief and candidate access, run:

1. **Strong blocks baseline**: the agent has the shared block RTL or Vitis implementations and
   characterizations, and may use its own analytical or event/scheduling models, agent-built simulators,
   synthesis, HLS and XSI as useful. It may also create new blocks.
2. **Waveflow**: the agent has the same resources and tools, plus a calibrated, composable Waveflow model
   and pysim; it too may create blocks. Model composition and integration are part of the work, not assumed
   free or automatically correct.

Use the same agent/model, prompts or equivalent design brief, compute and tool access, and total effort
budgets, with matched tasks and seeds. Freeze the shared block versions, characterization and starting
artifacts for a comparison, not the set of allowable designs. Both arms can change algorithms, schedules,
mapping and blocks, and choose their own search strategy. Charge each arm for its modeling, calibration,
new block development, integration, synthesis and tool use against the same budget rules. In particular a
new block has no free trustworthy Waveflow model: build and calibrate one within the arm's budget, or report
the missing model and uncertainty. Record shared preparation separately from marginal study cost.

Optimize each algorithm under common resource constraints, rather than comparing one unoptimized mapping
per family. Examine varying sources and iterations, acquisition and tracking schedules, sharing, buffering
and latency tails under bursts. Each arm submits its chosen design, bit-exact golden, fixed-point formats
and arithmetic specifications, RTL or a reproducible HLS-to-RTL build, mapping and interface adapters,
predictions with assumptions, and an itemized cost and exploration history. An arm that cannot produce an
implementation within budget submits its best artifacts and failure reason; infeasibility is an outcome,
not an excluded run.

### L2: independent lab evaluation

The independent lab evaluates both submissions with the same standardized interface, measurement points and
testbench, without allowing agents to alter the evaluator or scoring. Check RTL outputs against each
submission's bit-exact golden, and measure functional accuracy against held-out truth and the golden, as well
as timing, deadlines, throughput and resource use. Exercise long traces with tracks, queues, variable work and
bursts, not just isolated frames. Compare under the same device, clocks, tool versions, constraints and
synthesis/implementation flow; report actual achieved timing and area, plus synthesis and implementation
costs. Account for failed builds, mismatches and timeouts. Neither arm's own simulator or testbench is the
ground truth.

## Reproducible phase packages and evaluation contract

Build Kaggle-style packages, with versioned code, environments, configuration, seeds and executable
instructions, for each phase. Provide common training data and a public, **untimed PyTorch testbench** for
algorithm iteration. Publish metrics and scoring before the study; retain separate hidden held-out scenes,
traces and truth for the independent evaluator. Split by scene and trace as appropriate to prevent leakage,
including for learned models. Candidates and designs are selected on training data, not held-out scores.

Expose the common hardware contract already in L0: a documented interface, framing, handshake, clock,
backpressure and the exact arrival-to-commit measurement boundaries, plus an XSI testbench skeleton. These
are design information, not permission to run Vivado/XSI in L0. Specify frame IDs, ordering, reset, invalid
or empty results and how inputs, outputs and delayed track updates associate with frames. At L1 submission,
provide a small machine-readable mapping manifest plus explanatory text mapping model inputs and outputs to
RTL ports, including tensor shapes, element order, fixed-point formats and frame association. The adapter
must preserve this contract for either arm; make build commands and dependencies reproducible.

Provide a working small end-to-end toy golden and buildable RTL or HLS example illustrating the manifest,
adapter and testbench; make an XSI run available if infrastructure permits. Verify its build and, where
available, execution before releasing the package. It demonstrates the contract, not the full study's
performance. These assets are deliverables to create, not existing capabilities assumed by this proposal.

The output contract supports individual bin matrices and piecewise-constant frequency intervals, with
updates over time. Specify matrix representation and quantization, interval endpoints, frame association,
update atomicity and effective time, reset and the default before the first update (for example identity).
The decoder expands updates into the same per-bin operator for both arms. Count all transmitted bits,
including boundaries and metadata; define buffering, backpressure and how partial, late or invalid updates
are handled. The PyTorch evaluator uses the same decoding semantics; it reports untimed quality in L0 and
uses timestamped output events from simulation or RTL for timing-aware scoring in L1 and L2.

## Comparison and possible contributions

Pre-register resource and deadline constraints, task instances, seeds, budgets, evaluation protocol and
selection rule. Repeat matched runs as resources allow and report variability, not just the best seed. For
both arms report feasible implementation rate, held-out wireless quality, area and achieved timing,
throughput, deadline misses and latency distributions (including tails), and accuracy versus truth and
bit-exact golden. Also report candidate coverage, exploration and integration effort, tool/compute use,
build and validation failures, and predictions versus L2 measurements with calibration error and uncertainty.
Separate shared L0, datasets, common blocks and package preparation costs from each arm's marginal L1 work
and independent L2 costs; disclose amortization assumptions. Equal budgets do not imply equal numbers of
evaluated candidates.

The central hypothesis is that composable calibrated simulation helps the agent find and integrate better
designs for a given budget, compared with a strong baseline that can build its own models. Test it neutrally:
report ties, baseline wins, and failures as well as improvements. Assess sensitivity to calibration or a
second platform if available; FPGA rankings alone do not establish ASIC numbers. A possible second
contribution is a harmonized software-hardware description that eases integration and reduces mismatches.
Investigate and measure this against the baseline; do not assume the required end-to-end capability already
exists or credit integration effort outside the budget.

### Programmable or custom

The heavy work has a fixed shape: the per-antenna FFT and the beam-frequency map (a matrix product) are
dedicated blocks, and the GLRT is prefix sums of power and an interval search, a small streaming kernel.
Custom engines beat a programmable unit on area and throughput for these, since nothing about them changes
from frame to frame. What remains -- deflation, a signature's least-squares fit, track updates, the
acquisition / tracking schedule, a varying number of sources -- is small, irregular and low-rate, so the
first candidate for it is the processor model; L0's estimates say whether the processor keeps up.

`VecUnit` is therefore **not a common starting block**. An arm may use it for the glue, and that choice is
part of the design space the study measures. Its instruction set (`docs/guide/dsp/vecunit/isa.md`) has no
compare, maximum, select, branch or square root, so the GLRT's search, "repeat until nothing is detected" and
any argmax cannot run on it today: an arm that chooses it extends it, and accounts for the extension, its
implementation and its model against its own budget, like any new block. Characterize the common starting
blocks before L1. `VecUnit` was built for reconfigurable settings (modes or standards switched at run time,
algorithms updated after deployment, many low-rate tasks sharing one unit), where its decode and general
register file buy something.

## Workloads

From `waveflow.rfenv` (Sionna RT; the ray-traced site of the present study is the first):

- **Environments**: several scenes, from mostly line of sight to rich multipath; the site's three sectors.
- **Sources**: bandwidths from narrow to a large fraction of the band; overlapping bands; several co-channel
  sources; powers over a wide dynamic range; arrivals and departures; optionally moving emitters (where
  tracking pays).
- **Loads**: traffic (sources per block) and interference (overlap) swept.
- **The truth** per frequency and subframe: the interference-plus-noise covariance `Q`, and desired-channel
  samples or a reproducible conditional channel distribution. Also retain source directions, bands and
  powers where available for diagnostic metrics. Keep truth and held-out traces from the design agents.

### The first data (S0)

Decided 2026-12-19, for the Python golden and its bench; the rest of the list above follows once the
bench works.

- **The site and the array**: the Denver pool of the present study (`examples/aoa_detect/data/denver_pool.npz`:
  6,422 positions, three sectors, every path the solver found per position and sector, each with its
  amplitude, delay and direction of arrival), 3.5 GHz, a **4 x 4 array (16 elements)** per sector. Start
  at 16 to see how hard the problem is; a larger array is a later workload, not a change to the bench.
  The pool keeps every path, but its solver (`max_depth` 3, specular reflection and transmission, no
  diffraction or diffuse scattering) and the 40 m mast leave Denver **nearly line of sight**: from the home
  sector 95% of positions have line of sight, 85% exactly one path, the strongest path carries at least
  96% of the power in 90% of positions, and the delay spread is under 1 ns at the 90th percentile. So
  each Denver emitter is close to one frequency-flat steering vector: the easy end of the workloads.
- **More environments**: a rich-multipath scene (a denser urban or indoor scene, or a retrace with
  diffraction, diffuse scattering and a higher depth) is the second S0 workload, added shortly; no
  conclusion rests on Denver alone.
- **The observation**: **blank frames carry interference only**; no desired user transmits in `X`. The
  interference is measured there, and `G` is committed from it before users are scheduled.
- **The band**: one wideband FFT per sector over the 30.72 MHz in place of the present four channels;
  `n_fft` still open (256 or 512).
- **Signatures**: frequency-selective, built from every traced path,
  `u_k(f) = sum_p alpha_p a(theta_p) exp(-j 2 pi f tau_p)`, not the line-of-sight steering vector alone
  that the present workload uses; otherwise multipath never reaches the data (in Denver it
  barely does: see above).
- **Sources**: flat spectra on random intervals `[f1, f2]`, from a few bins to the whole band, overlaps
  allowed; powers from the paths' loss and a transmit-power range; arrivals and departures by the
  present on/off process (proposed default; mobility later).
- **The truth `Q`**: analytic, `Q(f) = sum_k P_k(f) u_k(f) u_k(f)^H + sigma^2 I`, so the oracle is exact
  and has no sampling noise.
- **Storage**: path sets and seeds; samples are generated deterministically on demand.
- **Splits**: by position (interferers held out from both arms); by scene once there is a second one.

The script: `studies/aoa_wideband/checks/feasibility.py` (`python studies/aoa_wideband/checks/feasibility.py 256`, about 3 minutes).

### Second check: detection instead of nulling (2026-12-19, floating point, Denver only)

The first check suggests nulling is a forgiving target: with 16 elements and a few interferers an extra
null costs little, so a fixed-window covariance estimate scores close to the oracle, and the winning
design is regular (Gram matrices and an inverse per bin). The alternative under discussion: **detect the
emitters and estimate their directions, bands and SNRs**, scored **per frequency bin** -- in each bin
the truth is the set of emitters active there, the estimate the set of detections whose band covers it,
compared by GOSPA (p = 1, alpha = 2, cutoff c = 10 degrees, angular distance). Splitting one emitter into
two detections then costs nothing if each bin is right; a duplicate in a bin is a false alarm. Emitters
with band-integrated array SNR under 5 dB are not in the truth, those between 5 and 15 dB (or seen
beyond +-70 degrees, near endfire, where the 4 x 4 array is ambiguous) are "don't care".

`studies/aoa_wideband/checks/detection.py`: one snapshot per bin (no time), the same emitters as the first
check, 60 scenes. Per-bin GOSPA (lower is better), miss rate, false alarms per bin:

| mean emitters | report nothing | best simple detector (per-bin greedy deflation on the beam map) | genie (bands and order known) |
|---|---|---|---|
| 1 | 1.10 | 0.78 (miss 12%, FA 0.06) | 0.55 (miss 1%, FA 0.04) |
| 3 | 2.03 | 1.98 (miss 31%, FA 0.10) | 2.14 (miss 9%, FA 0.23) |
| 6 | 4.83 | 4.96 (miss 44%, FA 0.24) | 5.74 (miss 20%, FA 0.56) |

Unlike nulling, simple detectors are far from good here: at 3 emitters they miss about a third of the
active bins, and knowing the bands cuts misses to 9%. But the numbers also show the metric is not yet
calibrated: "report nothing" ties or wins as the load grows, and even the genie loses on false alarms
(its inaccurate estimates of don't-care and near-endfire emitters count against it). Before this becomes
the bench: set the miss and false-alarm prices and the don't-care rule deliberately, add the SNR and
band-edge errors, and replace the genie by a proper reference (a bound, or an estimator given the truth's
structure).

### Fourth check: the large-scale covariance as the truth, parametric outputs (2026-12-20, Denver only)

Decided: the truth per bin is the **large-scale spatial covariance**
`Q(f) = I + sum over the paths p of the emitters active at f of P_p a(theta_p) a(theta_p)^H` -- the
small-scale phases averaged out, so `Q` depends only on transmit powers, path losses and angles, is
piecewise constant in frequency and changes only at band edges; its rank is the number of distinct
directions (emitters in LoS, paths under multipath). The data stay physical (per bin an emitter's paths
carry one symbol), so estimating a rank-k `Q` needs pooling over bins where the active set is constant
and the path phases have rotated (about `1 / delta_tau`); with a small delay spread no estimator can
separate the paths, which costs every design alike. **Outputs are parametric** -- intervals, each with
`(az, el, p)` entries -- and the scorer builds `Qhat`; an arbitrary `Qhat` would turn the problem back
into covariance estimation. Scores as in the third check, now per bin against this `Q` (normalized: 0 is
the truth's own parameters, 1 is "report nothing").

Baselines (`studies/aoa_wideband/checks/largescale.py`): **B1** pooled deflation -- the sample covariance pooled
over +-w bins, greedy grid directions (2 x 2 degrees) projected out while above a threshold, powers by
non-negative least squares; **B2** the same pooled over each true interval (what knowing where `Q` is
constant is worth). 40 scenes, one snapshot per bin, best threshold per row:

| mean emitters | B1 (best w = 2) abs ln / ln^2 | B2 (true intervals) abs ln / ln^2 |
|---|---|---|
| 1 | 0.56 / 0.26 | 0.47 / 0.18 |
| 3 | 0.55 / 0.25 | 0.40 / 0.16 |
| 6 | 0.65 / 0.33 | 0.55 / 0.25 |

Where B2's remaining error comes from (mean 3, 20 scenes, abs ln): true directions with powers fitted
from the pooled covariance, 0.07; true powers with the directions snapped to the 2 degree grid, 0.25.
**Angle precision dominates**: a 1 degree error on a strong emitter leaks well above the noise. The
headroom over B1 is in finding the intervals (0.55 to 0.40) and above all in off-grid refinement (0.40
toward 0.07) -- data-dependent work per detected direction.

### Third check: detection scored by covariance reconstruction (2026-12-19, Denver only)

Instead of GOSPA, rebuild `Qhat = sigma^2 I + sum_k p_k a_k a_k^H` from the reported directions and
per-element INRs and compare it with the true `Q`, both **averaged over a resource block** (16 bins here):
per bin one emitter is rank 1 even with multipath (every path carries the same symbol), and its paths
decorrelate only when averaged over a bandwidth of about `1 / delta_tau`, so the truth is averaged over
the block the detector pools over. Emitter or path then does not matter: whatever reproduces the energy
scores. With `lambda_i` the eigenvalues of `Q^-1 Qhat`: `sum ln^2 lambda_i` (the squared affine-invariant
Riemannian distance), `sum |ln lambda_i|`, and the Gaussian KL `tr(Qhat^-1 Q) - log det(Qhat^-1 Q) - N`;
each normalized so that 0 is exact and 1 is "report nothing". `studies/aoa_wideband/checks/covscore.py`, mean 3
emitters, 60 scenes:

| reported | ln^2 | abs ln | KL |
|---|---|---|---|
| true strongest-path angles and powers | 0.02 | 0.04 | 0.001 |
| best simple detector (per-bin deflation on the 2 x 4 degree grid) | 0.26 | 0.66 | 0.001 |
| genie (bands and order known, same grid) | 0.32 | 0.66 | 0.004 |

- **KL is unusable**: a miss costs about the INR, so "nothing" is dominated by the strongest emitters and
  everything else rounds to 0.
- **ln^2 and abs ln separate designs**, are symmetric between misses and phantoms (both cost
  `ln^2(1 + INR)` or `ln(1 + INR)`), and weight weak components down smoothly. abs ln reads as a total dB
  error and is less dominated by strong emitters; report both.
- **The headroom is large and is in precision**: an exact description scores 0.04, grid detectors 0.66
  even when the bands are known. Off-grid angle refinement and power estimation -- the plan's refinement
  step -- are what the metric rewards. "Report nothing" can no longer win.

### First check (2026-12-19, floating point, Denver only)

Sector 0, `n_fft` = 256, 40 scenes; emitters Poisson with mean 3 from positions with a path to the
sector, band width log-uniform from 4 bins to the band at a uniform start, transmit power uniform over 5
to 30 dBm spread over the band; the metric above on a 31 x 5 x 8 grid (azimuth, elevation, SNR).
43% of the bins hold interference; its per-element INR has median -0.7 dB and 90th percentile 26 dB.

| `G` | regret on interfered bins (b/s/Hz; oracle 4.51) |
|---|---|
| `I` (no suppression) | 1.23 |
| sample covariance, 1 snapshot, pooled over +-32 bins, loaded | 0.34 |
| the same, 4 snapshots | 0.18 |
| the same, 16 snapshots (+-8 bins) | 0.09 |
| the same, 64 snapshots | 0.05 |

Suppression is worth about a quarter of the capacity on interfered bins, so the problem is real. But in
near-LoS Denver a fixed-window pooled sample covariance already recovers 70 to 85% of it with 1 to 4
snapshots: one snapshot of a rank-1 interferer gives its direction. The headroom for better algorithms
is the remaining 0.2 to 0.3 b/s/Hz at few snapshots, mostly at band edges (the best fixed window is wide)
and from weak interferers. Rich multipath, more emitters and the output-bandwidth constraint should widen
it; check each before relying on it.

## The metric

The primary wireless metric is **receiver capacity and regret**, rather than source-matching accuracy. For
a frequency and subframe, let `Q` be the true positive-definite interference-plus-noise covariance, `h` the
desired channel including the specified desired-signal power, and `G` the committed Hermitian beamforming
gain operator. The receive beam is `w = G h`; its interference-limited SNR and capacity are

    gamma(G, Q, h) = |h^H G h|^2 / (h^H G Q G h)
    C(G, Q, h) = log2(1 + gamma(G, Q, h)).

Here `G` is an inverse-covariance-like **beamforming operator**, not the whitening transform itself:
if `W = Q^(-1/2)` whitens the signal, matched filtering after whitening yields `G = W^H W = Q^(-1)`.
The oracle beam uses `G = Q^(-1)`, with `gamma_oracle = h^H Q^(-1) h`.

**`G` is chosen before `h` is known.** It is computed from blank frames that hold interference only,
before users are scheduled or their channels estimated, so it cannot be tuned to one user: it has to
suppress every strong interferer anywhere a user might be. The score is therefore the capacity
**averaged over the users `G` may serve**, with the SINR capped where real receivers stop gaining
(self-noise, the highest MCS; about 25 dB in most systems):

    C(G, Q, h) = log2(1 + min(gamma(G, Q, h), gamma_max)),   gamma_max = 25 dB
    Cbar(G, Q) = E_h[ C(G, Q, h) ]

and the capacity regret is `Cbar(Q^(-1), Q) - Cbar(G, Q)`. The desired users, decided 2026-12-19:

- `h = sqrt(snr) a(phi, theta)`, a line-of-sight steering vector of the 4 x 4 array, the same at every bin;
- **azimuth** `phi` uniform over the 120-degree sector; **elevation** over -13 to -0.5 degrees (the
  present workload's range for users on the ground seen from the 25 m mast);
- **SNR per element**, before beamforming, uniform in dB over **-15 to 20 dB** (about -3 to 32 dB after
  the array's 12 dB; the cap trims the top).

The expectation is a **fixed quadrature** over azimuth, elevation and SNR, published with the bench and
the same for every design: the score has no sampling noise. Report the regret per SNR slice as well as
the mean. A ray-traced `h` is a possible secondary score.

`G = Q^(-1)` stays optimal: it maximizes `gamma` for every `h` at once, and the cap is monotone, so the
regret is never negative. With the cap the optimum is no longer unique (any `G` reaching `gamma_max` for
an `h` ties there); the regret is still exact. `gamma` is unchanged by `G -> cG`, so arms need not agree
on a normalization, only on the encoding. The cap is not differentiable at `gamma_max`; that does not
matter for scoring, and a method that trains on it may use a smooth cap for its own loss.

Specify the frequency/subframe weights before the study; use the same held-out traces for each design. Define how `Q` is obtained and its covariance averaging
interval, numerical precision and the treatment of invalid or zero-output beams in the evaluator, rather
than silently dropping them. The instantaneous-truth oracle is an upper bound, not a causal implementable
estimator.

For timed evaluation use the latest fully committed `G` applicable to each bin at the subframe being
scored, against **that subframe's true `Q`**. Thus delayed updates, queues and stale estimates affect
capacity. The **blank-frame period** -- how often interference is measured -- is a parameter of the bench
with one default: `G` from one blank frame serves until the next, so interferers arriving or leaving in
between cost capacity. L0's floating-point results are explicitly untimed estimates, not measured hardware performance.
Report mean capacity and regret, a lower-tail capacity (such as the fifth percentile), and performance
under bursts and near band edges. Compare with the oracle, no suppression (`G = I`), and a practical
sample-covariance/shrinkage estimator under the same observations and output constraints.

Output granularity is a design variable: individual bin matrices, piecewise-constant intervals and
change-only updates may trade quality for response bandwidth. Sweep a common response-bandwidth budget and
plot capacity regret against transmitted bits per second. Report update latency, storage and downstream
matrix-application cost as well as boundaries, metadata and matrix payload; count any support for a
representation in the hardware and comparison budget. Intervals are not assumed optimal, since `Q` may vary
within a source's band.

For source-producing algorithms, **GOSPA** (Rahmathullah, Garcia-Fernandez and Svensson, FUSION 2017) and
per-bin occupancy are optional diagnostics, not required outputs or the primary objective. If used, fix
GOSPA's angle/band distance scaling, parameters and cutoff before L0. Compare held-out capacity against
truth, bit-exact against floating-point results, and RTL against the bit-exact golden; report implementation
errors separately from delay-induced capacity loss.

## What Waveflow already has for it

| step | block | where |
|---|---|---|
| the per-antenna FFT | `SsrFft` | `waveflow/dsp/ssr_fft/`, `docs/guide/dsp/ssr_fft/` |
| the beam-frequency map (a matrix product) | the systolic engine | `waveflow/linalg/`, `docs/guide/dsp/systolic/` |
| arithmetic for least squares, deflation, tracking | the processor model first; custom kernels or (optional, extended by the arm) `VecUnit` programs | `waveflow/cpu/`; `waveflow/vecunit/` |
| track management, scheduling | the processor model | `waveflow/cpu/` |
| the workloads | Sionna RT | `waveflow/rfenv/`, `examples/rt_sounder/` |
| the design study, the replay, agents | the DSE harness | `examples/aoa_detect/dse/`, `studies/dse_cg/` |

These are starting points, not a claim that all required functions, characterizations or complete mappings
exist. Identify and validate the actual shared implementations and cost data before the comparison. Where
the right design needs something missing, an arm can propose and build it following the repository's
extension process (`AGENTS.md`), with its cost recorded.

## Stages

0. **Prepare**: read the method and Ali Rasteh's code if available; reproduce its 1-D results. Define
   workloads, train/held-out splits, metrics, common hardware constraints, blocks and characterization.
   Build the phase packages and toy interface example; specify budgets and independent evaluation.
1. **L0 algorithms**: run the shared floating-point PyTorch study, including partitioning experiments and
   baselines, with high-level hardware estimates. Publish the diverse candidate package and wireless results.
2. **L1 implementation study**: run both matched arms, exploring numerics, architecture and scheduling, and
   submit their implementation packages or documented failures.
3. **L2 independent evaluation**: build and test both arms' submissions on the same lab flow and hidden
   traces, compare predictions to measurements, and report costs, uncertainty and negative results.

## For a collaboration at scale (NVIDIA)

Natural pieces for a collaborator with large agentic and GPU resources:

- **Environments**: many Sionna RT scenes and source populations (GPU), and their traces.
- **The algorithm study (L0)**: agents explore covariance estimation, partitioning and algorithm settings
  across environments and loads, using PyTorch and receiver capacity with shared hardware-informed estimates.
- **The implementation study (L1/L2)**: matched agentic arms, possibly using the live backend of
  `plans/agentic_dse_at_scale.md`, and independent lab evaluation of their submitted designs.

Agree on ownership of the workloads, common block characterization, interface, packages and independent lab
before execution. Shared preparation is reported separately from the arm budgets.

## Open questions

- Which algorithm families enter the shared exploration, and who owns the learned ones.
- Whether the processor keeps up with the glue at the target rates (*Programmable or custom*), from L0's
  estimates.
- The matched arm budget, replication count, resource constraints and independent lab infrastructure.
- The common block versions, characterization coverage, interface and toy XSI infrastructure.
- `n_fft` (256 or 512) for the one wideband FFT per sector over 30.72 MHz.
- The blank-frame period's default.
- Whether sources move (they come and go by the on/off process in S0).
- Under multipath, whether `U` holds one steering vector per source or a mixture (one angle to refine, or
  several).
- The partitioning problem (above).
- The fixed-point formats, selected and validated in L1.
- The frequency/time weighting and invalid-output policy for capacity scoring; the quadrature's grid;
  the output-bandwidth budgets, matrix encoding and downstream application cost model. (The
  desired-user distribution and the SINR cap are settled: *The metric*.)

## Not in scope

The present study's paper (`site_study.md`) stands as it is; this is a separate study.
