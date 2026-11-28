# Plan: the emitter example's front end at RTL -- the capture kernel's HLS body and its device

**Status: READY for the lab machine, 2026-11-28**, after `plans/stream_width_and_views.md` (Stages 4 and
5 first, on its branch). Written in the cloud planning session for `docs/examples/aoa_detect`; the
pysim model it must match is `examples/aoa_detect/capture.py` (`CaptureKernel`, `CaptureBench`), the
ring's layout `examples/aoa_detect/ring.py` (`RingLayout`), the results that chose the shape
`docs/examples/aoa_detect/results.md`.

**For the agent picking this up:** the same rules as `plans/bram_window_port_b.md`: read this file and
*Read first*, work on a new branch `lab/aoa-capture-rtl` from `origin/main`, commit and push after each
stage, no merge or PR unless asked, the venv, the tool version (2025.1) next to every measured number,
at most two hypotheses before stopping, never loosen a tolerance. Before writing the body, read
`docs/guide/vectorization/hls/loop_optimization.md` and load the `waveflow-kernel-hls` and
`waveflow-device` skills. Where the plan proposes a form and the code shows a better one, choose it and
write down why.

## Why

pysim's first results (`results.md`) rest on the capture kernel's model: its one word a cycle into the
ring, its notifications at the block's end (`END_CYCLES = 16`, analytic), its credits and drops. This is
the first block of the design whose RTL can now be built -- port B is joined
(`plans/bram_window_port_b.md`), streams may be wider than the bus and views larger than 4 KB
(`plans/stream_width_and_views.md`) -- so it is the first gate of the design against pysim, and it
replaces the analytic end-of-block cost with a measured one.

**Two ring shapes, the first the default:**

- **one bank of 512 bits** (`n_banks=1`): the best point in `results.md` (41 timing misses against 155
  for four banks), with a 512-bit bus, so the sample stream is the bus width;
- **four banks of 128 bits** (`n_banks=4`): the 128-bit bus, the sample stream wider than it (Part A of
  the last plan). Your Stage 3 found that four banks behind one adaptor share its front, so readers of
  different banks take turns; pysim gave each bank its own port. Measure it (Stage 3 below), as that
  decides whether the four-bank points of `results.md` are reachable at all.

## What to build

1. **The kernel's HLS body** (`examples/aoa_detect/src/aoa_capture_task.h` or the repository's place
   for an example's bodies, as `examples/bram_ring/src/`): one firing a block, as the pysim model.
   - The sample loop: each 512-bit word written to its bank(s) through the `bram` port(s) at its
     channel's address, and $|x|^2$ of its 16 antennas added into the channel's accumulator, II=1, the
     word unpacked by the generated lane routines (`CInt16` array utils), never by hand.
   - The slot's header word written first, into the header memory (`ring_hdr`, bank-width words).
   - At the block's end: the state messages drained without blocking, then the thresholds, then
     departures first and arrivals round-robin, a notification only with a credit free, otherwise a
     drop counted; then the `Counters` message. The messages' C++ from their schemas
     (`examples/aoa_detect/schemas.py`).
   - **Catch-up** (`CaptureKernel(catch_up=True)`, added 2026-11-28, now part of the design to build:
     `results.md`, *Catch-up notifications*): per channel, the ring's last `R` blocks' two crossing
     bits (energy below the departure threshold, at or above the arrival one) and a `since` index set
     when an answer lands; a notification names the earliest block in `[max(since, n - R + 2), n]`
     whose bit for the channel's state is set, its slot `b % R` and its energy. Build it as a template
     flag, so `catch_up=False` is the same body with the history off, and gate both.
   - Follow "do not decide, compute and commit in one iteration" for the end-of-block logic.
2. **The front-end device**: the kernel, the ring's windows (port B the kernel's, port A on the bus,
   the full-rate leaf `mm_bram_port_pipe`), the header window, and whatever view carries the thresholds
   in and the counters out (the pysim model has them as streams `s_cfg` / `m_count`; use the closest
   existing pattern -- a `RegBank` view feeding a stream, as `examples/regmap` or `mm_fir` -- and say
   which). One adaptor, views placed by size.
