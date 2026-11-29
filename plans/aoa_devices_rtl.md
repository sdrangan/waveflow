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

**Then the unit itself (added 2026-11-29: the formats are decided, `plans/aoa_search_engine.md`).**
The systolic unit (`SearchUnit`) built on `SystolicEngine`:

- **The mapping**, bit-exact in pysim (`tests/examples/test_aoa_engine_map.py`):
  - `MUL_AH` with `A = B` = the channel's block as the ring holds it ($k_p = 256$, $m = n = 16$), giving
    $\overline{\hat{Q}}$ at 16 bits (`q_shift`);
  - then `MUL` of $\overline{\hat{Q}}$ by the conjugated steering table ($n = 256$), giving
    $\overline{W}$ at 24 bits (`q_shift + w_shift`);
  - then a small leaf: $p_\ell = \sum_i \mathrm{Re}\,U\,\mathrm{Re}\,\overline{W} - \mathrm{Im}\,U\,\mathrm{Im}\,\overline{W}$,
    requantized (`p_shift`), and the largest of $p_\ell / \mathrm{scale}_\ell$ as `AoaGolden.search` takes it.
- **The formats:** $\hat{Q}$ in 16-bit lanes and $W$ in 32-bit lanes. One engine at 32-bit lanes for both
  commands, or two engines; say which, and why.
