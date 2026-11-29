# Plan: the emitter example's devices at RTL -- each built, in its harness, calibrated; then the whole

**Status: READY for the lab machine, 2026-11-28.** A long plan, for a run with little contact with the
user. Written in the cloud planning session for `docs/examples/aoa_detect`. The pysim models every
part must match are in `examples/aoa_detect/` (`capture.py`, `units.py`, `controller.py`, `system.py`,
`ring.py`, `schemas.py`, `golden.py`); what the study found and the design to build are in
`docs/examples/aoa_detect/results.md`.

**For the agent picking this up:**
- Use the same rules as `plans/bram_window_port_b.md`. Read this file and each part's *Read first*.
  Each part goes on its own branch from `origin/main` (`lab/aoa-<part>`). Commit and push after each
  stage. No merge or PR unless asked. Use the venv. Put the tool version (2025.1) next to every
  measured number. Stop after two hypotheses on a failure. Never loosen a tolerance.
- **Do not stop between parts.** After each part, write its *Record* section at the end of this file
  and push. Then start the next part from `origin/main` (pull first: the cloud session merges finished
  parts).
- If a part is blocked on a decision only the user can make, record the question in the Record and go
  on to the next part.
- Before any HLS body, read `docs/guide/vectorization/hls/loop_optimization.md` and load the
  `waveflow-kernel-hls` skill. Before any device, load `waveflow-device`. Before the system, load
  `waveflow-system`.
- Never pack words by hand: use the schemas and the generated array utilities.
- Where this plan proposes a form and the code shows a better one, choose it and write down why.

**The design to build** (`results.md`):
- one ring bank of 512 bits, so a 512-bit bus;
- the ring's windows and the header memory as views of the front end's one slave adaptor;
- catch-up notifications;
- R = 8 ring slots and 16 credits;
- two systolic and two vector units.

Every gate below is at that point unless it says otherwise, with `n_banks=4` as a second case where
noted.

## Order

| Part | What | Plan |
|---|---|---|
| 0 | Finish `plans/stream_width_and_views.md` Stages 4–5 (its docs, its Record) on `lab/stream-width-views` | that plan |
| A | The front end: the capture kernel's HLS (with catch-up) and its device | `plans/aoa_capture_rtl.md` |
| B | The vector unit (`CheckUnit`) and its reader: HLS, device, harness, calibration | below |
| C | The controller and the two pools (`StreamDispatch`, `StreamArbiter`): HLS, harness, calibration | below |
| D | `SystolicEngine` characterized at the systolic unit's sizes (timing only, no unit yet) | below |
| E | The whole DUT at RTL against pysim, with a stand-in for the systolic unit | below |
| F | The docs and the platform records | below |

Part A has its own plan. Follow it, including its stop after Stage 3: report, then go straight on to
Part B rather than waiting. Do its Stages 4–5 at the end with Part F.

## Part B: the vector unit

**What it is** (`examples/aoa_detect/units.py`, `CheckUnit`):
- One `DepartureJob` in. The unit sends its `MemRStream` an `MRCmd` for the channel's block (256 words
  of 512 bits at one bank), reads the words, then sends a 1-word read of the slot's header.
- It computes $p_b$ exactly as `AoaGolden.depart_stat`:
  - $y = a_\ell^H x$ per sample, with the steering vector $a_\ell$ from a constant table `U`
    ($L = 256$ directions × 16 antennas, 16-bit, from `AoaGolden.Ur` / `Ui`);
  - $y$ requantized (shift `y_shift`, 18 bits, saturate);
  - $\sum |y|^2$ requantized (shift `pb_shift`, 24 bits, saturate);
  - the shifts are the golden's `_set_shifts` values, constants of the build.
- One `DepartureResult` out, `LATE` when the header doesn't say the job's block.
- The device is the unit kernel plus its `MemRStream` (`arch.md`, *The DUT and its devices*).

**Build:**
1. The HLS body. Use the lane loop over the 16 antennas, one sample a cycle (II=1); the dot product
   with the table row; requant as the golden's `requant` (round half up, then saturate:
   `AP_RND`/`AP_SAT` semantics on integers). The header read is issued after the block's last word.
   Templated on `n_rx`, `B`, the word width (512, and 128 for the four-bank case).
2. The device's top and its harness:
   - a `BramWindow` memory (the full-rate leaf) filled by a `MemWStream`, as in
     `waveflow/calib/fixtures/bram_window_contention.py`, or the ring written directly;
   - the job driver and the result sink as testbench stand-ins.

