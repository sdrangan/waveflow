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
