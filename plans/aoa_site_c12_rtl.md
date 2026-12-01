# Plan: the emitter detector at C = 12 at RTL -- the three-sector site's front end, controller and DUT

**Status: DONE, 2026-11-30** (Parts 0 to E on `lab/aoa-site-c12`; the *Record* below). Open for the user: the late-read model (Part D). Was: READY for the lab machine, 2026-11-29, after `lab/engine-scale`.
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
- The decide stage at `C = 12` **gates arrivals by sector** (the user's decision, 2026-11-30; pysim's
  `golden.sector_gate`, `CaptureKernel(n_sect=3, gate_shift=1)`, merged from `claude/tender-dijkstra-vg12rz`
  at `187009ce`): `sector_gate<C, NSECT, GSHIFT>` once a block with constant indices -- each frequency's
  largest of its three sectors, and a stream's `acc << 1 >= max` -- ANDed into the arrival bit the decide
  stage keeps for each slot, the bit catch-up reads.  The body is the C = 8 one: `aoa_capture_decide_body`
  (inlined) behind two task wrappers, `aoa_capture_decide_task` (no gate: the C = 8 tops' task, its 44 gates
  passing, exact cycles included) and `aoa_capture_decide_g_task<..., NSECT, GSHIFT>`; its message type
  from a traits `blk_msg<C>` (`BlockEnergy` / `BlockEnergy12`).  The C = 12 tops end `_g1`
  (`aoa_capture_c12_2b_cu_g1`, ...): at C = 12 the body is the site's, gated (`capture_build.gating`, from
  `dse.oracle.SITE_GATE`).

**A choice the plan did not make: the stages' link is 1,024 bits wide at C = 12** (`capture.blk_bits`; 512
at C = 8). With the 512-bit link the block message (`block_energy(12)`, 608 bits) is two words, and its
generated reader walks them with the energies at a variable index: csynth estimated the decide stage at
**4.130 ns** against the 4 ns target (Vitis HLS 2025.1; the C = 8 gate asks for under 4). At 1,024 bits the
message is one word and the reader one read: **2.873 ns**, and the top 6,851 LUT and 2,999 FF smaller
(hypothesis 1; no second needed).

**Gates** (`tests/examples/test_aoa_capture_c12.py`; the C = 8 gates' forms), on two workloads:

- `siteg`: 24 blocks (seed 5) of `dse.oracle`'s gated site -- the site as the merge left it (a burst and a
  pulsing episode on 2 of the 4 frequency channels) with the golden gated (`golden_kw("siteg")`): **11 jobs**
  (21 ungated on the same blocks), its thresholds, a controller answering at once as the golden decides;
  and `siteg_nocredit`, one credit never answered;
- `gate12` (crafted, `capture_system.GATE12_TONES`): the gated bit under catch-up.  Answers come 1.5 blocks
  late, one notification outstanding at a time; while pending, stream 3 crosses again alone (block 6) and
  stream 2 under stream 6 at 4x its energy, the same frequency (block 3): catch-up sends stream 3's block 6
  and not stream 2's block 3 (ungated it would send both); without catch-up, neither.  Late answers on
  `siteg` would not do: no stream there crosses while pending (catch-up on and off send the same 11).
  One outstanding at a time because csim answers every notification one firing late (`delay`) while the
  controller stand-in answers one at a time: two outstanding would land in different blocks in the two, and
  pysim's sink stamps a notification when the stand-in takes it, the RTL's when the device sends it.