**Gates:**

| Gate | What | Marker |
|---|---|---|
| csim | `depart_stat` bit-exact on 20 blocks × 8 channels × 3 directions from `Workload(WorkloadConfig(seed=11))` | `-m vitis` |
| RTL = pysim, values | the same jobs at RTL: every `pb` equal to the golden's | `-m xsi` |
| RTL vs pysim, time | a job alone, from its command to its result: RTL cycles against `UnitBench`'s (pysim 1,249 at four banks; measure at one bank) | `-m xsi` |
| Late | the header overwritten during the read (`UnitBench`'s `test_an_overwritten_slot_is_reported_late`): `LATE` at RTL | `-m xsi` |

**Calibrate:** replace `CheckUnit.compute_cycles` (`TAIL_CYCLES`, analytic) with the measured tail.
Either use a timing record the unit loads from the platform (as the stream blocks' decision cycles,
`waveflow/streams/timing.py`) or a constant with its source. Say which. Report csynth II, clock
estimate at 4 ns, DSP/LUT/FF/BRAM.

## Part C: the controller and the pools

**What it is** (`examples/aoa_detect/controller.py`, `Controller`):
- Results before notifications. A firing takes an `ArrivalResult`, else a `DepartureResult`, else a
  `Notification`, by `empty()` tests in that order (the pysim model's `wait_any`).
- A notification becomes a job on the pool's job stream, with the pending table indexed by `tx_id`.
- A result becomes a decision:
  - arrival: `p >= tau_p[ell]`;
  - departure: `pb < tau_pb[ell]`;
  - `tau_p` and `tau_pb` are integer constant tables of $L$ entries, `ceil` of the golden's, generated
    from `AoaGolden`;
  - a `StateMsg` always; a `ResultMsg` per decision;
  - a late read decides nothing and answers the channel's old state.
- `MSG_CYCLES = 4` is analytic, a cycle model to replace.

**Build:**
1. The HLS body.
2. A harness of the controller with both pools, using `StreamDispatch` and `StreamArbiter` at 128 bits
   (their bodies exist and are calibrated). The units are **stand-ins**: testbench kernels or drivers
   answering each job after a scripted delay with a scripted result. So this part does not wait on B
   or D.

**Gates:**

| Gate | What | Marker |
|---|---|---|
| csim | a scripted sequence of notifications and results: every job, state message and result message as the pysim model's | `-m vitis` |
| RTL = pysim | the harness with stand-in units: the controller's outputs equal pysim's, word for word, and in order per stream | `-m xsi` |
| Time | a notification to its job, a result to its state and result messages: RTL cycles against pysim's | `-m xsi` |

**Calibrate:** `MSG_CYCLES` from the measured cycles, filed as for Part B.

## Part D: `SystolicEngine` at the systolic unit's sizes (timing only)

**Why:** the systolic unit should be built on `SystolicEngine` (`plans/aoa_search_engine.md`), but its
number formats are a decision the user has not made yet. Its **timing** does not depend on that.
`results.md`'s best point rests on a 16 × 16 array whose compute time (598 cycles at 16 lanes, 854 at
8) is outside the engine's characterized range ($R, C, L \le 8$, words of 64 and 128 bits:
`waveflow/linalg/calib/modules/engine_core-*`).

**Measure,** with the engine's existing characterization flow (`plans/systolic_characterization.md`,
the `engine_core` modules), formats as the engine's default tests use:
- the two commands of the search, each alone and back to back:
  - `MUL_AH`, $m = n = 16$, $k_p = 256$ (the Gram matrix);
  - `MUL`, $m = 16$, $k_p = 16$, $n = 256$ (the scan);
- at $R = C = 8$ and at $R = C = 16$, with $L = 8$, and $L = 16$ if the engine supports it (512-bit
  words).

Report:
- csynth: does $R = C = 16$ meet 4 ns, and its DSPs (the part has 4,272);
- the cycles per command at RTL against the engine's period model (`period()`, `panel_gap()`);
- whether the cost model's records extend to these points (file them if the flow does).

If $R = C = 16$ does not synthesize, or does not meet timing, record it and measure the largest that
does. That is the answer `results.md` needs.

## Part E: the whole DUT at RTL against pysim