- **The device:** the unit with its `MemRStream`, as Part B's vector unit (`CheckDevice`).
- **The gates:** csim bit-exact against `AoaGolden.search` on Part B's 20 blocks × 8 channels; at RTL every
  `ArrivalResult` equal; each job's cycles against pysim's `SearchUnit` (refit `systolic_cycles`, or
  replace it with the engine's cost model, and say which).

Part E then uses the real unit instead of its stand-in, wherever this is done in time.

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

**The composition's ranking** (added 2026-11-29). The study's results rest less on any one design's
accuracy than on pysim ordering designs as the RTL does. A level error leaves the order; an unmodelled
mechanism reorders it (the shared front, found at RTL, did). So run the block-rate gate on **five
designs**, chosen to differ where the mechanisms are, at the 16-antenna sizes:

| # | Ring | Systolic, vector | Catch-up | Why |
|---|---|---|---|---|
| 1 | 1 × 512 | 2, 2 | on | the recommended design |
| 2 | 1 × 512 | 2, 2 | off | catch-up's effect |
| 3 | 4 × 128, one front | 2, 2 | on | the shared port |
| 4 | 1 × 512 | 1, 1 | on | an overloaded pool |
| 5 | 1 × 512 | 4, 2 | on | a pool with room |

Same 200 blocks for each. Record per design, RTL against pysim:
- the median, p90, p99 and maximum decision time;
- the missed detections against the golden;
- the late reads and dropped notifications;
- the order of the five by p99 and by loss in each backend (Spearman);
- the wall time of each RTL run, next to pysim's.

If you have time for only some of the five, run them in this order.

## After Part F

Go on to `plans/systolic_engine_fed.md` (the engine fed at its compute rate: Part D measured it 8.6 times
slower than the search needs), then `plans/aoa_wide_ring_calib.md` (the window at 256 and 1,024 bits, the
crossbar by width and port count, the port-per-bank device), each under its rules.

## Part F: docs and records

**Record what each calibration costs** (added 2026-11-29, for the study's cost of the pysim arm, `docs/examples/aoa_detect/dse.md`).
For every device calibrated in Parts A to E, and for every calibration point, the wall time of each
step: the csynth, the system flow's codegen and crossbar IP, the xsim run, and the Vivado implementation
where resources are measured. Write it into each record's `cost_seconds`, which the timing records
leave at 0 for their xsim runs today. Then summarize it per device in the Record: the time per point,
the points per device, and the time to calibrate the whole design from empty build roots, with the
machine's core count. That is the number the study compares against an RTL run of a trace.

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

### Part B (2026-11-28): the vector unit -- branch `lab/aoa-check-unit`, from `origin/main` `67867fae`

**Baseline** (the venv, before any change): `tests/examples/test_aoa_{units,system,capture,detect,dse,study}.py`,
53 passed in 25.7 s.

**What is built.**

- **The body**, `examples/aoa_detect/src/aoa_check_unit_task.h`: one `DepartureJob` a firing; the
  direction's table row into registers; one `MRCmd` for the channel's block; the data loop a word a cycle
  (II=1), `PF = BW / 32` lanes unrolled, a sample's `a^H x` over `NRX / PF` words, requantized at its last
  word (round half up, then saturate, on integers: the golden's `requant`), `|y|^2` accumulated; then
  the 1-word header read, issued after the block's last word; `pb` requantized; one `DepartureResult`,
  `LATE` with `pb` 0 when the header names another block. Templated on `n_rx`, `B`, `C`, the bank count,
  the bus width, the address map (bus words) and the golden's shifts and widths. Each reply's first word
  is waited for with an `empty()` poll, never a blocking read in the request's state
  (`waveflow-kernel-hls` rule 7).
- **The steering table**, `include/aoa_steer.h`, generated by `check_build.steer_table` from
  `AoaGolden.Ur` / `Ui` (256 x 16, 16-bit): two `ap_int<16>` arrays, no word packed by hand. A unit whose
  golden is configured otherwise is refused (the table is the default golden's).
- **The device**, `units.CheckDevice` / `check_device(n_banks)`: `CheckUnit` and its `MemRStream`, one HLS
  top `aoa_check_<n>b` (`composite_top_spec`; the unit's task and the reader's, two links, the
  reader's `m_axi`). Its address map is `RingLayout.bus_map()` at base 0 -- the front end's own layout
  (`layout_of` of the capture kernel gives the same bases at 1 and 4 banks), so the device synthesized
  here is the one Part E instantiates. The link from the reader is 32 deep: the unit takes a word a
  cycle, so `CheckUnit.drains_inputs` (the loop-depth check's exemption, stated, and run live at RTL).
- **The harness**, `examples/aoa_detect/check_system.py` (+ `check_system_build.py`): the device, a ring
  memory (a `FullRateMemoryMod` spanning the front end's 2 MB, its slot the full-rate window), a
  `MemWStream` filling it and, for `late`, a second writer for the overwrite, on AMD's crossbar; the job
  driver and the result sink. Four scenarios: `values0..2` (the csim case's 480 jobs, three fills of
  the ring's 8 slots) and `late`.

**Better forms than the plan's, and why.**

- *A memory of another depth reads its window's record* (`MemoryMod.window_timing`, `waveflow/hw/memory.py`;
  test `tests/hw/test_mm_bram.py::test_a_memory_of_another_depth_reads_its_windows_record_when_asked`).
  A record is filed under a memory's identity, which holds its depth, and the window's is measured on
  the 1,024-word window memory; the harness's 32,768-word ring found none and ran **untimed** in pysim
  (a job alone 290 cycles against the RTL's 356). At RTL every on-chip memory's slot is the window of
  its leaf and width at any depth, so the memory may now look its record up as that window's, as
  `MemSlaveBramWindow` does. It is a class default an instance sets, not a field: a field -- even one the
  identity blanks -- moved every memory's key (tried first: no record resolved).
- *The overwrite on its own writer, timed from the run's start.* The first form gave the fill's writer
  a gap before the overwrite command; at RTL a port takes a command at once (the writer queues it), so
  the gap ran from the wrong take and the header was overwritten at cycle 4,950, before any job -- the
  gate still passed, testing less than it said (the trace showed it). A start gap counts from the run's
  start in both backends; the overwrite now lands 100 cycles into the second job's read (pysim: that
  job 358 cycles, RTL 359).
- *Two saturating jobs in the csim case.* The workload's blocks never saturate (the largest `pb`
  148,601 of 2^23 - 1: the golden's headroom); a block equal to its direction's vector, and its negation,
  saturate `y` high, then low, and `pb`.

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
| csim (`tests/examples/test_aoa_check_hls.py`, `-m vitis`) | 485 jobs at 512 and at 128 bits -- 20 blocks of seed 11 x 8 channels x 3 directions (the search's best, its neighbour, a seeded draw: 172 directions), 3 late, 2 saturating -- every result the golden's `depart_stat`, every read at the layout's address (Vitis HLS 2025.1 csim) |
| RTL = pysim, values (`test_aoa_check_xsi.py`, `-m xsi`) | the 480 jobs in three runs: every `pb` the golden's, `compare` clean (xsim 2025.1) |
| Late | `OK`, `LATE`, `LATE`, `OK`: the header overwritten 100 cycles into the second job's read, then the slot read again, then the other slot |
| Time | a job alone **356 cycles** at RTL from its word's acceptance to its result (exact, `WANT_ALONE`); pysim 356 on the measured tail; **every one of the 484 results on the same cycle at RTL and in pysim** (the values runs exactly, the late run within 1) |

The plan's pysim reference, 1,249 cycles at four banks (`UnitBench`), is a read of 1,024 128-bit words;
at the design's one bank a read is 256 words of 512, and the job alone takes 356.

**csynth** (Vitis HLS 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns; the whole device top, the unit, its reader
and the links):

| top | data loop | est. clock | BRAM_18K | DSP | FF | LUT |
|---|---|---|---|---|---|---|
| `aoa_check_1b` (512 bits) | II=1, 256 trips in 266 cycles | 2.920 ns | 88 | 62 | 6,201 | 4,406 |
| `aoa_check_4b` (128 bits) | II=1, 1,024 in 1,034 | 2.920 ns | 46 | 18 | 3,149 | 2,981 |

(The unit alone at 512 bits: 30 BRAM_18K -- the table --, 62 DSP, 3,719 FF, 2,221 LUT.)

**Calibrated** (`units.CHECK_TAIL_CYCLES`, a constant with its source, not a platform record): **39
cycles** from the block's last word to the result, replacing the analytic 20. The trace of a job alone
(sub-top bus groups, xsim 2025.1): 12 cycles from the job to the first read request; the block, 16 bursts
of 16 beats ~19 cycles apart, 304; 26 from the last beat to the header's read request; ~13 from the
header's beat to the result. pysim's read, on the window's record, is 316 of the job's 356; the tail
makes the rest -- and the trace puts 39.5 between the block's last beat at the reader's port and the
result. A constant rather than a record because the gate pins the time exactly: a body that changes it
fails there and is re-measured; a record would need a fixture of its own to file it.

**Found** (for Part F and `plans/aoa_capture_rtl.md` Stage 4, the platform records):

- **pysim's bus writes into a full-rate window at 512 bits are slow**: the fill's 4,098 words take
  ~8,170 cycles in pysim (~2 a word) and ~4,930 at RTL (~1.2, xsim 2025.1), the crossbar's settings
  being the 128-bit ones. Nothing in the design writes the ring over the bus (the capture writes port
  B), so only harnesses meet it; the harness's margin covers it (`check_system.FILL_CYCLES_PER_WORD`).
- **A testbench port takes a word at once at RTL**: the device's `s_job` takes three jobs ahead of the
  unit (each accepted 200 cycles after the last, the unit still busy), pysim's unit only when it is free.
  The result cycles agree; acceptance cycles of queued jobs do not, so the time gate compares results.

**Not done here**: an RTL run at four banks (the device synthesizes and passes csim there; the gates are
at the design's one bank, as the plan's time gate asks).

**pysim's timing moved**: a departure's check now takes 19 cycles more (the tail 20 -> 39), so every
check-decision time of `AoaSystem` and the study moves by that; `docs/examples/aoa_detect/` and main's
design-space cache (`examples/aoa_detect/dse/cache/`) predate it, as they predate Part A's refit.
**Whether to rerun the study is the user's decision**, with Part A's.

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

### Part D (2026-11-29): `SystolicEngine` at the search's sizes, timing only -- branch `lab/aoa-engine`, from `origin/main` `30bcb246`

**What was measured** (`examples/systolic/aoa_points.py`, results in `examples/systolic/aoa_points.json`):
the engine's own harness (`engine_harness`'s codegen and system steps; one csynth a point, a system a
workload), on the search's two commands -- the Gram matrix, `MUL_AH` with `m = n = 16` and `k = 256` as
16 panels of `Kmax` = 16, and the scan, `MUL` with `m = 16`, `kp = 16`, `n = 256` -- each alone
(`aoa_gram`, `aoa_scan`) and back to back twice (`aoa_pair`). Every run bit-exact through `compare`
(the formats the engine's default tests use: `a` 12.3, `b` 12.4, `c` 12.5; timing does not depend on them,
the lanes being 16 bits either way -- main has since chosen the search's formats, Q at 16 bits and W at
24, `plans/aoa_search_engine.md`, which these runs do not use). The workloads are a subclass's
(`search_engine()`): the engine's body and top are the framework's, unchanged.

**The points the plan asked for, and what the engine allows**: `R = C = 8` at `L = 8` and `R = C = 16`.
The engine refuses `R > L` (its drain schedule) -- so a 16 x 16 array takes 16 lanes, not 8 -- and builds
words of 32, 64 or 128 bits (512 is not built): the 16 x 16 point is `L = 16` on 128-bit words.

**csynth** (Vitis HLS 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns; the engine's top):

| point | est. clock | DSP (of 4,272) | LUT | FF | BRAM_18K | csynth wall time |
|---|---|---|---|---|---|---|
| 8 x 8, L = 8 | 2.92 ns | 281 | 54,960 | 58,971 | 46 | 1 min 5 s |
| 16 x 16, L = 16 | 2.92 ns | 1,049 | 170,137 | 219,137 | 84 | 9 min 24 s |

**16 x 16 meets 4 ns in csynth's estimate**, at a quarter of the part's DSPs.

**Cycles at RTL** (xsim 2025.1; each command's end, its output's last beat, from the run's start):

| point | `aoa_gram` alone | `aoa_scan` alone | `aoa_pair` (Gram, scan, Gram, scan): each end | pysim, `aoa_pair`'s run | model: tiles a command |
|---|---|---|---|---|---|
| 8 x 8, L = 8 | 4,278 | 3,188 | 4,278 / 7,220 / 10,190 / 13,132 | 12,206 | 1,024 |
| 16 x 16, L = 16 | 4,246 | 2,436 | 4,246 / 6,468 / 9,406 / 11,628 | 10,702 | 256 |

Back to back, a search (a Gram matrix and a scan) takes **5,912 cycles at 8 x 8 and 5,160 at 16 x 16**
(the pairs' intervals: 2,942 + 2,970 and 2,222 + 2,938). pysim's engine leads the RTL by about 30 cycles a
command alone and 7-8% back to back.

The period model (`period`, `panel_gap`) gives the tiles' cycles alone: 1,024 a command at 8 x 8, 256 at
16 x 16. **The stream-fed engine is bound by its input**: the Gram matrix's two 256 x 16 operands are
2,048 128-bit words before its last panel can finish, the scan's `U` 16 x 256 one of 1,024; the tiles'
cycles hide behind them. In the systolic unit the block arrives from the ring at 512 bits (256 words) --
a different, faster input -- so these runs bound the engine's compute, not the unit's time.

**What this means for the design** (a decision for the user): `results.md`'s best point times a 16 x 16
search at **598 cycles** (`systolic_cycles`, compute-bound); the engine as built takes **about 5,200**,
bound by its input -- about 265 cycles a panel at both sizes (16 panels of `Kmax` = 16 for the Gram
matrix: the operands' 128 words a panel at one a cycle, and the panel's fixed handoffs), words of 128
bits at most, and both operands of the Gram matrix streamed though they are the same block. Reaching the
598 would take an engine fed at the ring's 512 bits, fewer, longer panels (a larger `Kmax`), and the
Gram matrix's operand read once (`A = B`) -- each an extension of the engine, not built. Part E's
stand-in is timed at the 598, as the plan asks; its decision times are the design's *if* the unit
computes in that.

**The cost model's records**: not filed. The engine's calibration flow (`engine_harness --calibrate`) fits
the core's `panel` phase on `workload("calib")`, every tile count of the configuration -- at `Nmax` 256
that is 128 commands a point; not run here.

### Part E (2026-11-29): the whole DUT at RTL against pysim -- branch `lab/aoa-dut`, from `origin/main` `30bcb246`

(Main had Parts A and B; Part C, on `lab/aoa-controller` and not yet merged, is on this branch as a
cherry-pick of its commit -- the gate count and the Record resolved by hand, the rest identical -- so
merging both branches meets the same change twice and keeps one.)

**What is built.**

- **The systolic unit's stand-in**, `examples/aoa_detect/search_standin.py` + `src/aoa_search_standin_task.h`
  (`SearchStandIn`, a `SearchUnit` with an HLS body; `standin_device(table)`, its device, the stand-in and
  its `MemRStream`, one top a scenario, `aoa_srch_<table>`). Its pysim model is `SearchUnit` itself at
  `A = 16`, 16 lanes (Part D: the engine needs `R <= L`). At RTL it reads the channel's block and the
  slot's header over the crossbar as the unit does (the words dropped), and answers from a table of the
  golden's `(ell, p)` by block and channel (`include/aoa_search_table.h`, generated: a type a scenario)
  at `max(compute, the header's arrival)` after the block's last word -- the pysim unit's timing --
  with `LATE` when the header names another block.
- **The whole DUT**, `examples/aoa_detect/dut_system.py` (+ `dut_build.py`): the front end (Part A's device),
  the controller's device (Part C's), two vector units' devices (Part B's) and two stand-ins' on one
  crossbar, a `MemWStream` writing the thresholds once and a `MemRStream` reading the capture's counters
  back after the run; the testbench the samples, the thresholds' writes, the result sink and the
  counters' read. `codegen` runs every device's generation into one root (the controller's, the vector
  unit's, the front end's, in that order: each message for the widest width set any device needs).
- **The model**, `dut_system.model(name)`: `AoaSystem(front="shared", n_banks=1, catch_up=True,
  n_search=2, n_check=2, A=16, lanes=16)`. The system's own pysim (what `compare` holds the RTL to) gives
  the same decisions at the same cycles as `AoaSystem` on both scenarios (differences of 1e-9 cycle).

**Calibrated**: the stand-in's own pipeline (`search_standin.STANDIN_OVERHEAD` = 39 cycles: its job's read,
the data loop's drain, the header's request, the wait loop's fill, the result's write). The first
scripted run put the arrivals' decisions 40 cycles after pysim's at the median and the departures' 1; the
body now waits that much less, and the arrivals sit at +1.

**Gates** (`tests/examples/test_aoa_dut_xsi.py`, `-m xsi`; Vitis HLS 2025.1, `xczu48dr` at 4 ns; xsim
2025.1):

| Gate | Result |
|---|---|
| Scripted (24 blocks of seed 5 at 20,000 cycles) | the 37 result messages the golden's decisions, at RTL and in pysim; `compare` clean, word for word |
| Block rate (200 blocks of `timing_workload(seed=1)` at 2,083 cycles) | the same 306 result messages as `AoaSystem`; every decision time within `RATE_TOL` = 57 cycles of the model's; the capture's counters read back equal; no late reads, no drops |
| The last results | pinned exactly, every run: scripted 37 results, the last at cycle 463,735; rate 306, at 418,863 (and the four other designs') |
| The ranking | the five designs in the same order in both backends, by p99 and by misses (below) |

**Where the differences come from.** Not from the blocks' models: through the calibrated vector unit the
departures sit at +1 cycle at the median, the arrivals at +1 after the stand-in's calibration. The
spread comes from **the shared front's order**: when several units read the ring at once, the AMD
crossbar's round robin and pysim's front serve their bursts in different orders, so the same reads finish
in a different order -- the last reader at about the same cycle in both, the others up to a burst
(~19 cycles) a waiting reader earlier or later. The scripted run's three largest (-47, +27, +17) are the
four-reader moment of block 21 and the three-reader one of block 20; two searches together give +-15 to
18. The bound is (readers - 1) x 19 = 57 cycles for the four units.

**At the block rate** (the plan's evidence: pysim's decision times against the RTL's on the same
samples; cycles from a block's last sample word in to its result message, xsim 2025.1):

| | median | p90 | p99 | max |
|---|---|---|---|---|
| RTL | 1,012 | 1,596 | 2,769 | 3,090 |
| pysim (`AoaSystem`) | 1,010 | 1,594 | 2,775 | 3,083 |
| \|RTL - pysim\| | 3 | 15 | 32 | 51 |

RTL - pysim has a mean of -1.1 cycles over the 306 results (arrivals -32 to +18, departures -51 to +27,
both medians +1). **pysim's decision times are the RTL's to a few cycles at the median and within the
shared front's bound everywhere**, so the study's block-rate numbers, taken on this model, stand for the
RTL -- with the stand-in's timing (below).

Two results close together left the arbiter in the other order in two places (4 of 612 words): the same
front order at work. `compare` cannot hold that order by construction, so for this scenario the result
sink's recording is checked in the example (`recording_check = "example"`: the set, and each one's
time); the scripted scenario keeps the word-for-word check, and passes it.

**What the stand-in assumes.** The systolic units are timed at `systolic_cycles(16, 256, 256, 16, 16)` =
598 cycles a search, as the plan asks (Part D's lanes). Part D measured the engine as built at more:
input-bound, about 5,200 cycles a search back to back at 16 x 16 (Part D's Record). The decision times
above are the design's **if** its systolic unit computes in 598; with the engine as it is, a search
takes about 8.6 times that.

**The composition's ranking: five designs at the block rate** (added to the plan 2026-11-29;
`dut_system.DESIGNS`, `examples/aoa_detect/dut_designs.py` -> `dut_designs.json`; the same 200 blocks of
`timing_workload(seed=1)` at 2,083 cycles; xsim 2025.1, Vitis HLS 2025.1). Built for it: the
controller's device with a pool of one wired straight (`controller_device(1, 1)`: the controller's
task alone), the stand-in at four banks (`standin_device(table, 4)`), the system by design. Decision
times in cycles, from a block's last word to its result message:

| # | design | RTL median / p90 / p99 / max | pysim median / p90 / p99 / max | \|RTL - pysim\| median / p99 / max | timing misses, RTL / pysim | late (pysim) | drops | xsim run / pysim |
|---|---|---|---|---|---|---|---|---|
| 1 | 1 x 512, 2 + 2, catch-up | 1,012 / 1,596 / 2,769 / 3,090 | 1,010 / 1,594 / 2,775 / 3,083 | 3 / 32 / 51 | 0 / 0 | 0 | 0 / 0 | ~44 s / 1.5 s |
| 2 | 1 x 512, 2 + 2, no catch-up | 1,007 / -- / 2,492 / 2,501 | 1,003 / -- / 2,503 / 2,513 | 3 / 32 / 48 | 0 / 0 | 0 | 0 / 0 | 54 s / 1.5 s |
| 3 | 4 x 128, one front, 2 + 2 | 5,824 / -- / 14,956 / 17,365 | 5,647 / -- / 14,293 / 14,999 | 27 / 2,859 / 4,711 | 21 / 20 | 46 | 0 / 0 | 70 s / 2.6 s |
| 4 | 1 x 512, 1 + 1 | 980 / -- / 3,711 / 3,783 | 981 / -- / 3,711 / 3,784 | 2 / 22 / 31 | 0 / 0 | 0 | 0 / 0 | 44 s / 1.5 s |
| 5 | 1 x 512, 4 + 2 | 1,012 / -- / 1,904 / 1,912 | 1,009 / -- / 1,901 / 1,908 | 3 / 53 / 57 | 0 / 0 | 0 | 0 / 0 | 61 s / 1.5 s |

(The xsim run is its `system_xsi` step, on cached csynths: about 30 to 45 times pysim's model run.)

**The order is the same in both backends**: by p99, 5, 2, 1, 4, 3 at RTL and in pysim (Spearman 1.0);
by the detections missed against the golden, the four one-bank designs tie at none and design 3 is last,
21 at RTL and 20 in pysim (Spearman 1.0). Gated: `test_the_five_designs_rank_alike`.

**Design 3 is pysim's one level error, and an order-preserving one.** Four 128-bit banks behind the one
front, every read of a channel's block 1,024 words: the front is the bottleneck, pysim reads 46 late,
and pysim's front runs a few percent light under that load -- the median 3% early, the p99 4%, the
maximum 16% -- so the RTL sends 321 notifications to pysim's 314 and decides 264 to its 267 (Part A
found pysim's front leading a read by 4-5 cycles; under a front that is always busy, those add). Its
word-for-word `compare` and its block-rate gate are strict expected failures, recorded so; its
ranking, last by both measures, is the RTL's.

**Design 4 exceeds its bound in 3 of 306 results** (31, 31, 28 against (2 - 1) x 19), unexplained:
stopped after two hypotheses -- the shared front's order (the bound), and the chaining of differences
through a queued pool of one (the deeply queued arrivals do differ by -20 to -22, but the three largest
are departures that hardly queued). Its gate is a strict expected failure; its distribution (median
2, p99 22) is the tightest of the five.

**Speed**: the rate scenario's 429,498 cycles take xsim 2025.1 about 44 s to run (and 16 s to
elaborate, on cached csynths), pysim 1.8 s (the system) and 1.5 s (`AoaSystem`): the RTL run about 25
times pysim's, 70 counting elaboration. From empty build roots the whole DUT's csynths, crossbar IP and
compile come first (*Record what each calibration costs*, Part F).

### Part F (2026-11-29): the docs and the records -- branch `lab/aoa-docs`, from `origin/main` `4b537d54`

(Main had Parts A to D and Part E's first commit; the five designs' commit is cherry-picked onto this
branch, clean.)

**The pages** (with `plans/aoa_capture_rtl.md` Stages 4-5, whose Record has the detail):

| Page | What changed |
|---|---|
| `docs/examples/aoa_detect/timing.md` | each block's number with its source: the capture's end of the block, the vector unit's tail and the controller measured at RTL (constants beside their fits); the shared front at four banks and at one 512-bit bank; the engine as built; the crossbar at 512 bits; the RTL step built |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: every device built at RTL -- its top, where it lives, its csynth -- and the whole DUT's gate |
| `docs/examples/aoa_detect/results.md` | *The whole DUT at RTL against pysim* (Part E's comparison and the ranking), *What the RTL measured, block by block*, *What is not settled* |
| `docs/guide/dsp/systolic/systolic_engine.md` | Part D's points (not filed as records): 16 x 16 meets 4 ns, the input bound; the word-width limit |

**The crossbar at 512 bits** (Part A's Stage 4): measured, and the same as at 128 bits (request 2 cycles,
return 1, a 1,024-word read 1,233 cycles; xsim 2025.1): `XBAR_SETTINGS` holds at both widths.

**Record what each calibration costs.** No part filed a platform record: every number calibrated here is
a constant beside its fit (`capture.END_CYCLES`, `units.CHECK_TAIL_CYCLES`, `controller.MSG_CYCLES` /
`RESULT_EXTRA_CYCLES`, `search_standin.STANDIN_OVERHEAD`), so there is no record's `cost_seconds` to
fill; the cost of each device's calibration is measured instead by running its gate flow from an empty
build root and keeping every build step's wall time (`BuildResult.elapsed_seconds`):
`examples/aoa_detect/calib_cost.py` -> `examples/aoa_detect/calib_cost.json`.

From empty build roots, each device's gate flow run alone and serially on this machine (8 cores; Vitis
HLS / Vivado 2025.1; every step's wall time, summed by kind):

| Device | Runs (systems) | From empty | A run | csynth | system top + crossbar IP | xsim | pysim |
|---|---|---|---|---|---|---|---|
| Front end (A) | 9 (6 at 1 bank, 3 at 4) | 509 s | 57 s | 151 s | 237 s | 120 s | 1 s |
| Vector unit (B) | 4 | 199 s | 50 s | 36 s | 105 s | 56 s | 2 s |
| Controller (C) | 1 | 27 s | 27 s | 18 s | -- (no crossbar) | 9 s | -- |
| Engine (D) | 6 (2 points x 3 workloads) | 1,051 s | 175 s (526 s a point) | 579 s (the 16 x 16 csynth 9.5 min of it) | -- | 472 s | -- |
| Whole DUT (E) | 6 (5 at 1 bank, 1 at 4) | 795 s | 132 s | 294 s (every device's top) | 160 s | 331 s | 9 s |
| **The whole design** | **26** | **2,582 s (43 min)** | | | | | |

So calibrating the whole design costs about 43 minutes of this machine from nothing, and a block-rate run
of the whole DUT at RTL about a minute once built (44 to 70 s of xsim for 200 blocks) against pysim's
1.5 to 2.6 s: the number the study compares a pysim arm against. Per device and per run, with every
step, in `examples/aoa_detect/calib_cost.json`.

**Found by the run from empty**: the controller's build (`ctl_build.generate`) did not generate
`memmgr.hpp`, which its top includes -- in the shared root another device's build had always left it
there. Fixed (`MemMgrStep`, as `cg_pool`'s build has), and the run from empty passes.

**Gates**: `pytest tests/docs`: 103 passed, 2 skipped. The fast suite (`-m "not vitis and not xsi and not gem5 and not sionna"`): 6,311 passed, 140 skipped, 8 xfailed, 1 xpassed; 8 failed, none this work's -- `test_xsi_workspace_copies` and the two `test_markov_figures` (environmental, as at every baseline), the four `tests/mcp/test_init_project.py` (a Linux venv's interpreter resolved to the system one, `waveflow_mcp_setup.py`, recorded in `plans/aoa_capture_rtl.md`) and `test_generated_code_is_excluded_by_default` (it needs the poly kernel built in the checkout).

**For the user** (gathered from Parts A-E):

- **The systolic unit's body** (Part D): the engine as built takes about 5,200 cycles a search against the
  598 the best point assumes; main has taken it into the study (`SearchUnit(engine="as_built")`) and
  planned the fed engine (`plans/systolic_engine_fed.md`).
- **The study's numbers** moved with every measured model (the end of the block +25 cycles, the vector
  tail +19, a result +2); the design-space cache's version 2 is the one on them.
- **Design 3 of the ranking** (four 128-bit banks behind one front) is pysim's one level error, a few
  percent light at the front's heaviest load; its rank is the RTL's.
- **Design 4's bound** is exceeded by 3 of 306 results, unexplained after two hypotheses.

### Part D, the unit itself (2026-11-29): the systolic unit on the fed engine -- branch `lab/engine-fed-dut`, from `lab/engine-fed` `80afe92d`

All numbers: Vitis HLS / xsim 2025.1, `xczu48dr-ffvg1517-2-e` at 4 ns.

**One engine, or two: one.** Two 16 x 16 engines a unit would put two units at about 4,200 of the part's
4,272 DSPs, where the study prices a unit at one array. One engine needs the two commands to round at
their own places: relative to its stored product the Gram matrix rounds at `q_shift` (8) and the scan at
`w_shift` (11), and an engine has one output format. So the engine gained an option (`SystolicEngine.c_gram`,
a class attribute of a subclass: `GRAM` rounds to its own register, the width of `c`, and its bits travel
as `c`'s; the core takes its traits as one more template argument, appended only when named), and `C`
travels in 32-bit lanes when `c` is wider than a lane (`c_lane_bits`; before, such a `c` was refused).
Both leave every other engine as it was: the 15 tops hash identically, the engine's gates pass. The unit's
engine (`a = b` the stored 16-bit integers, `c` `W` 24 bits at `2^11`, `c_gram` `Q` 24 bits at `2^8`, saturated
to 16 by the sequencer: one rounding, then a saturation, as the golden's `requant`): pysim exact on `fed`,
its bodies bit-exact under csim (2,250 words), its core's phase calibrated at RTL, **5 + 1.00 · steps**
(`engine_core-c2782dd4`, 1,219 s).

**The unit** (`examples/aoa_detect/search_unit.py`): `SearchSeq`, one job a firing -- the block read and
forwarded to the engine as `GRAM`'s operand as it arrives, the slot's header (a header naming another
block: `LATE`, no scan), `Q` back and the scan sent (`conj(Q)` saturated, then `conj(U)` from its table),
`W` folded into `p` as it streams out, the largest `p / norm2` (exact: cross-multiplied, the first of
equals, as `np.argmax`) -- and `SearchDevice`, the sequencer, its engine and its `MemRStream`, one top
`aoa_srch` (`aoa_srch_r<R>` for other than 8 slots). The ring at one 512-bit bank.

- **csim** (`search_csim.py`): the body against the golden and the model -- the testbench plays the reader
  and the engine (the engine's own csim is `engine_csim.py`; the free-running device cannot be C-simulated
  whole, the `stream_of_blocks` C model handing blocks over early): 165 jobs of Part B's case (20 blocks
  x 8 channels, 3 `LATE`, 2 saturating), every result, every read and every word sent to the engine exact.
- **csynth**: **2.92 ns**, 1,067 DSP, 192,669 LUT, 274,280 FF, 534 BRAM_18K. The first body missed (6.70 ns):
  the largest direction kept one running best, a product and a compare in a one-cycle recurrence; eight
  running bests (direction `l` into best `l mod 8`) and a last pass fixed it.
- **RTL** (`search_system.py`, `search_system_build.py`): five scenarios -- `late`, `values0..2` (the 20
  blocks' 160 jobs, three fills of the ring), `edges` (the saturating blocks) -- `compare` clean, every
  result the golden's. **A search alone: 2,033 cycles** from its job's acceptance to its result; back to
  back, every result's cycle pysim's **exactly** (162 searches), and within 4 in `late` (a second writer
  on the bus). pysim prices the sequencer's own time from that run: 21 cycles on every job (its loops'
  fills and drains) and the largest direction's 264 plus 18 on a scan (`SEQ_FIXED_CYCLES`,
  `SEQ_TAIL_CYCLES`).
- **Where a search's 2,033 cycles go**: the block read 318 (the crossbar and the window), the Gram matrix
  the array's 288 and its 32 words back, the scan's 272 words in and the array's 288, `W`'s 512 words out
  (24-bit values in 32-bit lanes), the largest of 256 directions 264. One job at a time: the engine alone
  would run searches back to back in 612 (`plans/systolic_engine_fed.md`); the unit is latency-bound by
  its sequence, not its array.
- **The study's model**: `SearchUnit(engine="fed")`, its compute after the block `units.ENGINE_FED_CYCLES`
  = **1,715** (2,033 less the read).

The loop-depth check flags the link into the engine (a 256-word burst through depth 2, on the cycle
sequencer -> engine -> sequencer): the engine takes its whole input without waiting on its output, and
the sequencer reads each reply in full before the request that waits on it; the RTL runs show the loop
live.

### Part E with the real unit (2026-11-29): the whole DUT on the fed engine -- branch `lab/engine-fed-dut`

The design-space study's point (the request of 2026-11-28), **design 6** (`dut_system.DESIGNS`): one 512-bit
bank, two systolic units -- the real unit, `search_unit.SearchDevice`, each on its own fed
`SystolicEngine` (16 x 16, 512-bit words, `GRAM`, `Kmax` 256) -- one vector unit, catch-up, **`R` = 4**, 16
credits; the 200 blocks of `timing_workload(seed=1)` at 2,083 cycles. Every device csynth'd by Vitis HLS
2025.1 for `xczu48dr` at 4 ns, xsim 2025.1. The model is `AoaSystem(..., R=4, engine="fed")`, the systolic
unit `SearchUnit` at its measured 1,715 cycles after the block (`units.ENGINE_FED_CYCLES`).

**`R` through the devices**, default 8 so nothing existing moves (the capture's and the vector unit's tops
of Part E's variants hash identically before and after): `capture_kernel(..., R=)` (top `_r<R>`, its
windows and header view sized by `R`), `check_device(n_banks, R)`, `search_device(R)`, `check_build` /
`capture_build` / `search_build` taking it, `dut_build.generate` building each design's.

**The run** (`examples/aoa_detect/dut_real.py` -> `dut_real.json`; the gate
`tests/examples/test_aoa_dut_real_xsi.py`):

- `compare` clean; **the same 305 result messages** as the model and as the DUT's own pysim; the capture's
  counters equal (200 blocks, 307 notified, 0 dropped); the last result at cycle 419,675.
- **Decision times** (cycles after the block's last sample, RTL / the model / the DUT's pysim): p50 2,371 /
  2,387 / 2,388; p90 3,014 / 3,076 / 3,076; **p99 5,034 / 5,036 / 5,038**; max 7,292 / 7,282 / 7,285. By kind:
  arrivals (the systolic units, 154) p99 5,099 / 5,094, |RTL - model| median 2, p99 41, max 60; departures
  (the one vector unit, 151) p99 4,896 / 4,902, |RTL - model| median 4, p99 358, max 2,369. Every result's
  time, RTL beside both pysims, is in `dut_real.json` (`results_detail`).
- **Gate missed: Part E's bound.** 12 of 305 results are farther from the model than (readers - 1) bursts
  of the shared front (38 cycles): 9 departures on the design's **one vector unit** -- a pool of one, the
  mechanism of design 4's three (Part E, recorded unexplained after two hypotheses): two departures queued
  for the unit are served in the other order, one 2,369 cycles earlier at RTL, the next 354 later -- and 3
  arrivals by 1 to 22 cycles. Not investigated further, as asked: a strict xfail, recorded; the p99 the
  study reads agrees within 0.05 %.

**What xsim costs** (`examples/aoa_detect/xsim_cost.py` -> `xsim_cost.json`): each of the runner's phases
timed alone on this machine, idle (8 cores; Vivado / xsim 2025.1, the system g++ 13.3), the run into a
vectors directory of its own -- its recordings the build's, exactly -- for design 6 and, beside it, Part E's
design 1 with the stand-ins, both the 200-block trace:

| | compile + elaborate (`xvlog`, `xelab`) | testbench | **200-block simulation** | total |
|---|---|---|---|---|
| design 6, the real systolic units | 72.8 s | 1.4 s | **781.5 s** (537 cycles/s) | 855.7 s |
| design 1, the stand-ins | 14.4 s | 1.4 s | **40.1 s** (10,445 cycles/s) | 55.9 s |

Part E's 44 to 70 s was the whole `system_xsi` step (55.65 s for design 1's run, `calib_cost.json`), and is
reproduced here (55.9 s). With the real units -- two 16 x 16 engines, each 1,024 complex multipliers and their
delay lines, toggling on every search -- the simulation is **19.5 times** slower and the elaboration 5 times;
a block-rate run of the whole DUT costs about 14 minutes, against pysim's 2.8 s. (The flow's own run, beside
two Vivado implementations: 113 s of elaboration, 1,225 s of simulation.)

**The flow's steps** (each step's wall time as the system flow ran it, from its log): design 6 -- csynth of
every top 842.3 s, **the system top** (the Verilog top and AMD's crossbar IP, `system_rtl`) **30.2 s**, the
xsim step 1,341.5 s, beside two Vivado implementations; Part E's design 1, run alone -- the system top
26.6 s, the xsim step 55.65 s (`calib_cost.json`). The system top costs the same with the real units; the
simulation is what grows (`xsim_cost.json`, `flow_logs`).

### Part D, the unit at 8 x 8 (2026-11-29): `SearchDevice` at `A = 8` -- branch `lab/engine-fed-8`, from `lab/engine-fed-dut`

The request of 2026-11-29: the systolic unit on the fed engine at 8 x 8, csim and RTL against the golden as
at 16 x 16, its csynth, a search alone and back to back, and `units.ENGINE_FED_CYCLES`. Vitis HLS 2025.1 for
`xczu48dr` at 4 ns, xsim 2025.1.

**The unit by its side** (`search_unit.ENGINES`): 16 x 16 as before; 8 x 8 `R = C = L = 8`, **256-bit
words**, `GRAM`, `Kmax` 256 (`aoa_points`'s `r8c8l8_fed`, with the unit's formats). The ring stays one
512-bit bank, so the sequencer **re-words the block**: a ring word of 16 samples becomes two engine words
of 8, in order (`SearchSeq.block_words`; the body's `REWORD` loop, a word to the engine a cycle and a ring
word every second; at 16 x 16 its forward loop, unchanged). The rest follows the engine's word: `Q`'s
words, the scan's, `W`'s. `search_device(R, A)` names the top `aoa_srch_a8`; `search_system(..., A=)`,
`search_system_build --A 8` (system tops `srch1b_a8_<scenario>`), `search_csim.run(root, A)`,
`search_build.generate(root, A=)`. The 16 x 16 device is the same logic, but its top is not byte-identical:
the body's template arguments now end with the engine's word, and it reads the ring at the ring's width
(both 512 there). Its csim was rerun here (165 jobs exact); its RTL gates run again with the next step's
change to the engine's core, which rebuilds it anyway.

- **csim**: the sequencer (`search_csim.run(root, 8)`): Part B's 165 jobs, 3 `LATE`, every result, every
  read and every word sent to the engine exact; the unit's engine (`engine_csim`, `fed`): 3,290 words out,
  7 statuses, 42 firings, bit-exact. pysim: the engine exact on `fed`, `tasks` and `flat`.
- **csynth** (1 min 57 s): **2.92 ns**, **291 DSP, 75,790 LUT, 89,701 FF, 450 BRAM_18K**. The fed engine as
  `aoa_points` builds it at 8 x 8 is 276 / 63,331 / 68,160 / 277 (`plans/systolic_engine_fed.md`), so the
  sequencer, the reader and the unit's engine options (`C` in 32-bit lanes, `GRAM`'s own register) add 15
  DSP, 12,459 LUT, 21,541 FF and 173 BRAM_18K (16 x 16: 23, 18,405, 55,870, 205).
- **RTL** (`search_system_build --A 8`, root `rtl_srch8`): the five scenarios, `compare` clean, every result the
  golden's. **A search alone: 4,554 cycles** from its job's acceptance to its result, the block's last word
  in the engine 574 cycles in (the engine takes 256-bit words a cycle: 512 of them, half the ring's rate).
  **Back to back: one every 4,554** -- `values0..2` and `edges`, 162 searches, every result's cycle pysim's
  exactly. The unit is latency-bound, a job at a time, as at 16 x 16 (2,033); the engine alone would run
  8 x 8 searches back to back in 2,118 (`plans/systolic_engine_fed.md`). In `late` the two `LATE` jobs (the
  Gram matrix, no scan) take 1,667 and 1,668 cycles at RTL and 1,686 in pysim: within 37 cycles in all.
- **pysim's sequencer at 8 x 8**, priced from the job alone: `SEQ_TAIL_CYCLES[8]` 254, `SEQ_FIXED_CYCLES[8]`
  0. With the 16 x 16's 282 and 21 pysim's search ran 49 cycles long and its `LATE` jobs 40. A fixed cost
  below 0 is not a delay, so the `LATE` jobs keep 19 of that over-count. pysim's 8 x 8 path (the block
  re-worded, `Q`'s 64 words) was not traced further; the engine alone at 8 x 8 is pysim-fast by 23, as at
  16 x 16 (`aoa_points`).
- **The engine's core at 8 x 8 is not calibrated.** Its panel phase, fitted at RTL as at 16 x 16 (the `fed`
  workload, 1.5 M cycles, 584 s), gave 25.8 + 0.998 · steps with a worst residual of **415 cycles**. At
  16 x 16 the fit was 5 + 1.00 · steps, exact. The span it fits runs from the core's first `B` block to its
  last, so a panel that waits on the loader would show there; that cause is not checked. With the fit
  filed (and the 16 x 16's sequencer constants) the lone search ran 92 cycles long in pysim, against 49
  on the default model; the record was not filed, and pysim prices the 8 x 8 core on its default model.
- **The study's model**: `SearchUnit(engine="fed", A=8)`, `units.ENGINE_FED_CYCLES[8]` = **3,980** (4,554
  less the 574 to the block's last word in the engine), and `intake_cycles()`, the cycles from the
  reader's last word to the engine's: 256 at 8 x 8 on one 512-bit bank, 0 at 16 x 16
  (`units.FED_WORD_BITS`). The model then gives a search alone 4,553 cycles (16 x 16: 2,032). Its reader is
  released at its own last word, the device's only at the engine's, so at 8 x 8 a bank shared by several
  units is held 256 cycles a search longer at RTL than in the model.

The loop-depth check flags the link into the engine as at 16 x 16 (a 512-word burst through depth 2, on
the cycle sequencer -> engine -> sequencer); the RTL runs show the loop live. The gates: the fast tests at
both sides (pysim, the re-wording, the model), `-m vitis` csim at both, `-m xsi` the five scenarios at
8 x 8 (`WANT_XSI_GATES` 429).

### Both systolic units implemented (2026-11-29): out of context at 4 ns -- branch `lab/engine-fed-8`

The request of 2026-11-29: each unit -- the sequencer, its fed `SystolicEngine`, its `MemRStream` -- as
`search_build` csynth's it, `export_design -flow impl` in its project (Vivado 2025.1: out-of-context
synthesis, placement and routing at the solution's 4 ns), against csynth (Vitis HLS 2025.1)
(`examples/aoa_detect/search_impl.py` -> `search_impl.json`; the reader `examples/systolic/fed_impl.py`'s).

| unit | WNS | achieved | LUT | FF | DSP | BRAM_18K (RAMB36, RAMB18) | URAM | Vivado |
|---|---|---|---|---|---|---|---|---|
| **16 x 16** (`aoa_srch`) | **-1.108 ns** | 5.108 ns | 106,780 | 190,938 | 1,066 | 366 (146, 74) | 0 | 7,654 s |
| csynth's estimate | (2.92 ns est.) | | 192,669 | 274,280 | 1,067 | 534 | | |
| **8 x 8** (`aoa_srch_a8`) | **+0.120 ns** | 3.880 ns | 37,289 | 52,960 | 291 | 363 (148, 67) | 0 | 2,233 s |
| csynth's estimate | (2.92 ns est.) | | 75,790 | 89,701 | 291 | 450 | | |

Implemented over csynth: LUT 0.55 and 0.49, FF 0.70 and 0.59, DSP 1.00, BRAM 0.69 and 0.81. Beside the
engine alone as `aoa_points` builds it (`plans/systolic_engine_fed.md`, the same flow): the 16 x 16 unit adds 20,886 LUT, 41,821 FF,
23 DSP and 100 BRAM_18K to its engine's 85,894 / 149,117 / 1,043 / 266; the 8 x 8, 8,918 / 15,565 / 15 /
104 to 28,371 / 37,395 / 276 / 259.

**Missed: the 16 x 16 unit does not close at 4 ns** (TNS -29,124 ns; about 196 MHz, the engine alone 206).
Its worst path is the engine's, as alone: the core's step loop, from its pipeline control
(`ap_enable_reg_pp0_iter6`) to the partial-sum store's write (`accs_r_25`, LUTRAM), 5.007 ns, 93.5 % routing,
5 levels (LUT2, two LUT6, MUXF7, MUXF8). The 8 x 8 unit closes with 0.120 ns to spare (its engine alone
0.231): its tightest path is that store too, a write address, 3.771 ns of routing at no logic level.

### The engine's timing against the array's size (2026-11-29) -- branch `lab/engine-scale`, from `lab/engine-fed-8` `3075fae3`

The request of 2026-11-29. The 16 x 16 systolic unit misses 4 ns (WNS -1.108 ns, `search_impl.json`), its worst
path the core's step loop control to the partial-sum store's write (LUTRAM), 93.5 % routing. The array is
systolic -- operands and flags move neighbour to neighbour -- but three things are driven centrally to all
`R x C` elements, so they grow with the array: (a) the partial-sum store and its write control, (b) the
drain, a central read of the shadow registers indexed by `dn`, (c) the step loop's global stall and enable.
Three fixes, each an option of the core, default off (`waveflow.linalg.systolic_engine.CORE_OPTIONS`,
`with_core_options`; `systolic_engine_core_task.h`'s `OPT`). Vitis HLS / Vivado / xsim 2025.1, `xczu48dr` out
of context at 4 ns (`export_design -flow impl`).

**The options** (commit `d5e10db5`):

- **`no_store`** (1): at `Pmax` 1 an output is one panel, so the store is never written or read: it is not
  built, and no element has an `S_STORE` path.
- **`systolic_drain`** (2): a group is due the step after the flag leaves its last element -- when the
  central drain reads it today -- and the drained tile's destination and index ride with the flag. A tile
  bound for the store is written from its own row; a group bound for `C` waits `i` steps in its row's hold
  register and enters an output bus (a register a row, moving down), leaving the bottom `R` steps after the
  central drain's time, one a step, in its order. No central mux, no counter fanned out; the command's
  run-out `R` steps longer.
- **`free_run`** (4): the step loop as `PIPELINE style=frp` -- in the generated RTL the stall is gone from
  every register's enable (`ap_block_pp0_stage0_11001` the constant 0) and Vitis puts a FIFO at `c_out` --
  and a firing zeroes only the control (the flags and what rides with them, the drain's state): a data
  value before its element's first flag never reaches `C`, so the clear fanned to every register (52,163
  loads at 16 x 16) is gone.

**Unchanged by default**: an engine without options names neither `GID` nor `OPT`; the 17 generated engine
tops hash identically; with no option the core's csynth Verilog is today's, file for file and line for line
up to names. (A first version drifted by 4 FF and 27 LUT: dead code -- `SDRAIN`'s carried destination --
in the element loop changed how Vitis ordered the live code; found by bisection over six variants, moved
to a loop of its own.) The bit-exact model is unchanged; an option moves the core's module identity (its
calibration records apart) and nothing else's; the cost model drops the partial sums under `no_store`. Every
existing engine gate passes (`-m vitis` and `-m xsi`, 42 and design 6's recorded xfail, 3 h 58 min); csim
bit-exact in 12 option cases; RTL `compare` clean at every build below.

**The engine** (`examples/systolic/engine_scale.json`, `engine`; `aoa_points`' search points: `Kmax` 256 in one
panel, `GRAM`, `Nmax` 256, 12.4-bit operands; the search back to back is `aoa_pair`'s second Gram matrix's end to
its last scan's; the default from `fed_impl.json` / `aoa_points.json`):

| 8 x 8, 256-bit | WNS | LUT | FF | DSP | BRAM_18K | step loop | search b2b | worst path |
|---|---|---|---|---|---|---|---|---|
| default | +0.231 ns | 28,371 | 37,395 | 276 | 259 | 7 | 2,118 | the store's write |
| `no_store` | +0.104 ns | 22,075 | 29,896 | 276 | 245 | 8 | 2,120 (+2) | control into a column delay line (`bd_i`) |
| `systolic_drain` | +0.252 ns | 33,226 | 51,109 | 276 | 259 | 6 | 2,132 (+14) | the store's write address (`pq`) |
| `free_run` | +0.216 ns | 28,326 | 37,508 | 276 | 259 | 7 | 2,116 (-2) | `frp`'s stage valid into a DSP's enable |
| all three | +0.307 ns | 29,202 | 37,975 | 276 | 259 | 7 | 2,132 (+14) | `frp`'s stage valid into a DSP's enable |

| 16 x 16, 512-bit | WNS | LUT | FF | DSP | BRAM_18K | step loop | search b2b | worst path |
|---|---|---|---|---|---|---|---|---|
| default | **-0.847 ns** | 85,894 | 149,117 | 1,043 | 266 | 6 | 612 | the store's write |
| `no_store` | **+0.096 ns** | 76,988 | 93,462 | 1,043 | 266 | 7 | 614 (+2) | the stage enable into a shadow register (`sh_r`) |
| `systolic_drain` | -0.276 ns | 108,847 | 191,191 | 1,043 | 266 | 6 | 644 (+32) | the loop's exit into a delay line's enable (`bd_r`, a BUFGCE) |
| `free_run` | -0.866 ns | 85,565 | 148,517 | 1,043 | 266 | 6 | 610 (-2) | `frp`'s stage valid into the store's write |
| all three | **-0.589 ns** | 92,535 | 181,413 | 1,043 | 251 | 7 | 644 (+32) | `frp`'s stage valid into a drain hold register's enable (`hr_i`) |

(`no_store` at 16 x 16: implemented in step 4's build of the same csynth -- LUT, FF, DSP, BRAM_18K and the step
loop identical -- this build's own run was lost when `/home` filled.) Every build bit-exact at RTL (`compare`, the
three workloads); csynth's estimate 2.92 ns throughout.

**The unit** (`SearchDevice`, `engine_scale.json`, `unit`; its five scenarios through `compare`, every result the
golden's; "after the block" is the job alone less pysim's read, as `units.ENGINE_FED_CYCLES`):

| unit | WNS | LUT | FF | DSP | BRAM_18K | alone / back to back | after the block |
|---|---|---|---|---|---|---|---|
| 8 x 8, default | +0.120 ns | 37,289 | 52,960 | 291 | 363 | 4,554 / 4,554 | 3,980 |
| 8 x 8, `no_store` | +0.256 ns | 27,888 | 43,326 | 291 | 345 | 4,556 / 4,556 | 3,982 |
| 8 x 8, `systolic_drain` | +0.162 ns | 43,097 | 66,856 | 291 | 357 | 4,568 / 4,568 | 3,994 |
| 8 x 8, `free_run` | +0.200 ns | 36,719 | 52,841 | 291 | 354 | 4,552 / 4,552 | 3,978 |
| 8 x 8, all three | +0.175 ns | 35,965 | 61,618 | 291 | 351 | 4,568 / 4,568 | 3,994 |
| 16 x 16, default | **-1.108 ns** | 106,780 | 190,938 | 1,066 | 366 | 2,033 / 2,033 | 1,715 |
| **16 x 16, `no_store`** | **+0.089 ns** | 88,150 | 128,415 | 1,066 | 366 | 2,035 / 2,035 | 1,717 |
| 16 x 16, `systolic_drain` | not implemented | | | | | 2,065 / 2,065 | 1,747 |
| 16 x 16, `free_run` | not implemented | | | | | 2,031 / 2,031 | 1,713 |
| 16 x 16, all three | not implemented | | | | | 2,065 / 2,065 | 1,747 |

The 16 x 16 unit with the store compiled out closes at 4 ns (3.911 ns achieved): its worst path the central
drain's row index to its replicated copy (`i`, 3.890 ns, 98 % routing, no logic level) -- the drain, (b), next.
The 16 x 16 unit's other three option sets were built and run at RTL (bit-exact, their cycles above) but not
implemented: stopped as asked (the study's supervisor, 2026-11-29). `units.ENGINE_FED_OPT_CYCLES` holds the
measured "after the block" cycles by option set (`SearchUnit(engine="fed:<set>")`); `ENGINE_FED_CYCLES`, the
default's, is unchanged.

**What each costs in cycles**, at RTL: `no_store` +1 a command (the step loop one stage deeper: Vitis
re-scheduled the rounding into a stage of its own); `systolic_drain` the run-out's `R` steps, +16 a command at
16 x 16 and +7 at 8 x 8 (one stage less there); `free_run` -1 a command; all three: +16 and +7. pysim models the
drain's run-out (`EngineCore.steps`); the stages come with the core's calibrated phase -- filed for all three at
both points (`engine_core-725709b9`, 16 x 16; `engine_core-bfe3696a`, 8 x 8: `6 + 1.00 · steps`, exact), the
other option sets on the seed until calibrated.

**Fix 3 -- two hypotheses, both failed; stopped, as the rule says.** (1) `PIPELINE style=frp` with only the
control zeroed: the stall left every register's enable (the step module's `ap_block_*` the constant 0, Vitis 2025.1)
and the 52,163-load clear went, but the stage valid (`frp_pipeline_valid`) still reaches every multiplier's clock
enable and every state register's -- at 16 x 16 alone -0.866 ns, **4.866 ns achieved**, its worst path that valid
into the store's write (`accs_r`, 4.789 ns, 92 % routing, 5 levels); at 8 x 8 with all three the valid into a DSP's
`CEA1` (3.515 ns, 98 % routing). (2) The element's four products bound at DSP latency 0 (`BIND_OP`, a probe at 8 x 8
with all three: csynth and Vivado synthesis): no multiplier has an enable left (0 `ce` ports, the step loop 6 stages),
but the enable moved, not went -- the parent's hand-off of the loop's state (Vitis keeps a pipelined loop's state in
the calling module, each register loaded under one enable) is now a 15,886-load net (11,920 without the probe), and
synthesis's estimate fell from +1.541 to +1.035 ns. What remains of (c) is where Vitis puts a loop's state, which
neither a pipeline style nor a binding reaches; the probe is not in the option.

**The scaling check** (the engine with all three, `engine_scale.json`; WNS at 4 ns, Vivado 2025.1):

| array | word | WNS | LUT | FF | DSP | BRAM_18K | worst path |
|---|---|---|---|---|---|---|---|
| 4 x 4 | 128-bit | +0.362 ns | 7,117 | 11,756 | 89 | 243 | the `B` block's ping-pong pointer into a BRAM address |
| 8 x 8 | 256-bit | +0.307 ns | 29,202 | 37,975 | 276 | 259 | `frp`'s stage valid into a DSP's enable |
| 16 x 16 | 512-bit | **-0.589 ns** (4.589 ns) | 92,535 | 181,413 | 1,043 | 251 | `frp`'s stage valid into a drain hold register's enable (4.485 ns, 95 % routing, two LUT2) |

**Not flat**: with all three, WNS falls from +0.36 and +0.31 ns to -0.59 ns at 16 x 16 -- the free-running loop's stage valid reaches every state register, and the drain's holds and bus add 42 k of them (16 x 16, all three: TNS -2,259 ns). `no_store` alone is flat over the two sizes it was implemented at (+0.104 ns at 8 x 8, +0.096 at 16 x 16). (4 x 4's search is bound by its 128-bit input: 8,252 cycles back to back.) The 8 x 8 BRAM counts differ (245 against 259) by Vivado's packing of the shallow banks only: csynth's count is 277 for every option set. **32 x 32 was not measured**: its build
was stopped after about 4.3 hours, as asked, and not implemented -- its csynth had finished (3 h 54 min, peak 6.1 GB,
Vitis HLS 2025.1: 4,115 DSP of the part's 4,272, 1,017,476 LUT and 1,365,196 FF estimated against 425,280 and 850,560;
implementations here come in at 0.4 to 0.55 of csynth's LUT, so it would likely not have fit) and its RTL simulation
was running. The scaling check covers 4 x 4 to 16 x 16. 24 x 24 is refused by the engine (`R <= L`, `L` a power of two).

#### Recommendation on the defaults -- for the user's approval (not applied)

1. **Make `no_store` the default wherever `Pmax` is 1.** It is the one option that closes 16 x 16: the engine
   +0.096 ns (from -0.847) and the systolic unit +0.089 ns (from -1.108), with less of everything (16 x 16:
   the engine 9 k LUT and 56 k FF fewer, the unit 19 k and 62 k), for one cycle a command (the search 614
   against 612; the unit's 2,035 against 2,033). It cannot apply where `Pmax` > 1, so the centre, the LTBF
   points and the as-built search points keep the store and their tops. Make it by naming `OPT` 1 (the
   composite adding `no_store` when `Pmax` is 1), so the module identities move with the hardware -- not by
   compiling the store out at `PMAX` 1 unconditionally (step 4's form), which keeps the identities and so
   would leave every old timing record silently in force on a core that is a cycle slower.
   **What that needs, every `Pmax`-1 engine** (the fed points `r8c8_256` and `r16c16_512`, the search's fed
   points, the systolic unit's engines at 8 x 8 and 16 x 16, any example built on them): their tops rehash;
   the core's timed phase re-measured at each calibrated point (`fed_measure calibrate`: the fed points' and
   the 16 x 16 unit engine's `engine_core-c2782dd4`); the cost model's five fed points re-scored (DSP and
   BRAM_18K unchanged -- the store is LUTRAM, csynth's BRAM the same -- LUT and FF fitted again or re-scored,
   the partial sums' term 0 by construction); the exact-cycle gates moved by their measured +1 a command
   (`FED_SEARCH_ENDS` 590 / 1,136 / 1,202 / 1,748 -> 591 / 1,138 / 1,205 / 1,752; the unit's `WANT_ALONE`
   2,033 -> 2,035 and 4,554 -> 4,556), pysim's `SEQ_FIXED_CYCLES` / `SEQ_TAIL_CYCLES` re-fitted so the unit
   stays exact, `units.ENGINE_FED_CYCLES` 1,715 -> 1,717 and 3,980 -> 3,982; `aoa_points.json`,
   `fed_impl.json`, `search_impl.json` and design 6 (`dut_real.json`, its p99 and its recorded xfail)
   measured again; the guide's numbers.
2. **Keep `systolic_drain` an option.** At 16 x 16 it costs 16 cycles a command (644 against 612) and 42 k
   FF, and buys nothing measured once the store is gone; with `free_run` it fails 16 x 16 (-0.589 ns). The
   drain is the 16 x 16 unit's next limit with `no_store` (its row index, 3.89 ns), so it is the option to
   reach for when that margin runs out.
3. **Keep `free_run` an option.** It saves a cycle a command at equal resources, but it does not remove the
   global enable (two hypotheses), alone it changes nothing at 16 x 16 (-0.866 ns), and as a default it would
   rehash every engine top, `Pmax` > 1 included, and void every core record and the cost model's points.
4. **Beyond 16 x 16** the options are not enough: what stays global is Vitis's hand-off of the step loop's
   state to the calling module under one enable. A flat line would need the array's state out of that
   hand-off -- the array as a dataflow of row tasks, each with its own control, say -- a plan of its own.
