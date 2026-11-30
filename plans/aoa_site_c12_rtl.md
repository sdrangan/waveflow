# Plan: the emitter detector at C = 12 at RTL -- the three-sector site's front end, controller and DUT

**Status: READY for the lab machine, 2026-11-29**, after `lab/engine-scale` is finished and pushed.
Written in the cloud session (`session_01HnWt83xJd8WQD1tucM3tLx`) for the study's v4
(`plans/aoa_sionna_workload.md`, `plans/aoa_study_handoff.md`). The pysim model it must match is on
`claude/tender-dijkstra-vg12rz`: `examples/aoa_detect/capture.py`, `ring.py`, `system.py` (each takes
`wpc`, sample words a cycle), `dse/space.py` (`designs("v4")`), and the gates
`tests/examples/test_aoa_rt_workload.py`.

**For the agent picking this up:** read this file and *Read first*; work on a new branch
`lab/aoa-site-c12` from `origin/claude/tender-dijkstra-vg12rz`; commit and push after each part; no merge
or PR unless asked; the venv; the tool version (Vitis / Vivado 2025.1) next to every measured number; at
most two hypotheses before stopping; never loosen a tolerance. Before writing a body, read
`docs/guide/vectorization/hls/loop_optimization.md` and load the `waveflow-kernel-hls` and
`waveflow-device` skills. Where this plan proposes a form and the code shows a better one, choose it and
write down why.

## Why

The study's v4 workload is the ray-traced Denver site with **three sectors**: `C = 12` streams (three
sectors of four frequency channels, stream `j = s * 4 + f`), one emitter per frequency heard in every
sector it reaches. These are the user's decisions (2026-11-29), not to be revisited here:

- `C = 12`, so the line rate is `12 x 256` sample words a block of 2,083 cycles at 250 MHz: **1.47 words
  a cycle**. The capture takes **two 512-bit sample words a cycle** (`wpc = 2`), into ring banks that sum
  to 1,024 bits: **2 x 512** or **4 x 256** (channel `j` in bank `j % n_banks`; 12 channels do not split
  into 8 banks).
- The ring's `R` is **2, 4 or 8** (`R = 16` is 96 URAM at `C = 12`; the part has 80).

pysim models all of it already, uncalibrated where C = 12 is new: the capture's sample path at two words a
cycle, its end of block at C = 12 (`END_CYCLES` was fitted at C = 8), the controller at C = 12, and a
256-bit window and crossbar (no platform record: `ring.ProxyTimedWindow` extrapolates from 512). The
paper's claim (pysim matches RTL on the whole DUT) must hold on this configuration, so each of these is
measured, and the whole DUT is checked against pysim at the end.

**A ring bank's depth is not a power of two at C = 12** (`R * 6 * 256` words at 2 x 512: 12,288 at
`R = 8`). A `bram_t2p` window requires one (`waveflow/hw/mm_bram.py`: it addresses `mem[addr[AW-1:0]]`),
so pysim pads each bank memory to the next power of two (`RingLayout.mem_words`; the resource model
counts the padding: 16 / 32 / 64 URAM at `R` = 2 / 4 / 8). Build it padded. Separately, report whether a
non-power-of-two depth would be safe for this ring (it never addresses past `bank_words`) and what it would
save; **propose** a Waveflow change if so, do not make it.

## Parts

### Part A: the capture at two words a cycle

1. **The sample stage's body** (`examples/aoa_detect/src/aoa_capture_task.h`): `s_samp` two sample words
   a beat (1,024 bits; the stream order of `capture.sample_burst`, so a beat is two adjacent channels of
   one sample), each word to its bank at its channel's address, both channels' `|x|^2` accumulated,
   II = 1; the generated lane routines, never a word packed by hand. Bodies for 2 x 512 and 4 x 256,
   templated on `C`, `R` and the bank width; the header word first, as now. The `C = 8` bodies stay as
   they are (their gates must still pass).
2. **The decide stage at C = 12, with sector gating** (the user's decision, 2026-11-30): the same body
   at `C = 12` (catch-up on and off, `n_cred` 4 and 16), and an arrival's bit gated as
   `golden.sector_gate` does it: with 3 sectors of 4 frequency channels, a stream's arrival crossing
   counts only if its block energy shifted left `gate_shift` = 1 bit is at least the largest of its
   frequency's three sectors (a shift and a compare per stream, beside the threshold compare; the gated
   bit is the one catch-up keeps). pysim: `CaptureKernel(n_sect=3, gate_shift=1)`; the gates' workload
   is then `dse.oracle`'s `siteg` (`golden_kw`).