| gate | 2 x 512 | 4 x 256 |
|---|---|---|
| fast (pysim vs the gated golden on `siteg`, catch-up on / off): energies bit for bit, notifications = the golden's 11 jobs, the ring's last `R` blocks and headers; one credit: 1 notified, 54 dropped; `gate12` on / off, and ungated for contrast | pass | pass |
| csim vs `CaptureBench(C=12, wpc=2, n_sect=3, gate_shift=1)`, every notification, counter and ring word (padded depth): `siteg` catch-up on / off and 4 credits, `siteg_nocredit`, `gate12` on / off | 6 / 6 | 6 / 6 |
| csynth (`xczu48dr`, 4 ns): the clock estimate, the sample loop's II | 2.873 ns, II = 1 (1,536 beats) | 2.873 ns, II = 1 (1,537 beats) |
| csynth resources of `aoa_capture_c12_<n>b_cu_g1` (R = 8; ungated, 1,563 LUT and 216 FF fewer) | 12,930 LUT, 10,363 FF, 64 DSP, 2 BRAM_18K | 15,127 LUT, 12,358 FF, 64 DSP, 2 BRAM_18K |
| XSI `siteg`: notifications word for word, counters, the ring read back over the crossbar (24,585 / 49,161 words), `compare` | pass (11 notifications), catch-up on and off | pass, on and off |
| XSI `siteg_nocredit` (paced, as the system runs it) | 1 notification, 71 drops, read back | the same |
| XSI `gate12`: the gated notifications, word for word | catch-up: (0,6), (2,2), (5,3), (6,3); without: the first three | the same |
| XSI: the sample path never stalls (a beat a cycle after block 0's one start-up stall; blocks 2,083 cycles apart) | pass (5 runs) | pass (5 runs) |
| XSI: each notification within a cycle of pysim's model; the last notification / read-back cycle | `siteg` (32859, 82892) cu, (32845, 82892); c1 (1621, 82892); `gate12` (16209, 59013) cu, (12030, 59013) | (32860, 112076), (32846, 112076); (1622, 112076); (16210, 88197), (12031, 88197) |

All Vitis HLS / xsim 2025.1: **60 toolchain gates** (`-m "vitis or xsi"`) in 5 minutes; the fast aoa set
**146 passed, 2 skipped** (the baseline's 129 and 2, 3 merged, 14 new).  The C = 8 capture's gates on the
branch (`test_aoa_capture_hls`, `test_aoa_capture_xsi`, `-m "vitis or xsi"`, their exact cycle counts
included), from fresh csynth of the restructured decide task: **44 passed**, the 44 of the baseline.

**The end of a block at C = 12** (xsim 2025.1): the C = 8 model (`END_CYCLES` 41, 38 without catch-up, +3 at four banks)
put pysim 13-27 cycles early.  Refitted (`capture.END_CYCLES_C12`, `end_cycles_of(..., C)`): **67 with
catch-up, 53 without, +1 at 4 x 256** (the sample loop's one extra beat; 4 x 128's was 3), **-1 at one
credit** (C = 8: -2); fitted ungated (every notification of the six runs within a cycle, 20 of each 21
exact).  **The sector gate adds no cycle**: the same constants put every notification of the ten gated runs
within a cycle (10 of 11 exact on `siteg`; the bits loop is still 12 cycles at II = 1 in csynth).

**The cost grows with C**, from the decide stage's loops (csynth, Vitis HLS 2025.1): without catch-up
53 against 38 -- the bits and scan loops a cycle a channel (+4 each) and the notify loop's pipeline 11 deep
against 3 (its send slots are taken modulo 12 instead of masked by 8: +8, every block); with catch-up 67
against 41 -- besides those, the window scan at II = 2 (26 cycles against 11): a carried dependence on its
`hit[j]` flags (HLS 200-880), II = 1 at C = 8.  Both are a few dozen cycles of a 2,083-cycle block (the
decide stage runs beside the next block's samples), so the body is left as the C = 8 one, as the plan asks;
a local flag in the scan would remove the II = 2 (about 13 cycles) if the latency ever matters.

**The decide stage was held** (2026-11-29) for the user's sector gating, **then built with it**
(2026-11-30, the supervising session): the above is the gated design; the first, ungated, build's numbers
are in `9f6bd6ba` / `608970fa`.

**Implementation** (`capture_impl.py` -> `capture_impl.json`; Vivado 2025.1, `xczu48dr-ffvg1517-2-e`, out of
context at 4 ns, the device's sub-top: the capture kernel with the sector-gated decide stage, its ring
windows, header window, register bank and adaptor):

| bank shape, R | WNS (ns) | LUT | FF | DSP | BRAM_18K (RAMB36 + RAMB18) | URAM (model) | worst path |
|---|---|---|---|---|---|---|---|
| 2 x 512, 2 | **+0.216** | 12,023 | 15,365 | 64 | 257 (128 + 1) | 0 (16) | the sample stage's energy sum (11 levels) |
| 2 x 512, 4 | **+0.091** | 12,595 | 15,943 | 64 | 485 (242 + 1) | 0 (32) | the energy sum (12 levels) |
| 2 x 512, 8 | **-0.100** | 15,388 | 17,631 | 64 | 941 (470 + 1) | 0 (64) | the energy sum (12 levels) |
| 2 x 512, 8, H1: post-route `phys_opt_design -directive AggressiveExplore` | -0.015 | 15,389 | 17,631 | 64 | 941 | 0 | the energy sum |
| 2 x 512, 8, H2: `synth_design -max_bram_cascade_height 4` | **+0.023** | 15,554 | 17,769 | 64 | 941 (470 + 1) | 0 | a bank's block-RAM read into its window's output register, 5 levels |
| 4 x 256, 2 | **+0.267** | 11,219 | 15,727 | 64 | 243 (119 + 5) | 0 (16) | a bank's block-RAM read into its window's output register, 4 levels |
| 4 x 256, 4 | **+0.107** | 11,493 | 16,395 | 64 | 471 (235 + 1) | 0 (32) | the same, 8 levels |
| 4 x 256, 8 | **-0.063** | 13,442 | 18,122 | 64 | 927 (463 + 1) | 0 (64) | a bank's 8-deep RAMB36 cascade into the window's `dat_q`, 8 levels |
| 4 x 256, 8, H1: post-route `phys_opt_design` | -0.063 | 13,442 | 18,122 | 64 | 927 | 0 | the same cascade: not a placement problem |
| 4 x 256, 8, H2: `synth_design -max_bram_cascade_height 4` | **+0.083** | 14,635 | 18,287 | 64 | 927 (463 + 1) | 0 | the decide stage's notify loop (its channel register), 7 levels |

**Two words a cycle closes at 4 ns at R = 2 and 4 at both bank counts as built, and at R = 8 only with
block-RAM cascades capped at 4** (`synth_design -max_bram_cascade_height 4`: a synthesis setting, not a
design change, and not in Waveflow's system flow yet): +0.023 ns at 2 x 512 (166 LUT), +0.083 ns at 4 x 256
(1,193 LUT for the cascades' output muxes).  The post-route optimization, which closed the ungated 2 x 512
at exactly 0.000 ns, leaves the gated one at -0.015 and does not move 4 x 256: of the two hypotheses only the
cascade cap closes both, with little margin at 2 x 512.  The sector gate costs 356 (2 x 512) to 964 (4 x 256) LUT at R = 2 and
1,000 at R = 8 against the ungated build (`608970fa`'s table) and moves the slack by a placement's noise
(+0.216 against +0.138 at 2 x 512, R = 2; -0.100 against -0.024 at R = 8); none of the worst paths is in it.
The worst paths are not the two-words-a-cycle datapath's arithmetic growing but the ring's size: the
energy sum that has +0.216 ns at R = 2 loses it as the ring's 470 RAMB36 spread the design over the die,
and at 4 x 256 the bank's own cascade.  Ports carry no I/O delay (as `export_design -flow impl`); the period
is the only constraint.  For the whole DUT (Part D and after) the R = 8 designs need the cascade cap in their
implementation flow, or the design-side fix proposed below (an exact-depth bank shortens the cascade).

**A caution for anyone changing a C = 12 scenario**: the system build DAG does not see a change to a
scenario's Python.  Redesigning `gate12` re-ran pysim for one run and reused the earlier RTL recordings in
the others, three of which then compared stale results and passed; deleting the runs' `xsi_work` directories
and running again gave the numbers above.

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

**The user's decisions on Part A** (relayed by the supervising session, 2026-11-30): the ring stays in
block RAM (no UltraRAM leaf); the exact-depth `bram_t2p` is a separate Waveflow task, not built here; the
cascade cap of 4 is acceptable for the study's later builds at R = 8.

### Part B: the controller at C = 12 (2026-11-30)

**The body at C = 12, and a better form than the plan's "the same body".** `src/aoa_controller_task.h`
was already templated on `C`; at 12 its two channel indexes (`(int)j % C`, `track[(int)m.channel % C]`)
became a 12-cycle sequential remainder (`urem_8ns_5ns_4_12_seq_1`), the firing 2-17 cycles against 2-4 at
C = 8, and at RTL a result took 23-26 cycles to its state message against pysim's 11-12 (Vitis HLS / xsim
2025.1).  Hypothesis 1, confirmed: the index is `chan_idx<C>` -- the wrap `% C` at a power of two (C = 8's
body unchanged: its 9 gates pass, exact cycles included, from fresh csynth), a clamp otherwise (every
channel the capture sends is below C; pysim indexes with it as is).  Firing 2-5 cycles; csynth of
`aoa_ctl_c12_2s2c` (the controller, two dispatchers, two arbiters, six 64-deep links; `xczu48dr`, 4 ns):
**2.699 ns**, 3,151 LUT, 3,376 FF, 50 BRAM_18K, 0 DSP (C = 8: 2.699 ns, 2,872 LUT, 2,888 FF).

**The device and its harness at C = 12**: `controller_device(n_search, n_check, C)` (top
`aoa_ctl_c12_<s>s<c>c`, root `rtl512_c12/`), `ctl_csim` / `ctl_system` / `ctl_system_build` at `C`; the
script 6 rounds of 12 channels (72 notifications, 40 decisions); the threshold tables are C = 8's (the
golden's at C = 12, gated or not, are the same: 347 and 388).

**Refitted** (`controller.MSG_CYCLES_C12` = 3, `RESULT_EXTRA_CYCLES_C12` = 4; C = 8's 4 and 2 stand): on
the script at 12 channels a notification reached its job at a free unit 1.0 cycle quicker than on
`MSG_CYCLES` (22 jobs, -3 to +1) and a result its state message 0.9 slower (70 results, -2 to +3).  After
the refit: notifications -2 to +2 (mean 0.00), results -2 to +2 (mean 0.03).

**Gates** (`tests/examples/test_aoa_controller_c12.py`; xsim 2025.1):

| gate | result |
|---|---|
| csim vs pysim's `Controller`: the 144 messages it handled, a firing each | every state message (72), job (37 + 35) and result message (40), word for word |
| csynth | 2.699 ns (above) |
| every message as the reference says (counts, then every field) | pass |
| every job to the unit pysim sent it to | pass |
| the controller's own cycles: each message that waits for nothing (in pysim, and at RTL within 3 more) within 3 cycles of pysim, the mean within half a cycle; the last state / result message at 32,238 / 31,815 | pass: 22 notifications, 68 results |
| `compare` (every stream word for word **in order**) | **xfail** (strict) |
| every one of the 72 + 72 messages within 3 cycles, the mean within half a cycle (C = 8's gate as it stands) | **xfail** (strict) |

**What fails, after two hypotheses** (hypothesis 1 above; hypothesis 2 confirmed by measurement and not
fixed here): at 12 channels a round, 50 of the 72 jobs queue for a unit (26 of 48 at C = 8, shorter
queues).  A job that waits reaches its unit later at RTL than in pysim -- +3.05 cycles on average one deep
(37 jobs), +5.2 three deep (6), against 0.00 for the 22 that wait for nothing: pysim's `StreamDispatch` /
`StreamArbiter` hand a freed unit its next job about 3 cycles fast under backlog.  So the departure result
of tx 35 (its job had queued) reaches the controller 5 cycles after tx 33's arrival result in pysim and 1
cycle before it at RTL; the controller takes an arrival result first, and the two cross: 2 of 72 state
messages and 2 of 40 result messages in another order (every message right; `check` passes).  And a
message that waits behind another waits a few cycles more or less (4 results beyond 3 cycles).  The pool
blocks' hand-off is the framework's (`waveflow/streams`); calibrating it under backlog is a proposal for
there, not done here.  In the whole DUT (Part D) the same pools hold the units' jobs: its p99 is measured
against it directly.

### Part C: the readers at C = 12, and the 256-bit window (2026-11-30)

**The readers read a channel's block by `RingLayout` at C = 12** (2 x 512 and 4 x 256; channel `j` in bank
`j % n_banks`, the banks at the capture device's view bases -- the same `bus_map()`).

- **The check unit**: its body (`src/aoa_check_unit_task.h`) was already banked
  (`BASE + (ch % NB) * STRIDE + slot * SLOT_W + (ch / NB) * NW`); `units.check_device(n_banks, R, C)` (top
  `aoa_check_c12_<n>b`, roots `rtl512_c12/` and `rtl256_c12/`, the capture's), its guard opened to two words
  a cycle at 2 or 4 banks and to the gated golden (the steering table does not depend on `C` or the gate).
- **The search sequencer** (`src/aoa_search_seq_task.h`): its firing an inlined `aoa_search_seq_body` on the
  ring in `NBK` banks of `RBW` bits, the C = 8 `aoa_search_seq_task` a wrapper of it at one bank
  (C = 8's tops unchanged), `aoa_search_seq_nb_task` at C = 12; the block re-worded to the engine's word
  either way -- forwarded (16 x 16 on 512, 8 x 8 on 256), split (8 x 8 on 512, as C = 8's), or **joined**
  (16 x 16 on 256: two ring words, a word a cycle in, into an engine word, the generated lane routines);
  pysim's sequencer already read by `RingLayout` (its one-bank guard opened, the join's engine words
  anchored to the last ring word).  `search_device(R, A, opts, n_banks, C)`: top `aoa_srch_c12_<n>b[_a8]_o1`
  (v4's `fed:no_store`), roots `rtl_srch_c12_<n>b[_a8]/`.
- **Scenarios** (both units, on two blocks of `dse.oracle`'s gated site, seed 11): `late12` (C = 8's `late`
  on channels 11, 5, 4, 6: every bank of 2 and of 4 and an offset within a bank other than 0) and
  `values12` (a job on each of the 12 channels of both slots).

**The check unit at RTL** (xsim 2025.1, Vitis HLS 2025.1, `xczu48dr` at 4 ns): every result the golden's
and `LATE` where the slot was overwritten, `compare` clean, at both bank counts.  A job alone took one cycle
more than C = 8's 39-cycle tail gives (357 cycles at 2 x 512, 661 at 4 x 256; pysim 356 and 660), every
result of 24 back to back a cycle later a job: **refitted** `units.CHECK_TAIL_CYCLES_C12` = 40 (C = 8's 39
stands), after which the job alone is exact and every result within a cycle of pysim.

**The search unit at RTL** (v4's `fed:no_store`, both scenarios at each bank count and side; xsim 2025.1,
Vitis HLS 2025.1, `xczu48dr` at 4 ns): every result the golden's and `LATE` where the slot was overwritten,
`compare` clean, at all four -- the join (16 x 16 on 4 x 256) included.  A search alone, from its job's
acceptance to its result, against the device's own pysim and against the study's model (`units.SearchUnit`
on a `UnitBench`, what `AoaSystem` runs):

| `(n_banks, A)`, the block's path | RTL | device pysim (C = 8's constants) | the study's model |
|---|---|---|---|
| 2 x 512, 16 x 16, forwarded | 2,036 | 2,027 | 2,035 |
| 2 x 512, 8 x 8, split (as C = 8's) | 4,557 | 4,554 | 4,556 |
| 4 x 256, 16 x 16, **joined** | 2,340 | 2,331 | 2,339 |
| 4 x 256, 8 x 8, forwarded | 4,646 | 4,602 | 4,604 |

**Refitted, measured**: the study's model a cycle a job at three of the four (the banked address, as the
check unit's) and 42 at 4 x 256 on 8 x 8 (not traced) -- `units.FED_C12_EXTRA_CYCLES`; the device's pysim,
the body's fixed cycles and the scan's tail by `(n_banks, A)` from `late12`'s `OK` and `LATE` jobs --
`search_unit.SEQ_C12_EXTRA_CYCLES` (16 x 16: 3 and 6, the engine's `no_store` stage among them; 8 x 8 split:
0 and 3; 8 x 8 forwarded: 24 and 20).  After them: every job alone exact in both models, `values12` back to
back exactly pysim's, `late12` within 2 cycles (8 x 8 on 2 x 512: its `LATE` jobs still 16 and 17 long in
pysim, C = 8's over-count of 18 and 19, inside C = 8's bound of 37).  C = 8's constants and gates stand.

**Gates** (`tests/examples/test_aoa_readers_c12.py`): fast -- the devices' tops and tasks, the 256-bit record,
the study's model alone on a `UnitBench` at both bank counts (within a cycle of the RTL); `-m xsi` -- the check
unit's four runs and the search unit's eight (every result, `compare`, the job alone exact, every result's
cycle), and two readers on a 256-bit window over the crossbar (RTL 2,430 / 2,449, pysim within 2 %).
All Vitis HLS / xsim 2025.1: the file's **13 toolchain gates pass** (`-m "vitis or xsi"`); the C = 8 readers'
gates (`test_aoa_check_hls`, `test_aoa_check_xsi`, `test_aoa_search_unit`, `-m "vitis or xsi"`) pass from fresh
builds of the restructured sequencer, **26**, the baseline's 26; the fast aoa set 158 passed, 2 skipped.

**The 256-bit window** (`plans/aoa_wide_ring_calib.md`'s method, the full-rate leaf `mm_bram_port_pipe`;
records in the platform, `modules/full_rate_memory_mod-c957022b/`):

| what | 256 bits | (512 bits, the record beside it) |
|---|---|---|
| timing fit (`bram_window`, xsim 2025.1): a read beyond the bus's cycle a word / a write | 2 + 0 n / 1 + 0 n, serialized, exact | the same |
| turnaround (one reader, 63 back-to-back bursts) | 1.0 cycle | 1.0 |
| crossbar (one reader's trace): a request / a read beat | 2 / 1 cycles | 2 / 1 |
| two readers on one window over the crossbar, each block's read: RTL / pysim (memory and window) | 2,430, 2,449 / 2,425, 2,445 (-0.21 %) | the 128-bit cycles |
| one reader, pysim | 1,228 | 1,228 (RTL 1,233) |
| routed resources, the memory's slot (Vivado 2025.1, 4 ns, in a ring of registers) | WNS +1.378 ns, 470 LUT, 802 FF, 15 BRAM_18K | +1.106, 1,381, 1,598, 29 |
| closure alone / behind a 4-master crossbar (the timing gate's runs) | +1.739 / **+0.447 ns** (2,224 LUT, 1,578 FF; worst path in the crossbar, AR state to RDATA); no path from the memory to the read data | +1.052 / +0.520 |

So the proxy's extrapolation was right: `ring.RECORDED_BITS` is now `(128, 256, 512)` and pysim's 4 x 256
ring loads the 256-bit record (the same numbers).  `bram_window_contention` gained `--widths` / `--counts`
(the defaults the recorded runs).


### Part D: the whole DUT at C = 12, five designs, RTL against pysim (2026-11-30)

**Built and run** (`examples/aoa_detect/dut_v4.py`): the five designs of the table above, each its whole DUT --
the gated capture's front (its ring windows, header window and register bank behind one adaptor), the
controller's device, the search units (`search_device(R, A, ("no_store",), n_banks, 12)`, v4's
`fed:no_store`) and the check units on one crossbar, a writer for the thresholds and a reader for the
counters -- csynth'd by Vitis HLS 2025.1 (`xczu48dr` at 4 ns), elaborated and run by xsim 2025.1, a build
root a design (`rtl_v4_d<k>/`) so the five ran side by side.  The workload `dse.oracle`'s `siteg`, seed 1,
500 blocks at 2,083 cycles and 20 of tail (1,083,560 cycles).  The pysim held to is the study's
(`AoaSystem`, `oracle.system_kw(d, "pysim")`); beside it the device-level pysim (`dut_system` in pysim, what
`compare` holds the RTL to).  A late read leaves no message, so the RTL's late reads are the device pysim's
where its results and counters are the RTL's (1, 2, 3, 5).  `python -m examples.aoa_detect.dut_v4 run` /
`report` (`dut_v4.json`).  The first runs hit the system flow's default hour on the xsim run (each takes 70
to 99 minutes): `dut_v4.XSIM_TIMEOUT` is 8 hours, the builds reused.

| # | p99 of a search's decision, RTL / study | loss, RTL / study (missed of 222) | stream loss, RTL / study | late reads, RTL / study | drops, RTL / study | notified, RTL / study | results: the same set? (RTL - study per result: median, max) | xsim (s; cycles a second) |
|---|---|---|---|---|---|---|---|---|
| 1 | 13,126 / 13,125 | 1.80 % (4) / 1.80 % (4) | 1.59 % / 1.59 % | 0 / 0 | 0 / 0 | 498 / 498 | yes (3, 49) | 5,921; 183 |
| 2 | 6,838 / 6,848 | 3.60 % (8) / 3.60 % (8) | 3.19 % / 3.19 % | 0 / 0 | 3 / 3 | 490 / 490 | yes (9, 60) | 5,918; 183 |
| 3 | 9,508 / 9,521 | 8.56 % (19) / 8.56 % (19) | 7.97 % / 7.97 % | 1 / 1 | 0 / 0 | 468 / 468 | yes (11, 82) | 5,544; 195 |
| 4 | 9,710 / 10,058 | 13.06 % (29) / 13.96 % (31) | 11.95 % / 12.75 % | - / 0 | 0 / 0 | 444 / 440 | no: 439 / 435 (6, 4,357) | 4,211; 257 |
| 5 | 4,254 / 4,237 | 21.17 % (47) / 38.74 % (86) | 23.11 % / 41.04 % | 87 / 139 | 3 / 16 | 474 / 433 | no: 383 / 293 (3, 1,848) | 4,636; 234 |

**The ranking holds**: by p99 5, 2, 3, 4, 1 and by loss and by stream loss 1, 2, 3, 4, 5, in both backends
(Spearman 1.0 on each).  **Designs 1 to 3 are exact in their outcome**: the RTL's result messages, losses,
late reads, drops and counters, and each decision within 82 cycles (the median 3 to 11); p99 within
13 cycles.  Two departures, each one hypothesis:

- **Design 5: the study charges a `LATE` search the whole search (confirmed).** `units._Unit.run_iter` waits
  out the computation whatever the header says; the unit skips the scan on a `LATE` header (RTL, and
  `search_unit`'s pysim, which `late12` held within 2 cycles of it in Part C): a `LATE` job takes 670 cycles
  (2 x 512, 16 x 16), 1,686 (2 x 512, 8 x 8; RTL about 1,669), 974 (4 x 256, 16 x 16) and 1,758
  (4 x 256, 8 x 8) from its acceptance to its result, against 2,036, 4,557, 2,340 and 4,646 for a search.
  At `R = 2` with one search unit the late reads feed each other: each costs a whole search, the queue
  grows, more reads go late (139 against 87; 16 drops against 3; the loss 38.7 % against 21.2 %).  The models
  part at the first late read (block 14).  **Tested outside the repository**: with a `LATE` search's result
  sent that many cycles after its acceptance, the study's model of design 5 gives the RTL's result messages
  exactly (383; notified 474, dropped 3, late 87), its loss and stream loss exactly, p99 4,253.56 against
  the RTL's 4,253.56, each decision within 206 cycles (median 2); designs 1 to 4 unchanged; Spearman still 1.
  **Not applied: for the user.**  The same holds at C = 8 (its `LATE` jobs skip the scan too: 670 and about
  1,668 cycles at RTL, `search_unit.SEQ_FIXED_CYCLES`' notes), so the study's results move wherever late
  reads are common -- the small `R` and the few search units, which the model as it stands overcharges.
  The change: `SearchUnit` given the measured `LATE` cost (by `A` at C = 8, by `(n_banks, A)` at C = 12) and
  `run_iter` sending a `LATE` search's result at it.  Pinned by a strict xfail
  (`test_a_late_search_costs_the_units_time`).
- **Design 4: RTL and the device's pysim part under three concurrent readers (supported, not fixed).**
  Every result within 6 cycles until 60,329, where two check units (bank 1) and a search unit (bank 0) take
  jobs within 8 cycles: pysim's reads take 886, 902 and 1,176 cycles (316, 316 and 574 alone) and the RTL
  finishes the search 194 sooner.  After that, 292 of 428 results within 10 cycles and the rest up to
  -691 / +307; the result sets hold until block 477, where the RTL declares a departure two blocks earlier
  (its channel's search answered 563 cycles sooner), and the counters part: 444 notifications at RTL, 440
  in pysim, so `compare` fails on the counters (`out`).  The study's model gives the device pysim's counts
  (440 notified, 435 results).  The cause is the framework's pysim front and crossbar with three or more
  readers at once (Part C's gate measured two on one window) -- framework code and a separate task, as Part
  B's pool hand-off.  The loss 31 missed against 29, p99 +3.6 %; the ranking unchanged.

**xsim** (2025.1, the whole DUT at C = 12, five runs side by side on the 8-core machine): 183 to 257 cycles a
second, 4,211 to 5,921 s for the 1,083,560 cycles.

**Gates** (`tests/examples/test_aoa_dut_v4.py`, no toolchain): the designs are the table's, each system
assembles, the study's model gives the recorded counts per design; one strict xfail (design 5's late
reads, above).  The RTL runs (about an hour and a half of xsim a design) stay by hand, not an XSI gate; their
record is `dut_v4.json`.


### Part E: records and docs (2026-11-30)

**The platform records** (the plan's two):

- **The capture's end of the block at C = 12: a constant with its source**, not a module record, for C = 8's
  reasons (`plans/aoa_capture_rtl.md`, Stages 4 and 5: the decide stage's model is a structure -- a base by
  variant, a cycle an answer drained, a cycle a send slot -- not a table a fixture fills, and the XSI gates
  pin each run's cycles, `test_aoa_capture_c12.py`'s last-notification cycles, so a body that moves them fails
  there and is re-measured).  `capture.END_CYCLES_C12` (67 / 53), `FOUR_BANK_C12_CYCLES` (1),
  `CREDIT_C12_CYCLES` (-1 at one credit), read by `end_cycles_of(..., C)`; their note now says the gated
  decide stage keeps them.  **It replaces** C = 8's `END_CYCLES` (41 / 38, +3 at four banks), which pysim
  applied at C = 12 before Part A and which put it 13 to 27 cycles early.
- **The 256-bit window: a module record**, filed in Part C (`modules/full_rate_memory_mod-c957022b/`: the
  timing fit and turnaround, the routed resources).  **It replaces** the proxy: pysim timed a 256-bit bank
  from the 512-bit record (`ring.ProxyTimedWindow`); `ring.RECORDED_BITS` is `(128, 256, 512)` and only
  1,024 is proxied.  The crossbar's settings at 256 bits equal 128's and 512's: `XBAR_SETTINGS`' note says
  so (no record type holds them).
- **The other C = 12 constants**, each with its source in its module (Parts B and C):
  `controller.MSG_CYCLES_C12` / `RESULT_EXTRA_CYCLES_C12` (replacing C = 8's 4 / 2 at C = 12),
  `units.CHECK_TAIL_CYCLES_C12` (39), `units.FED_C12_EXTRA_CYCLES` (none) and the device's
  `search_unit.SEQ_C12_EXTRA_CYCLES` (none).  The late-read cost (`SearchUnit.LATE_CYCLES`) is **not**
  applied: the user's decision is open.

**Docs**: `docs/examples/aoa_detect/timing.md` -- *The three-sector site: C = 12, two words a cycle* (every
block's model at C = 12 beside C = 8's with its constant, why the end of the block grows with C, the
front end's implementation, the 256-bit window, the whole DUT's five designs and its two departures, the late
read marked open), the crossbar at 256 bits, the summary; `arch.md` -- the C = 12 devices in *The DUT and its
devices* (tops, est. clock and DSP from their csynth reports, Vitis HLS 2025.1), *At C = 12: two words a
cycle, gated by sector* under the capture (the two bank shapes' write patterns, the 1,024-bit link, the
sector gate), and the ring at C = 12 (the shapes, the padding, block RAM not UltraRAM, the cascade cap at
R = 8).  `pytest tests/docs`: 103 passed, 2 skipped (and the one quarantined test the repo already has).
