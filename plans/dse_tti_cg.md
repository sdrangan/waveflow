# Plan: CG whitening per TTI on shared systolic and vector units -- architecture exploration in Sionna and pysim

**Status: written 2026-12-04, not started; the user's answers to Section 8 folded in the same day (T8-T12).** From a conversation with the user (cloud session
`session_01HnWt84WpDQCZEYFCciU8ji`, branch `ccr-afb17ab3-pm89ag`). It **revives** the CG study of
`plans/dse_matrix_sched.md` (E0 and E1 done, PR #341; E2 never started) with a new framing of the
timing, and replaces that plan's next step. **The first step is Phase A: architecture exploration with
the workload from Sionna and the engines in pysim**, before any new HLS or RTL.

**For the agent picking this up:** read this whole file, then `plans/dse_matrix_sched.md` Sections 1, 3,
5, 7 and 7a (the earlier framing, the fairness rules, pysim's preconditions, and the B1 engine as built).
The user's answers are quoted as decisions (T1...); do not re-open them without asking. Where this plan
says *proposed*, it is a recommendation awaiting the user.

## 1. Why the earlier framing stalled, and why this one does not

`plans/dse_matrix_sched.md` framed the problem as one 5 ms window: a list of whitening jobs, a deadline,
the unfinished tail discarded. The user found it **not delay sensitive enough** for a timed simulation to
matter: the jobs requested in TTI `n` are needed only at TTI `n+2` or `n+3`.

The user's reframing (2026-12-04): the delay does matter, through throughput and resources together.

- **Throughput forces a rate.** On average the engine must finish one TTI's jobs within one TTI, or the
  backlog grows without bound. With uniform jobs at the minimum resources, TTI `n` completes in `n+1`.
- **The slack is only 2-3x.** With resources provisioned at the average load, a miss needs a run of TTIs
  whose work adds up to about 2-3 TTIs of backlog. Provisioning above the average misses less, but wastes
  resources most of the time. So **delay against throughput against resources** is a real trade-off:
  the answer is a tail (the miss rate at given resources), and the backlog carries from TTI to TTI.
- **The engine is a re-entrant line, not a pool of independent servers** (Section 3). Even without memory
  contention, a job's time depends on what else is in flight.
- **The channels may come from external memory**, with contention there too (Section 3, the slot store).

So the study asks: **for a target miss rate (or SINR loss) under realistic traffic, what is the cheapest
architecture, and what run-time policy gets it there?** Answering needs thousands of timed TTIs per design
point, which RTL cannot give and an untimed model cannot score.

## 2. Decisions so far (user, 2026-12-04)

| | decision |
|---|---|
| T1 | **The unit of time is the TTI.** The jobs requested in TTI `n` are due at TTI `n + D`, `D` = 2 or 3 (a parameter). The engine is never drained between TTIs. |
| T2 | **The engine alternates between a vector unit and systolic arrays.** A CG job visits them in turn every iteration, and the units are **pipelined across jobs**: the vector unit works on one job while an array works on another. |
| T3 | **Channel estimation runs on the same units, as jobs.** The channels come from a **power algorithm for a low-rank matrix factorization**: also alternating matrix products (arrays) with normalization (vector unit). |
| T4 | **A pool of systolic arrays is in scope**, each product going to whichever array is free. (The rough count in Section 3 says the load uses them.) |
| T5 | **Out-of-cell interference, frequency dependent**, is part of the scenario: relevant to today's spectrum-sharing research, and it raises the load (whitening per sub-band), so the study can fill several units. |
| T6 | **The systolic core is being changed** (`plans/systolic_core_v2.md`, branch `lab/systolic-core`). Its calibrated costs are taken **after** that work; until then Phase A uses timing models as parameters, and its numbers are provisional. |
| T7 | **The first step is architecture exploration in Sionna and pysim** (Phase A). |
| T8 | **Channel estimation is a power method that finds the directions of arrival** from the channel estimates of several SRS occasions (the dominant spatial subspace of their sample covariance). **It is to be experimented with first, especially in rich multipath** (step A2a). |
| T9 | **The numerology of a standard 3.5 GHz deployment:** n78, 30 kHz SCS, 100 MHz carrier, 273 PRBs (3,276 subcarriers), 0.5 ms slot (the TTI), TDD. *Proposed:* a DDDSU-type pattern (DDDDDDDSUU as the alternative); to confirm. |
| T10 | **A miss reuses the set's previous matrix** (stale); with none, no whitening (D3). *Read from the user's "yes"; to confirm.* |
| T11 | **Where the channels and slots live** (on chip, external memory) is decided in the architecture planning, once the parameters are concrete. |
| T12 | **The interference model** (how many interfering sites, what occupies part of the band) is decided later. |

Carried over from `plans/dse_matrix_sched.md` unless the user says otherwise: **D1** (pre-silicon: no
hardware in the loop), **D4** (the closest computed superset of an RB's user set, by a fixed rule), **D6**
(the scheduler sees each user's SNR and the channel correlations), **D8** (the matrix scheduler runs on the
A53 model, and its run time counts). **D3** (a miss means no whitening) and **D5** (partial solves are
discarded) are replaced by T10: a miss reuses the set's previous matrix. **D7** (a 5 ms window) is replaced by T1.

## 3. The engine: a re-entrant line on shared units

### The jobs

- **Whitening (CG) job:** for a user set `S` and a sub-band `b`, `t` iterations of CG on
  `(I + H Hᴴ) X = B` in the factored form, `H = Ĥ(S, b)` (`N_rx × m`, `m = 8·|S|`), `c` right-hand sides
  (`plans/dse_matrix_sched.md` E0). Per iteration: `T = Hᴴ D` and `S = D + H T` on arrays, then the norms,
  `dᴴs`, two divides and three axpys per column on the vector unit.
- **Channel-estimation job (T8):** a power (subspace) iteration finding a user's directions of arrival
  from the channel estimates of several SRS occasions: a product with their sample covariance on an array,
  then normalization (and orthogonalization at rank > 1) on the vector unit, a few iterations. Its rank and
  iteration count come from step A2a; in rich multipath both may grow and vary by user, which makes the
  job's service time data-dependent.
- **Precedence:** a CG job for TTI `n` can start only once the channel estimates it uses are done.

### Why its timing is not simple, even without memory contention

1. **A job alone leaves a unit idle.** While one job is on the vector unit, the arrays wait unless another
   job is ready. Throughput depends on the jobs in flight, which on-chip **slots** bound (each holds a job's
   `H`, `D`, `R`, `X`). Slots are a resource knob; latency grows with the jobs sharing the units.
2. **The bottleneck moves with the set-size mix.** Array work per iteration scales with `m`; vector work
   (about `5·N_rx·c` element operations) does not. Rough count at `N_rx = 64`, `c = 8`, 128-bit words:
   at `m = 32` the arrays take ~1,000+ cycles an iteration against ~500 on the vector unit (E1's dedicated
   worker agrees: 1,164 of 1,719 cycles were the product); at `m = 8` the arrays take ~250-300 and the
   vector unit is the bottleneck. Channel-estimation jobs have their own ratio. **A back-of-envelope estimate,
   to redo with the calibrated models after T6.**
3. **The service order matters.** Which waiting job a free unit takes (first come, earliest deadline,
   nearest to finishing) changes the latency and can change stability: re-entrant lines can be unstable
   below their nominal capacity under sensible-looking priority rules (the Lu-Kumar and Rybko-Stolyar
   networks). Not monotone, and independent of memory.
4. **Precedence and bursts.** Channel estimation creates dependencies, and if SRS is periodic, bursts of
   work every few TTIs.
5. **Fixed costs per visit overlap under load.** Each visit pays the array's fill and drain, the stream
   handoff and the dispatcher's decision cycles; for small `m` they are a large share, and with jobs
   interleaved one job's fill hides under another's drain. A per-job cycle count measured alone misses this.

A baseline can model all of this with its own discrete-event simulator and calibrate it against RTL; that
is real work and easy to get subtly wrong. Pysim gives it built from the blocks and calibrated. That is the
comparison a later agent study (Phase D) measures.

### The pool and the slot store

With a pool of arrays, a job's data cannot stay inside an array: `SystolicEngine` streams its operands with
each command, so each visit re-sends `H` from the job's slot (about 500 words a product at `m = 32`, two
products an iteration). **The slot store's read bandwidth is the shared resource** -- the contention the
user named, on chip and controllable (banks, port width), or in external memory if the channels are kept
there. Fixed array-to-vector-unit pairs keep `H` resident and avoid it, at the cost of flexibility.

### Architectures to explore (proposed)

| | architecture | what it tests |
|---|---|---|
| B1 | the pool of dedicated CG workers, as built (`examples/cg_pool/`) | the calibration point already measured at RTL: the reference |
| P | fixed pairs: `K` units, each one vector unit with its own arrays, `H` resident | re-entrance inside a unit; no shared bandwidth |
| R | a re-entrant pool: `N_a` arrays behind a `StreamDispatch`, `N_v` vector units, a slot store of `N_s` slots with `B` banks, a router sending each job to its next visit | the full problem: the ratio `N_a : N_v`, slots, banks, the service order |
| R+X | R with the channels (and possibly the slots) in external memory, through the memory read adaptors | memory contention on top |

The blocks for R exist: `SystolicEngine`, `VecUnit`, `StreamDispatch`, `StreamArbiter`, `StreamDemux`
(`docs/guide/systems/shared_kernels.md`, *A pool of workers*; the `waveflow-shared-kernel` skill). New: the
slot store, the per-job router (next visit by the job's state), and a power-method program for the vector
unit.

## 4. The scenario: Sionna

Built on the Denver scene (`examples/data/denver/`: one site, three sectors, ten UEs a sector, 3.5 GHz,
frequency responses on a band's grid) and the LTBF receiver (`plans/ltbf_dse/ltbf_dse.md` Section 1.1;
`examples/ltbf_cg_mem_dse/`).

- **Out-of-cell interference, frequency dependent (T5).** Add interferers outside the serving site: one or
  two more sites in the same scene, traced with `waveflow.rfenv` (Sionna RT; `pip install -e ".[sionna]"`,
  a CPU is enough), whose UEs occupy **only part of the band** -- a neighbour's scheduled RBs, or a sharing
  user (another operator, an incumbent) on some sub-bands. The interference covariance then differs by
  sub-band, so whitening is per `(S, b)`: the number of sub-bands `N_b` multiplies the load.
- **Numerology (T9).** n78, 30 kHz SCS, 100 MHz, 273 PRBs, 0.5 ms slots, TDD. The Denver helper's default
  band (792 subcarriers at 120 kHz) is replaced by this grid (`channel()` takes any `freqs`). **TDD makes the
  load bursty by itself:** SRS and uplink data come only in uplink slots, so the jobs arrive once every few
  slots, and the engine has the downlink slots to catch up.
- **Time.** A run is a sequence of TTIs (slots). The channel evolves by each path's Doppler (the `PathSet` keeps it);
  the Denver drops hold two snapshots 10 ms apart, enough to check the evolution. SRS arrives on its period.
- **Traffic and the user scheduler.** A proportional-fair scheduler in Python, per TTI, over bursty arrivals:
  it gives the user sets per RB and so the candidate sets, which persist and correlate across TTIs. That
  correlation is what makes the load bursty.
- **Accuracy.** The SINR loss of each RB against a genie that has every actual set's exact matrix on time.
  An RB whose matrix missed its deadline pays as Section 8, item 3 decides.

The untimed chain (numpy; Sionna only to trace) gives, per TTI: the jobs (type, sizes, iterations,
precedence), and the SINR for any set of jobs that complete in time. **Everything timing-dependent is a
function of which jobs finish by their deadline**, so the untimed chain and the timed engine can be run
separately and joined afterwards (as E2's "deadline applied afterwards").

## 5. Phases

### Phase A (first): architecture exploration in Sionna and pysim

| step | what | done when |
|---|---|---|
| A0 | The open items of Section 8 answered by the user | the answers recorded here |
| A1 | **The scenario.** Interfering sites traced in the Denver scene; partial-band occupancy; the TTI sequence with Doppler evolution and periodic SRS; the proportional-fair scheduler | a run of 1,000 TTIs produces per-TTI user sets and channels; the interference visibly differs by sub-band |
| A2a | **The direction-of-arrival experiment (T8).** The power method on the channel estimates of several SRS occasions, against the traced paths' true arrival directions and against an exact eigendecomposition, **over scenes from line of sight to rich multipath** (the Denver drops' LoS and NLoS users, angular spread, number of significant paths). Measured: the subspace error and the SINR loss of the whitening built on it, against the rank, the iterations, the number of SRS occasions and the users' speed (staleness). Expected: in rich multipath the dominant eigenvalues are close, so the power method converges slowly (its rate is the ratio of the (r+1)-th to the r-th eigenvalue) and a higher rank is needed | per scene class, the rank and iterations that reach a loss target, and how they vary by user: the channel-estimation job's size distribution for A3. If the method fails in rich multipath at any affordable rank, stop and report: the job's form changes |
| A2 | **The untimed algorithm.** Channel estimation by the power method; the CG whitening per `(S, b)`; the closest-superset rule; the miss rule; the genie and the SINR loss. Brackets: every job on time (upper), none (lower) | the brackets over held-out runs; the loss from a miss large enough to matter (else the study is weak: stop and report) |
| A3 | **The load.** Per TTI, the job list with each job's array and vector work (from op counts), its precedence and its deadline; its statistics: mean, variance, correlation across TTIs, the set-size mix | the load's distribution, and the provisioning a naive average-rate estimate gives |
| A4 | **The engines in pysim**, B1, P, R (and R+X if A0 says so): composites of the existing pysim blocks, each unit with a **flat timing model** -- numbers from the golden, cycles from a timing model given as a parameter (`plans/dse_matrix_sched.md` Section 7, item 6; the FFT's flat pysim, `docs/guide/dsp/ssr_fft/timing.md`). The systolic timing parameterized until T6 lands; the vector unit from `VecTiming` (`waveflow/vecunit/calib.py`); the stream blocks from `waveflow/streams/timing.py` | B1's pysim reproduces E1's RTL cycles (7,663 a job at `m = 32`, `t = 4`; the pool within 0.4%); every engine runs 10,000 TTIs in minutes; the fast pysim equal to the full one on a short run |
| A5 | **The exploration.** Per architecture: miss rate and SINR loss against resources (arrays, vector units, slots, banks) at `D` = 2 and 3, under two or three service orders, over the load of A3 | the frontier per architecture; whether the ratio `N_a : N_v`, the slots or the service order change the answer (non-monotone knobs found, or not) |
| A6 | **How wrong the simple estimate is.** The baseline's proxy (per-job cycles from the op counts × a queue of servers, or the agent-written simulator it implies) against pysim, on the miss rate near the frontier | the proxy's error in miss rate and in the resources it would choose. If it is within the noise, the study's premise fails: stop and report |

**Phase A's provisional status (T6):** its systolic costs are parameters. Its findings that survive a
change of those parameters (which architecture, which knobs matter) are the result; its numbers are re-run
once the systolic core v2 is calibrated.

### Phase B: build the chosen architecture

The engine A5 picks, in HLS: the slot store, the router, the power-method program, each block alone in its
harness, csynth, then RTL. RTL gates on a few TTIs with high backlog (where contention bites): X bit-exact,
the same jobs on time, completion cycles within 5% (`plans/dse_matrix_sched.md` E2's gate). The timing
models refit in context (`plans/osfb_pysim_fidelity.md`: every task in the loop timed, each block calibrated
on the engine's own patterns).

### Phase C: the measurements

`plans/dse_matrix_sched.md` E3 at the chosen architecture: build, calibration, simulation and accuracy costs,
with the tool version next to every number (Vitis / Vivado 2025.1). The tail is measured in pysim only; RTL
confirms the means.

### Phase D: the agent study

`plans/dse_matrix_sched.md` Sections 4-5 and Phases 4-8: S1 (the policy on fixed hardware), S2 (co-design),
the arms, the fairness rules, and the harness of `examples/dse_cg/`. The task text in `sdrangan/waveflow-eval`.
To be re-planned after Phase A.

## 6. What exists, and what is new

- **Exists:** the Denver scene and its channel helpers (`examples/data/denver/`); the LTBF chain
  (`examples/ltbf_cg_mem_dse/`); the CG golden (`waveflow/linalg/cg.py`, `examples/cg_pool/cg_golden.py`);
  B1 at RTL (`examples/cg_pool/`); `SystolicEngine` and `VecUnit` with pysim; CG as a `VecUnit` program
  (`examples/vecunit_cg/`); `StreamDispatch`, `StreamArbiter`, `StreamDemux` with timing models; the A53
  model (`waveflow/cpu/`); the DSE harness (`examples/dse_cg/`).
- **New in Phase A:** interfering sites and partial-band occupancy; the TTI sequence and the scheduler;
  the power-method channel estimation; the per-TTI job generator; flat timing modes for `SystolicEngine`
  and the `VecUnit` CG and power programs; the engines P and R in pysim (slot store and router as pysim
  modules first).
- **Risk:** `VecUnit`'s pysim runs the instruction interpreter, ~7.4 ms a CG job. Without the flat mode a
  10,000-TTI run is hours. The flat mode is A4's first piece, proved equal to the interpreter-backed pysim.

## 7. Where an agent study gets its advantage (to check in A6)

The simple estimate is good when units are independent and service times are fixed. This problem breaks
that in four ways, each measured in A5-A6: re-entrance and the service order; the set-size mix moving the
bottleneck; precedence and SRS bursts; and the slot store's (or external memory's) bandwidth. If none of
them moves the miss rate beyond the proxy's noise, Phase D is not worth running on this problem.

## 8. Open -- to settle with the user before A1

Answered 2026-12-04: channel estimation (T8), numerology (T9), a miss (T10); deferred: where the channels
and slots live (T11), the interference model (T12). Still open:

1. **The TDD pattern** (T9): DDDSU or DDDDDDDSUU, and the SRS period.
2. **Sizes:** sub-bands `N_b`, antennas, users a cell, the largest set, SRS occasions a DoA estimate uses;
   the target clock (250 MHz on the xczu48dr, as before).
3. **A visit's granularity** (a Phase A knob, and a question for the systolic core v2): both of a CG
   iteration's products, `T = Hᴴ D` then `H T`, use `H`. **One product a visit** lets each go to any free
   array but streams `H` from the slot store twice an iteration; **both products in one visit** loads `H`
   once (half the slot-store traffic, likely the shared bottleneck) but holds the array longer. The second
   needs an array that keeps an operand across two commands, which depends on T6.
4. **The channel-estimation cadence:** every SRS occasion, or less often (a DoA changes slowly); per
   sub-band or wideband. A2a informs it.

## 9. Files to read

- `plans/dse_matrix_sched.md` -- the earlier framing, the preconditions (Section 7), B1 as built (E1), the
  arms and fairness (Section 5), the conclusions in Section 11.
- `plans/ltbf_dse/ltbf_dse.md` Section 1.1 (the algorithm), `examples/ltbf_cg_mem_dse/`.
- `examples/data/denver/index.md`, `docs/guide/rf/rfenv/`.
- `docs/guide/systems/shared_kernels.md`, `docs/guide/streams/dispatch.md`, the `waveflow-shared-kernel` skill.
- `docs/guide/dsp/systolic/`, `docs/guide/dsp/vecunit/timing.md`, `docs/guide/dsp/ssr_fft/timing.md` (the
  flat pysim), `plans/systolic_core_v2.md`.
- `docs/evaluation/sim_speed/` (what pysim and RTL cost).