**The system:**
- the devices of A, B and C;
- the systolic unit as a **stand-in**: a kernel reading its block over the crossbar like `SearchUnit`
  (job in, `MRCmd` for the block and the header, result out) and answering with **the golden's
  result** from a table built for the scenario, after the cycles `systolic_cycles(16, 256, 256, 16,
  lanes)` with Part D's lanes. Its reads load the crossbar as the real unit's would.
- `AoaSystem` in pysim is the model: `front="shared"`, `n_banks=1`, `catch_up=True`, `n_search=2`,
  `n_check=2`, the stand-in's timing the same.
- The testbench: the samples replayed from a file, the thresholds written once, the result messages
  captured with their cycles (`arch.md`, *The testbench*). No host thread.

**Gates:**

| Gate | What | Marker |
|---|---|---|
| Scripted | 24 blocks of `Workload(WorkloadConfig(seed=5))`, paced at 20,000 cycles: the result messages equal the golden's decisions, at RTL and in pysim | `-m xsi` |
| Block rate | 200 blocks of `timing_workload(seed=1)` at 2,083 cycles: RTL against pysim. Result messages: same set, decision times per result within a stated tolerance. Notifications, drops, late reads: counts equal. Report the per-result difference distribution, and where it comes from if not small | `-m xsi` |
| Speed | wall time of the RTL run against pysim's for the same blocks | report |

The block-rate gate is the study's evidence: pysim's decision times against the RTL's on the same
samples. Record both distributions (median, p90, p99, max) in the Record.

## Part F: docs and records

| Page | What changes |
|---|---|
| `docs/examples/aoa_detect/timing.md` | each block's number: calibrated now, with its source |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: what is built at RTL |
| `docs/examples/aoa_detect/results.md` | *What is not settled*: what the RTL confirmed or changed; Part E's comparison |
| `docs/guide/dsp/systolic/systolic_engine.md` | Part D's new points, if filed |

Run `pytest tests/docs` and the fast suite. Add every new XSI gate to `WANT_XSI_GATES`.

## Read first

- `docs/examples/aoa_detect/arch.md`, `timing.md`, `results.md`
- `examples/aoa_detect/*.py` and `tests/examples/test_aoa_*.py`
- `plans/aoa_capture_rtl.md`, `plans/aoa_search_engine.md`
- `examples/bram_ring/` (the closest built device), `examples/cg_pool/` (a pool with dispatcher and
  arbiter at RTL)
- `waveflow/calib/fixtures/bram_window_contention.py`, `waveflow/calib/fixtures/stream_blocks.py`
- `waveflow/linalg/systolic_engine.py`, `plans/systolic_characterization.md`

## Record

### Part C (2026-11-28): the controller and the pools -- branch `lab/aoa-controller`, from `origin/main` `4445f067`

(Part B's Record is on `lab/aoa-check-unit`, not merged when this branch was made; the two Records merge
without overlap.)

**Baseline**: the aoa tests (`tests/examples/ -k aoa`, the venv): 75 passed, 1 skipped
(`test_dse_cg_run_agent`: no `claude_agent_sdk`), the same after this part.

**What is built.**

- **The body**, `examples/aoa_detect/src/aoa_controller_task.h`: one message a firing, the model's order
  -- an `ArrivalResult`, else a `DepartureResult`, else a `Notification`, by `empty()` tests; nothing
  read, written or changed in a firing that finds none (so nothing advances during reset). A
  notification fills the pending table at its `tx_id`'s low bits and sends its job; a result decides
  (`p >= tau_p[ell]`, `pb < tau_pb[track]`; late: nothing) and answers with a `StateMsg`, a `ResultMsg`
  per decision. The channel table is registers, reset; the pending table a memory, each entry written by
  its notification before its result reads it.
- **The threshold tables**, `include/aoa_thresh.h`, generated by `ctl_build.thresh_header` from the
  golden (`controller.thresh_tables`: `ceil`, `L` = 256 entries each; every direction's is the same here,
  347 and 388, the quantized vectors all of one norm).
- **The pending table's bound, in the model too** (`controller.NPEND` = 256): pysim keyed it by the whole
  `tx_id`, the body by its low 8 bits; the model now keys it as the body does and refuses two jobs on
  one entry (256 notifications apart -- with 16 outstanding at most and a job answered within blocks, not
  reachable in the design).
