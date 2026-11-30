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

### Part 0: the baseline (2026-11-29, branch `lab/aoa-site-c12` at `ffbc35d3`)

- `pytest tests/examples/test_aoa_*.py -m "not vitis and not xsi and not gem5 and not sionna"`: **129 passed,
  2 skipped** (`test_aoa_replay` needs `optuna`).
- The toolchain gates of the aoa examples (`-m "vitis or xsi"` over `test_aoa_capture_hls`, `_capture_xsi`,
  `_check_hls`, `_check_xsi`, `_controller_hls`, `_controller_xsi`, `_search_unit`, `_dut_xsi`,
  `_dut_real_xsi`), Vitis HLS / xsim 2025.1, from a clean copy of `ffbc35d3`: **95 passed, 4 xfailed** (each recorded before: `test_aoa_dut_xsi` d3 compare and rate, d4 rate, `test_aoa_dut_real_xsi`'s decision bound), 32 deselected, in 1 h 59 min; the C = 8 capture's share of them 44 passed.

### Part A: the capture at two words a cycle

**The bodies** (`src/aoa_capture_task.h`). Two sample tasks beside the C = 8 ones (untouched; every C = 8
top renders byte for byte as before, 8 tops hashed), templated on `C`, `B`, `R`, their bank memories padded
to a power of two (`ring2<...>::MEMW`, `RingLayout.mem_words`):

- `aoa_capture_samples_2b_w2_task` (2 x 512): a beat of 1,024 bits is channels `2k` and `2k+1` of one
  sample (`sample_burst`'s order), each word written to its bank at the beat's one address the cycle it
  arrives, both energies accumulated; `C * B / 2` = 1,536 beats a block at II = 1.
- `aoa_capture_samples_4b_w2_task` (4 x 256): a channel's 512-bit word is two bank words, and a beat's two
  channels go to one bank pair -- banks 0, 1 on even beats, 2, 3 on odd (`C / 2` = 6 is even) -- each bank
  writing the first half the beat its word arrives and the second the next, while the other pair takes
  that beat: every bank writes every cycle, 1,537 beats at II = 1 (one extra to finish the last words; the
  4 x 128 body's rotation with two phases instead of four).
- The words through the generated lane routines (`read_boundary_lane<1024>`, `write_array_lane<512>` /
  `<256>`), the header word with the block's first beat, as at C = 8.
- The decide stage is the C = 8 body at `C = 12`; only its message type comes from a traits
  `blk_msg<C>` (`BlockEnergy` / `BlockEnergy12`).

**A choice the plan did not make: the stages' link is 1,024 bits wide at C = 12** (`capture.blk_bits`; 512
at C = 8). With the 512-bit link the block message (`block_energy(12)`, 608 bits) is two words, and its
generated reader walks them with the energies at a variable index: csynth estimated the decide stage at
**4.130 ns** against the 4 ns target (Vitis HLS 2025.1; the C = 8 gate asks for under 4). At 1,024 bits the
message is one word and the reader one read: **2.873 ns**, and the top 6,851 LUT and 2,999 FF smaller
(hypothesis 1; no second needed).

**Gates** (`tests/examples/test_aoa_capture_c12.py`; the C = 8 gates' forms):

| gate | 2 x 512 | 4 x 256 |
|---|---|---|
| fast (pysim vs the golden, 24 site blocks; catch-up on / off): energies bit for bit, notifications = the golden's jobs, the ring's last `R` blocks and headers | pass | pass |
| csim vs `CaptureBench(C=12, wpc=2)`, every notification, counter and ring word (padded depth): catch-up on / off, 16 and 4 credits, one credit never answered | 4 / 4 | 4 / 4 |
| csynth (`xczu48dr`, 4 ns): the clock estimate, the sample loop's II | 2.873 ns, II = 1 (1,536 beats) | 2.873 ns, II = 1 (1,537 beats) |
| csynth resources of `aoa_capture_c12_<n>b_cu` (R = 8) | 11,367 LUT, 10,147 FF, 64 DSP, 2 BRAM_18K | 13,564 LUT, 12,142 FF, 64 DSP, 2 BRAM_18K |
| XSI `site` (24 blocks, the golden's thresholds, answered at once): notifications word for word, counters, the ring read back over the crossbar (24,585 / 49,161 words), `compare` | pass (21 notifications), catch-up on and off | pass, on and off |
| XSI `site_nocredit` (one credit, never answered) | 1 notification, 111 drops, read back | the same |
| XSI: the sample path never stalls (a beat a cycle after block 0's one start-up stall; blocks 2,083 cycles apart) | pass (3 runs) | pass (3 runs) |
| XSI: each notification within a cycle of pysim's refitted model; the last notification / read-back cycle | (32865, 82892) cu, (32851, 82892), (1621, 82892) c1 | (32866, 112076), (32852, 112076), (1622, 112076) |

All Vitis HLS / xsim 2025.1: 34 toolchain gates (`-m "vitis or xsi"`) in 5.5 minutes; the fast aoa set 141 passed,
2 skipped (the baseline's 129 and the 12 new).  The C = 8 capture's gates on the branch (`test_aoa_capture_hls`,
`test_aoa_capture_xsi`, `-m "vitis or xsi"`, their exact cycle counts included): **44 passed**, the 44 of the baseline.

**The end of a block at C = 12** (xsim 2025.1): the C = 8 model (`END_CYCLES` 41, 38 without catch-up, +3 at four banks)
put pysim 13-27 cycles early.  Refitted (`capture.END_CYCLES_C12`, `end_cycles_of(..., C)`): **67 with
catch-up, 53 without, +1 at 4 x 256** (the sample loop's one extra beat; 4 x 128's was 3), **-1 at one
credit** (C = 8: -2); every notification of the six runs within a cycle of RTL, 20 of each 21 exact.

**The cost grows with C**, from the decide stage's loops (csynth, Vitis HLS 2025.1): without catch-up
53 against 38 -- the bits and scan loops a cycle a channel (+4 each) and the notify loop's pipeline 11 deep
against 3 (its send slots are taken modulo 12 instead of masked by 8: +8, every block); with catch-up 67
against 41 -- besides those, the window scan at II = 2 (26 cycles against 11): a carried dependence on its
`hit[j]` flags (HLS 200-880), II = 1 at C = 8.  Both are a few dozen cycles of a 2,083-cycle block (the
decide stage runs beside the next block's samples), so the body is left as the C = 8 one, as the plan asks;
a local flag in the scan would remove the II = 2 (about 13 cycles) if the latency ever matters.

**Held (the supervising session, 2026-11-29, after the above was built and pushed):** the decide stage at
C = 12 is on hold -- the user may add per-frequency sector gating (notify only the strongest sector of each
frequency channel), pysim's model of it to come on `claude/tender-dijkstra-vg12rz` first.  What stands until
then is the C = 8 decide body instantiated at C = 12, unchanged but for its message type; provisional with
it: `capture.END_CYCLES_C12` (and its 4 x 256 and one-credit terms), the decide csim cases, the XSI gates'
notifications and `WANT_LAST`.  With gating these are rebuilt and refitted; the sample stage, its csim /
csynth and the ring read-back, and the implementation numbers (the worst paths are the sample stage and the
ring) stand.  No further decide-stage work (e.g. the scan's II = 2) until told.

**Implementation** (`capture_impl.py` -> `capture_impl.json`; Vivado 2025.1, `xczu48dr-ffvg1517-2-e`, out of
context at 4 ns, the device's sub-top: the capture kernel, its ring windows, header window, register bank
and adaptor):

| bank shape, R | WNS (ns) | LUT | FF | DSP | BRAM_18K (RAMB36 + RAMB18) | URAM (model) | worst path |
|---|---|---|---|---|---|---|---|
| 2 x 512, 2 | **+0.138** | 11,667 | 15,146 | 64 | 257 (128 + 1) | 0 (16) | the sample stage's energy sum (DSP out, 13 levels) |
| 2 x 512, 4 | **+0.024** | 11,450 | 15,638 | 64 | 485 (242 + 1) | 0 (32) | the energy sum (11 levels) |
| 2 x 512, 8 | **-0.024** | 14,358 | 17,253 | 64 | 941 (470 + 1) | 0 (64) | the energy sum: DSP out, 7 CARRY8, 12 levels, 3.975 ns (65 % route) |
| 2 x 512, 8, H1: post-route `phys_opt_design -directive AggressiveExplore` | **0.000** (TNS 0) | 14,358 | 17,253 | 64 | 941 | 0 | the energy sum |
| 2 x 512, 8, H2: `synth_design -max_bram_cascade_height 4` | **+0.003** | 14,520 | 17,462 | 64 | 941 (470 + 1) | 0 | the bus side's order FIFO pointer into a bank's port enable, 6 levels |
| 4 x 256, 2 | **+0.313** | 10,255 | 15,516 | 64 | 243 (119 + 5) | 0 (16) | the bus front's address register into a bank's address, 0 levels |
| 4 x 256, 4 | **+0.055** | 10,617 | 16,086 | 64 | 471 (235 + 1) | 0 (32) | a bank's block-RAM read into its window's output register |
| 4 x 256, 8 | **-0.154** | 12,438 | 17,860 | 64 | 927 (463 + 1) | 0 (64) | a bank's 8-deep RAMB36 cascade (7 hops, 2.5 ns) into the window's `dat_q`, 4.089 ns |
| 4 x 256, 8, H1: post-route `phys_opt_design` | -0.154 | 12,438 | 17,860 | 64 | 927 | 0 | the same cascade: not a placement problem |
| 4 x 256, 8, H2: `synth_design -max_bram_cascade_height 4` | **+0.117** | 13,461 | 17,907 | 64 | 927 (463 + 1) | 0 | the 4 x 256 body's half-select register (replicated) into a bank's data in, 1 level |

**Two words a cycle closes at 4 ns at R = 2 and 4 at both bank counts as built, and at R = 8 only with a
tool setting** (each a measurement setting, not a design change; neither is in Waveflow's system flow yet):
2 x 512 with either (0.000 ns after a post-route physical optimization, +0.003 ns with block-RAM cascades
capped at 4: two hypotheses, both closing, neither with margin), 4 x 256 only with the cascades capped at 4
(+0.117 ns, 1,023 LUT for the cascades' output muxes; the post-route optimization leaves it at -0.154).
The worst paths are not the two-words-a-cycle datapath's arithmetic growing but the ring's size: the same
energy sum that has +0.138 ns at R = 2 loses it as the ring's 470 RAMB36 spread the design over the die,
and at 4 x 256 the bank's own cascade.  Ports carry no I/O delay (as `export_design -flow impl`); the period
is the only constraint.  For the whole DUT (Part D and after) the R = 8 designs need the setting in their
implementation flow, or the design-side fixes proposed below (an exact-depth bank shortens the cascade).

**Non-power-of-two banks** (propose only): a bank's exact depth (`bank_words`, `R * 1,536`) would be
**safe for this ring**: every address it makes is below `bank_words` -- the capture's writes (the fast test asserts the largest
`chan_addr + chan_words` is `bank_words`), the search and check units' reads of a slot's channel block, and
the host's read-back -- and the window's bus range stays a power of two (`view_window`), so only a stray
access past the end would reach the missing words, a bug in whoever made it, which then needs a defined
answer (a dropped write, a zero read, an error recorded).  **What it saves** (a synthesis-only probe of one
bank, Vivado 2025.1, `xczu48dr`: `bram_t2p`'s two always blocks with the memory `DEPTH` words deep): 512 x
12,288 is 342 BRAM_18K against 456 at 16,384, 256 x 12,288 172 against 228, and 512 x 3,072 86 against 114
-- **a quarter of the ring's block RAM at every R** (each depth is three quarters of its power of two);
about 115 RAMB36 at R = 8.  Vivado also shortens the cascades at that depth ("Cascade chain of height 8
reduced to 4 because memory depth ... is not power of 2"), the path 4 x 256 misses on at R = 8.  In
UltraRAM (were the ring there) it saves only at R = 8: 48 against 64 (3,072 and 6,144 words still take one
and two URAM deep).

*The proposal* (not made): `bram_t2p` gets a `DEPTH` parameter, `1 << AW` by default so every existing
instance is unchanged (`reg mem [0:DEPTH-1]`; an access at or past `DEPTH` a dropped write and a zero read,
and a `$error` in simulation beside the collision check); `MemSlaveBramWindow` and `T2pBram` take any
`nelem` (the window still a power of two of bytes) and record an access past `nelem` in `errors`;
`RingLayout.mem_words` becomes `bank_words` and the design-space model counts the exact depth.  Tests: a
12,288-word window in pysim and through xsim (an access past the end recorded, not aliased), and this
implementation again at R = 8.

**The ring is block RAM, not UltraRAM.** `bram_t2p.v` is `(* ram_style = "block" *)` and read-first, so
every bank is RAMB36: 0 URAM at every point, against the design-space model's 16 / 32 / 64 URAM
(`dse/space.resources`) and the plan's 80-URAM budget.  At R = 8 the ring is 470 / 463 RAMB36, 43-44 % of
the part's 1,080, before any search unit (183 BRAM_18K each, `dse/space.SEARCH_UNIT`).  UltraRAM cannot be
had by attribute: the probe with `ram_style = "ultra"` was built as block RAM, Vivado's reason "ignored
because invalid write mode" (Synth 8-12186; UltraRAM writes no-change only).  *The proposal* (not made): a
no-change leaf for a bank whose two ports never read and write one address together (the ring's: port B
writes, port A reads), chosen per window (`BramWindow(..., ram="ultra")`), its read latency published as
`bram_t2p`'s is, and `dse/space.resources` counting what is built; or keep block RAM and correct the model.
The user's choice: it decides whether R = 8 leaves room for the search units.