3. **Gates** (the C = 8 gates' forms, `plans/aoa_capture_rtl.md`):
   - csim: the body on a block of the site workload equals pysim's `CaptureKernel(C=12, wpc=2)`: the
     energies and every ring word, at both bank counts;
   - csynth: II = 1 at 4 ns at both bank counts, the clock estimate and resources;
   - XSI: 24 blocks of `timing_workload(mode="rt", C=12, n_sect=3, seed=5)`, the golden's thresholds,
     the controller answering at once as the golden decides: every notification word for word, the
     counters, at both bank counts; with catch-up and without; `n_cred = 1` never answered (a drop, the
     sample path never stalls);
   - the end-of-block cost at C = 12, blocks paced at 2,083 cycles: refit `END_CYCLES` (and
     `FOUR_BANK_CYCLES`'s analogue for 4 x 256) and say whether the cost grows with `C`;
   - the ring read back over the crossbar after the run.
4. **Implementation** out of context at 4 ns (Vivado 2025.1): the front-end device at `R` = 2, 4, 8 and
   both bank counts: WNS, LUT, FF, URAM (pysim's model: 16 / 32 / 64), BRAM.

### Part B: the controller at C = 12

The controller's body (`src/aoa_controller_task.h`) at `C = 12`: csim against pysim's `Controller`,
the XSI gates of Part C of `plans/aoa_devices_rtl.md` at `C = 12` (messages word for word; the message
cycles against pysim's `msg_cycles`). Refit only if they differ, and say so.

### Part C: the readers at C = 12, and the 256-bit window

1. The search sequencer and the check unit read a channel's block by `RingLayout` at `C = 12`: rebuild
   them at 2 x 512 (the 512-bit path, as v3's one bank) and 4 x 256, and run their XSI gates at C = 12.
2. **The 256-bit window and crossbar**: no record exists. Measure them as `plans/aoa_wide_ring_calib.md`
   measures a new width (one reader, then two on one bank), file the records beside the 128- and
   512-bit ones, and check pysim against them (`ring.RECORDED_BITS` then includes 256).

### Part D: the whole DUT at C = 12 at RTL against pysim

**As revised 2026-11-30** (the supervising session, for the user): the workload is the gated site,
`dse.oracle`'s `siteg` (seed 1, 500 blocks); the search unit `fed:no_store` (`oracle.system_kw` picks it
for v4); the ring stays block RAM (the exact-depth `bram_t2p` is a separate Waveflow task: do not build
it here; R = 8 implementations may use the cascade cap of 4). The five designs (`space.Design`, all
`wpc=2`; util under the block-RAM model):

| # | n_banks | A | n_search | n_check | R | n_cred | catch_up | util |
|---|---|---|---|---|---|---|---|---|
| 1 | 2 | 16 | 2 | 1 | 8 | 16 | True | 0.77 |
| 2 | 2 | 16 | 2 | 2 | 4 | 4 | True | 0.56 |
| 3 | 4 | 8 | 4 | 1 | 4 | 16 | True | 0.86 |
| 4 | 2 | 8 | 2 | 2 | 8 | 16 | False | 0.76 |
| 5 | 4 | 16 | 1 | 1 | 2 | 4 | False | 0.28 |


As Part E of `plans/aoa_devices_rtl.md` with the real units: **five v4 designs** spanning the space
(both bank counts, `R` = 2 / 4 / 8, one to four search units, both array sides), on 500 blocks of
`timing_workload(mode="rt", C=12, n_sect=3, seed=1)` (`dse.oracle`'s `site` workload): RTL against pysim
per design for p99 of a search's decision time, the loss (`score.score_sectors`, any sector) and the
stream-level loss, late reads and drops; Spearman over the five. Also xsim's speed (cycles a second) on
the whole DUT at C = 12.

### Part E: records and docs

The platform records (the capture's end-of-block cycles at C = 12, the 256-bit window), the pysim
constants they replace, `docs/examples/aoa_detect/timing.md` and `arch.md` (the front end at two words a
cycle), and a *Record* section at the end of this file. `pytest tests/docs` passes.

## Order and stops

| Part | Done when | Then |
|---|---|---|
| 0 | baseline: `tests/examples/test_aoa_*.py` and the C = 8 XSI gates pass on the branch | record the counts |
| A | the capture's gates pass at both bank counts; implementation numbers recorded | **stop and report** |
| B | the controller's gates at C = 12 | continue |
| C | the readers' gates; the 256-bit records filed | continue |
| D | five designs at RTL against pysim | **stop and report** |
| E | records and docs | push |

If two words a cycle does not close at 4 ns, stop at Part A with the worst path and at most two
hypotheses; do not change the design (`C`, `wpc`, `R`, the banks) without the user.

## Read first

- `plans/aoa_sionna_workload.md` (the site, the metric), `plans/aoa_capture_rtl.md` (its *Record*: how the
  C = 8 capture was built and gated), `plans/aoa_devices_rtl.md` (Parts C and E)
- `examples/aoa_detect/capture.py`, `ring.py`, `system.py`, `score.py` (`score_sectors`), `workload.py`
  (`n_sect`), `dse/space.py` (`V4`, `SPACE_V4`), `dse/oracle.py` (`site` workloads)
- `tests/examples/test_aoa_rt_workload.py` (`test_the_dut_at_twelve_channels_answers_as_the_golden`,
  `test_the_ring_at_twelve_channels_takes_two_words_a_cycle`), `tests/examples/test_aoa_capture*.py`
- `docs/guide/vectorization/hls/loop_optimization.md`, the `waveflow-kernel-hls` and `waveflow-device`
  skills

## Record

(The lab appends its record here.)