- **The device**, `controller.ControllerDevice` / `controller_device(n_search, n_check)`: the controller
  and each pool's first-free `StreamDispatch` (one credit a unit) and round-robin `StreamArbiter` (its
  `m_sel` the credit), one top `aoa_ctl_2s2c` (5 tasks), its links 64 deep as `AoaSystem`'s, its ports
  the capture's, the results' and each unit's job and result.
- **The unit stand-in**, `examples/aoa_detect/unit_script.py` / `unit_script.h` (`UnitScript`, a local
  `BfmModel` header): each job taken, checked against the dry run's (a job not the script's stops the
  run), answered in turn after its scripted delay with its scripted result; jobs and results recorded
  with their cycles.
- **The harness**, `ctl_system.py` (+ `ctl_system_build.py`): 6 rounds, every channel notified once a
  round, each notification's kind the channel's state then; each result a rule of its round and channel
  -- detections and misses, departures declared and not, `p == tau_p` and `pb == tau_pb` (the
  comparisons' edges), late reads among both kinds; 48 notifications, 27 decisions. The dry run (pysim
  with the rule) makes each unit's job list and results, which both backends then play.

**Better forms than the plan's, and why.**

- *Two pools in one top need their blocks' own state* (`StreamDispatch` / `StreamArbiter.hls_instance`,
  `waveflow/streams/`; test `tests/streams/test_dispatch.py::test_an_instance_tag_gives_a_block_its_own_function`).
  The two pools' dispatchers (and arbiters) have the same parameters, so the same C++ function, and their
  `static` state was one: csynth refused the top ("feedback dependence ... for static variable `held` /
  `next_k`"), which `cg_pool` (one pool a top) never met. Each body is now `<name>_id<ID, ...>`, the
  untagged name a forwarder at `ID = 0`, so every existing top and caller is unchanged; a composite tags
  all but one (`dsp.hls_instance = 1`). A class default an instance overrides, not a field, so no
  untagged block's identity moves; the blocks' timing is by name and features, not identity. The
  stream blocks' and the CG pool's own tool gates (`tests/streams -m "vitis or xsi"`,
  `tests/examples/test_cg_pool.py`: 23, their exact cycle counts among them) pass on the changed
  bodies, the pool re-synthesized: the untagged form builds as before.
- *The stand-ins are reactive and checked*, not drivers at fixed cycles: a unit's job comes when the
  dispatcher sends it, and a scripted driver's gaps count from each take (the trap of
  `plans/aoa_capture_rtl.md` Stage 3). The dispatch order is itself gated: RTL dispatched every one of
  the 48 jobs to the unit pysim did.

**Gates.**

| Gate | Result |
|---|---|
| csim (`tests/examples/test_aoa_controller_hls.py`, `-m vitis`) | the 96 messages pysim's controller handled, in its order, a firing each: every `StateMsg` (48), job (23 + 25) and `ResultMsg` (27) equal to the model's, word for word (Vitis HLS 2025.1 csim) |
| RTL = pysim (`test_aoa_controller_xsi.py`, `-m xsi`) | every state message, job and result message, word for word and in order per stream (`compare`), and the reference's states and decisions; every job to pysim's unit (xsim 2025.1) |
| Time | a notification to its job at a unit: 9 cycles (7 at some phases) at RTL, 10 in pysim; a result to its state message 10-13 at RTL. Every one of the 48 + 48 within 3 cycles of pysim, the means 0.21 and 0.06 apart; the last state and result messages pinned (31,626, 31,093) |

**csynth** (Vitis HLS 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns; the whole top: the controller, two
dispatchers, two arbiters, six 64-deep links): estimated clock **2.699 ns** (Fmax 370.5 MHz), 50
BRAM_18K (the links and the pending table), 0 DSP, 2,888 FF, 2,872 LUT.

**Calibrated** (`controller.py`, constants with their source): `MSG_CYCLES` = 4 stands (a notification:
its mean difference -0.2 cycle); a result costs `RESULT_EXTRA_CYCLES` = **2** more (its pending entry
and threshold reads, the compare, two messages out: the mean difference was +2.1 on `MSG_CYCLES` alone).
`msg_cycles`, the study's perturbation, still shifts both.

**pysim's timing moved**: every decision (a result's answer) 2 cycles later. With Parts A and B, the
study's numbers (`docs/examples/aoa_detect/results.md`, main's `dse/cache/`) predate the measured
models; **whether to rerun the study is the user's decision** (Part A's Record).