3. **The system for the gates**: the device on a crossbar with a `MemRStream` reader (as the last
   plan's `wide_ring`), the sample source a testbench stream driver replaying a file of the workload's
   blocks (`sample_burst`, `render`-style, as `RfFileSource`), the controller a testbench stand-in:
   a stream sink on `m_notif`, and a driver on `s_state` answering by script (the pysim bench's
   `answer` functions: at once / never / a fixed set).

## Tests and gates

| Gate | What it shows | Marker |
|---|---|---|
| The body's csim | the body on a block of samples: energies and the ring's words equal the pysim model's | `-m vitis` |
| Notifications equal pysim's | 24 blocks of `Workload(WorkloadConfig(seed=5))`, the golden's thresholds, the controller answering at once as the golden decides (`tests/examples/test_aoa_capture.py`'s `_golden_answer`): every notification word for word, the counters, at 1 and 4 banks | `-m xsi` |
| Catch-up | the pysim gate `test_catch_up_recovers_the_edges_a_pending_channel_missed`: a stand-in answering 3,200 cycles late; with catch-up the notifications are the golden's jobs, without it the later edges are seen late; RTL equal to pysim in both | `-m xsi` |
| No credit, a drop | `n_cred=1`, never answered: one notification, the drops counted, the sample path never stalls (the pysim gate `test_with_no_credit_a_notification_is_dropped_and_counted`) | `-m xsi` |
| The ring read back | after the run, a `MemRStream` reads the last `R` slots' blocks and headers over the crossbar: equal to the samples | `-m xsi` |
| The end-of-block cost | blocks paced at 2,083 cycles: the notification's cycle after its block's last word, RTL against pysim; refit `END_CYCLES` to it | `-m xsi` |
| Readers of two banks | four banks: two `MemRStream`s reading blocks of different banks at once, their read times against the same pair on one bank, and against pysim's per-bank ports (`tests/examples/test_aoa_units.py`'s `test_two_reads_on_one_bank_share_its_port`) | `-m xsi` |

Add the XSI gates to `WANT_XSI_GATES`. The kernel's csynth: report II, the clock estimate at 4 ns, and
its resources.

## Platform files

- The capture kernel's end-of-block cycles: a module record under the platform's `modules/`, if the
  measurement is a timing model the kernel loads (as the stream blocks'); otherwise a constant with its
  source in `capture.py` and `timing.md`. Say which.
- If the two-bank gate shows the shared front, a record (or the crossbar's settings) from which pysim
  can model it, and the form it should take (a slave adaptor holding the windows as views is the RTL's
  device; pysim's `MemSlaveAdaptor` now places views by size).
- The crossbar's settings at **512 bits** (`XBAR_SETTINGS` in
  `waveflow/calib/fixtures/bram_window_contention.py` were measured with 128-bit readers): measure them
  from the one-reader trace at 512 if they are not yet, and file them beside the 128-bit ones.

## Docs to update

| Page | What changes |
|---|---|
| `docs/examples/aoa_detect/timing.md` | *Capture and power detector*: calibrated, with the numbers; the end-of-block cost; the shared front |
| `docs/examples/aoa_detect/arch.md` | *The DUT and its devices*: the front end built at RTL; the ring's shape |
| `docs/examples/aoa_detect/results.md` | *What is not settled*: the four-bank points, if the shared front makes them unreachable |

## Stages

| Stage | What | Done when |
|---|---|---|
| 0 | Baseline: `tests/examples/test_aoa_*.py`, the wide-ring XSI gates | pass counts recorded |
| 1 | The body, its csim and csynth at 1 and 4 banks | csim equal to pysim; II=1 at 4 ns |
| 2 | The device and the system top; pysim of the same system equal to `CaptureBench` | the top generates; pysim gates pass |
| 3 | The XSI gates | notifications, drops, the ring, the end-of-block cost, two banks' readers |
| 4 | The platform files and the docs | records filed; `pytest tests/docs` passes |
| 5 | A *Record* section at the end of this file | committed and pushed |

Stop and report after Stage 3, before the docs, with the gate results.

## Read first

- `examples/aoa_detect/capture.py`, `ring.py`, `schemas.py`, `tests/examples/test_aoa_capture.py`
- `examples/bram_ring/` (`wide_ring.py`, `src/wide_ring_task.h`, `wide_ring_build.py`) and
  `tests/examples/test_wide_ring_xsi.py`: the closest built device
- `docs/guide/vectorization/hls/loop_optimization.md`, the `waveflow-kernel-hls` and `waveflow-device`
  skills
- `plans/stream_width_and_views.md` (its *Record*), `plans/bram_window_port_b.md`

## Record

### Stage 0 (2026-11-28): the baseline

On the lab machine (Ubuntu 24.04, 8 cores), branch `lab/aoa-capture-rtl` from `origin/main` `71694a35`, the
venv's Python 3.12; Vitis HLS / Vivado xsim 2025.1, system g++ 13.3. No other tool job running.
`plans/stream_width_and_views.md`'s Stages 4 and 5 were finished first, on its branch
(`lab/stream-width-views`, `c0a6cb17`), not yet in `main`.

| Run | Passed | Time |
|---|---|---|
| `tests/examples/test_aoa_capture.py` | 14 | 1.2 s |
| `tests/examples/test_aoa_detect.py` | 14 | 6.5 s |
| `tests/examples/test_aoa_study.py` | 2 | 7.1 s |
| `tests/examples/test_aoa_system.py` | 7 | 10.0 s |
| `tests/examples/test_aoa_units.py` | 10 | 1.9 s |
| `-m xsi` `tests/examples/test_wide_ring_xsi.py` | 17 | 5.7 s |

No skips, no failures. The wide-ring gates reused this worktree's builds (`examples/bram_ring/wide128/`,
rebuilt from empty in `plans/stream_width_and_views.md`, Stage 3). `WANT_XSI_GATES` is 359.

### Stage 1 (2026-11-28): the body, its csim and csynth

**The body** (`examples/aoa_detect/src/aoa_capture_task.h`): one firing a block, two functions a bank
count (`aoa_capture_1b_task`, `aoa_capture_4b_task`: their bank-write loops and their ports differ)
sharing the energy, the header and the end of the block, templated on `C`, `B`, `R`, the credits and
catch-up (`CU`, 0 or 1: the same body with the history's window one block wide), and on each framed
port's word type (the generator supplies `axi4s_word` at a top).

- **The sample loop**, II=1: each 512-bit word unpacked by the generated lane routine
  (`complex__int16_array_utils::read_boundary_lane<512>`) into its 16 complex samples; $|x|^2$ summed
  exactly (36 bits a word) into its channel's accumulator; the samples packed by the same routines into
  the bank word(s). The header (`SlotHeader::write_array`) is written with the block's first word, after
  its blocking read, so the firing begins with a read.
- **One bank**: each word is one bank word, written the cycle it arrives at
  `slot * C * B + j * B + s`.
- **Four banks**: channel $j$'s words go to bank $j \bmod 4$, so a bank receives a 512-bit word every
  fourth cycle and must write it as four 128-bit words -- four writes, one port. The loop staggers them:
  each bank keeps its last word as four packed bank words and writes lane $(t - b) \bmod 4$ of it at
  cycle $t$, so every port writes a word every cycle; the loop runs three cycles longer to finish the
  last words (2,052 cycles a block against 2,049 at one bank).
- **The end of the block**, every read non-blocking (`empty()`), every loop bounded: the answers (at most
  `NCRED`), the thresholds (at most 2: the register bank holds one snapshot at a time; pysim drains
  however many), this block's energies and two bits per channel into an `R`-deep history, then the
  decisions for every channel **before** any send (a hit and its block, catch-up's window a priority
  scan of `R - 1` bits), the credits free counted once, and the sends in pysim's order (departures by
  channel, then arrivals round-robin from `rr`).
- **State** kept as the golden keeps it, every scalar and per-channel array under `#pragma HLS reset`;
  the energies' and bits' history needs none (only blocks already written are read).

**Changes to the pysim model** (`examples/aoa_detect/capture.py`), each to make the model and the body one
algorithm, none changing a pysim result (`tests/examples/test_aoa_*.py`: 47 passed, unchanged):

- **Catch-up keeps two bits a block**, computed at the block's end against the thresholds then
  (`CaptureKernel.bits`), as the plan describes the hardware; pysim used to re-compare the stored
  energies with the *current* thresholds. The two differ only when the thresholds change while a block is
  in the window -- never in a gate -- and the bits are what an $R$-deep history costs in hardware (two
  bits, not a comparator a block).
- **`s_cfg` and `m_count` are a bus word wide** (`bank_bits`): they are the register bank's streams, and a
  view's leaf moves bus words; at one bank the bus is 512 bits. `system.py`'s two stand-ins follow.
- `endpoint_port_widths` (each port its endpoint's width at the top: the samples 512, the controller's
  messages 128), `build_fields`, the ring ports as attributes `ring_b<b>`, and `kernel_task()`.
- **The device type** `capture_kernel(n_banks=1, catch_up=True, n_cred=16, bram_leaf=...)`: its
  `mm_views` -- a window a bank, the header window, a register bank `regs` (`Thresholds` in, `Counters`
  out: the `mm_fir` pattern, a `RegBank` view feeding a stream) -- and its top's name
  (`aoa_capture_1b_cu`, `_4b`, `_c1`, ...). An instance whose values differ from the type's is refused.
  `kernel_top_spec` elaborates its csynth top as the system top does (a fresh kernel, the windows'
  twins).

**The build** (`examples/aoa_detect/capture_build.py`): one root a bus width (`rtl512/`, `rtl128/`,
gitignored): the stream utilities, the schemas at 128 and the bus width, the complex int16 lane routines
(generated from a `CInt16` that names `include/`), the reader's and writer's tops at the width, the body,
each variant's top and `.tcl` (`xczu48dr-ffvg1517-2-e` at 4 ns).

**csim** (`examples/aoa_detect/capture_csim.py`, `cg_pool`'s pattern): a design file instantiating the
body on top-level AXI-Stream words and plain arrays; a testbench that pushes the thresholds, then each
block's words, fires the body once a block, and answers each notification from a table pysim produced
(by `tx_id`), after that firing or the next; then dumps every notification and counter word and the
ring. Compared with the pysim `CaptureBench` (`ring="window"`) on the same blocks: every notification
word, every counter word, every bank word and header. Cases: `every` (each absent channel notified each
block, answered at once: every energy of 4 blocks seen), `golden` (24 blocks of seed 5, the golden's
thresholds and answers), `catchup` (the pysim catch-up gate's scenario, answers a block late: 4
notifications with catch-up, 3 without, as pysim), `nocredit` (never answered).

**csynth** (Vitis HLS 2025.1, `xczu48dr` at 4 ns, estimates):

| top | clock | DSP | FF | LUT | BRAM18 | samples (cycles) | end of block (cycles) |
|---|---|---|---|---|---|---|---|
| `aoa_capture_1b_cu` (the design) | 2.896 ns | 32 | 5,777 | 8,330 | 2 | 2,049 | 58-76 |
| `aoa_capture_1b` | 2.839 ns | 32 | 3,453 | 4,331 | 2 | 2,049 | 55-73 |
| `aoa_capture_4b_cu` | 2.896 ns | 32 | 7,492 | 10,489 | 2 | 2,052 | 58-76 |
| `aoa_capture_4b` | 2.839 ns | 32 | 5,168 | 6,490 | 2 | 2,052 | 55-73 |
| `aoa_capture_1b_cu_c1` | 2.896 ns | 32 | 5,737 | 8,237 | 2 | 2,049 | 54-56 |

Every loop II=1, the sample loop among them. The 32 DSPs are the 16 antennas' two squares. Catch-up
costs about 2,300 FF and 4,000 LUT (the bits' window scan and the energy history). **The end of the block
is 55-76 cycles in csynth's estimate, against the model's analytic `END_CYCLES = 16`**: its six short
loops each pay a pipeline fill; Stage 3 measures it at RTL and refits.

**Gates.** `tests/examples/test_aoa_capture_hls.py` (new): without tools 4 (the device type's views and
names, a mismatched instance refused; each port's width and pragma in the top at 1 and 4 banks; the
csim inputs are the bench's); `-m vitis` 22 in 3 min -- csim equal to pysim on every variant and case (17,
Vitis HLS 2025.1, 13 s each), and each variant's csynth meeting 4 ns with the sample loop at II=1 (5).
Before Vitis, the same 17 through g++ 13.3 against the HLS headers: the same results.

### Stage 2 (2026-11-28): two stages, the device, the systems

**Found first: the end of the block, in series, is slower than the samples.** Stage 1's body ran the
end of the block after the sample loop, in one firing: 2,049 + 55-76 cycles a block (csynth's estimate;
its *minimum* is 55). The samples come a block every 2,083 cycles (2,048 words and 35 idle), so the
kernel would fall behind every block -- against the model's own rule, *never stalls the sample path*.
pysim did not show it: it reads a buffered block's words without charging their 2,048 cycles, so its
end of the block overlaps the next block's arrival as if the hardware did. **The form chosen: the
hardware overlaps too** -- the kernel is a composite of two stages, a task each (the pipeline skill's
first rule: split for concurrency), joined by one message a block:

- `CaptureSamples` (`aoa_capture_samples_<n>b_task`): the sample loop, the ring and its headers, and the
  block's `BlockEnergy` (its index and each channel's energy: a new schema, `schemas.py`, a
  `DataArray` of `C` 48-bit sums; two 512-bit words, as an array field takes whole words) when its last
  word is in;
- `CaptureDecide` (`aoa_capture_decide_task`): on each `BlockEnergy`, the end of the block, unchanged.
- In pysim the composite keeps every port and attribute the other modules and tests read
  (`CaptureKernel.counts`, `.energies`, `.block`, the ring ports, ...), and its timing: `END_CYCLES`
  still runs from the block's last word, the message's own two words counted inside it. Every
  `test_aoa_*` result is unchanged (47 passed).
- csynth (Vitis HLS 2025.1, `xczu48dr` at 4 ns): the sample task **2,057 cycles a block** at one bank,
  2,060 at four -- inside 2,083, 26 and 23 cycles to spare -- and the decide task 57-80 beside it; the
  clock 2.896 ns (catch-up) and 2.839 ns (without), as before; at the design point 32 DSP, 6,297 FF,
  8,465 LUT, 2 BRAM18 (+520 FF, +135 LUT for the second task and its message). The 17 csims (now the
  two stages, fired in turn) and the 5 csynths of Stage 1's gate: passed again.
- Not the alternatives: a faster end of the block in series would have to fit 34 cycles in the worst
  case (16 answers and 8 notifications in one block's end), which its six short loops' fills alone
  exceed; a single-firing state machine interleaving the two would be the guide's last resort.

**The device** (`capture_kernel(...)` in `build_mm_device`, `mem_dwidth` the bank's width): the ring's
windows and the header window (port B the sample stage's, port A `mm_bram_port_pipe`) and the register
bank `regs` in one adaptor, placed by size -- at one bank the 1 MB bank at 0, the header window at 1 MB,
the register bank at 1 MB + 4 KB, a 2 MB span; at four, four 256 KB banks first. The thresholds in and
the counters out: **a `RegBank` view feeding a stream, as `mm_fir`** (its `regs`), the kernel taking a
commit at a block's end.

**The systems** (`examples/aoa_detect/capture_system.py`): the device, a `MemWStream` and a `MemRStream`
on a crossbar, as `bram_window_contention`'s fixture puts a writer and readers in the cut:

- **The host's two writes** -- the thresholds into the register bank's shadow, then COMMIT -- are the
  `MemWStream`'s, its command and data from two testbench drivers (the fixture's pattern: a scripted
  `SwHost` would make the run a host's).
- **The controller is a script.** No testbench model reacts to a notification at RTL, so the answers
  are scheduled: the reactive pysim `CaptureBench` runs the scenario, and each answer is sent
  `ANSWER_AFTER = 600` cycles after its notification ("at once": well after the RTL's notification,
  well before the next block's end, which is where the decide stage takes it) or the scenario's
  `answer_cycles` later. A driver on `s_state` plays them (`start_gap_cycles`, `burst_gaps`).
- **The controller's links are 64 deep, as the bench's.** At the default 2, three answers due at one
  block's end found the third still in the driver when the decide stage drained the link, and a
  channel stayed pending a block (found by the first pysim run: 39 notifications against the bench's
  46). At RTL a testbench port has no FIFO, but the driver offers each answer the cycle after the last
  is taken and the decide stage drains a cycle each, so every answer sent before a block's end is seen:
  the deep link is what models that.
- **The read-back**: after the run, the reader's commands (`start_gap_cycles` past the last block) read
  every channel block of the last `R` blocks and their headers, then the register bank's status (the
  last `Counters`).
- **Scenarios** (each paced at 2,083 cycles a block): `golden` (24 blocks of seed 5, the golden's
  thresholds and decisions, answered at once: 46 notifications), `catchup` (the pysim catch-up gate's:
  4 notifications with catch-up, 3 without), `nocredit` (one credit, never answered: 1 notification,
  10 drops), `endcost` (one emitter from block 2, never answered).
- `examples/aoa_detect/capture_system_build.py`: `codegen` and the system steps of each run, prefixed
  by its top, on the body's build root.

**Gates.** `tests/examples/test_aoa_capture_system.py` (new, 14): each of the six systems in pysim equal to
the bench -- every notification word, every read-back word -- with its counts; catch-up on and off
differing as in pysim; each system's top generating (the 512-bit sample net, port B bound on every ring
window and the header window, the register bank, the front's `LAW` 21); the windows placed by size.
`tests/examples/test_aoa_*.py`: 47 passed, unchanged. The Stage 1 gate on the two-stage body: passed
again (26, Vitis HLS 2025.1).
