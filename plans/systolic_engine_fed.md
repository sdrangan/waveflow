# Plan: `SystolicEngine` fed at its compute rate -- wide input words, a Gram matrix read once, long panels

**Status: READY for the lab machine, 2026-11-29**, after `plans/aoa_devices_rtl.md` (its Part F), before
`plans/aoa_wide_ring_calib.md`. Written in the cloud planning session from Part D's Record.

**For the agent picking this up:** the same rules as `plans/bram_window_port_b.md`: a new branch from
`origin/main` (`lab/engine-fed`), commit and push after each stage, no merge or PR unless asked, the venv,
the tool version (2025.1) next to every number, at most two hypotheses before stopping, never loosen a
tolerance. This extends a framework block: follow `AGENTS.md` (a bit-exact model, the pysim module, the HLS
bodies, tests, the guide page) and the engine's own plan, `plans/systolic_characterization.md`.

## Why

Part D measured the engine on the emitter's search -- the Gram matrix (`MUL_AH`, 16 x 16 from 256 samples)
and the scan (`MUL`, 16 x 256) -- at **5,160 cycles a search** back to back at 16 x 16, against the 598 its
array's tiles need. The engine is **bound by its input**:

1. **words of at most 128 bits**: the Gram matrix's two 256 x 16 operands are 2,048 words before its last
   panel can finish;
2. **both operands of the Gram matrix streamed**, though they are the same block (`Aᴴ A`);
3. **16-row panels** (`Kmax = 16`), each with its fixed handoffs: 16 panels for the Gram matrix, about 265
   cycles each.

What it costs the design (`docs/examples/aoa_detect/results.md`, pysim, the timing workload, one 512-bit
bank, catch-up):

- at half the part, two 16 x 16 units lose **0%** of the emitters with the engine fed at its compute rate;
  with the engine as built they lose **68%**;
- even four 16 x 16 units, the whole part, lose 2.5 to 3.5%, with a p99 of 9 to 17 blocks.

## What to build

Three extensions, each optional (a parameter), each keeping today's engine unchanged by default:

1. **Wide input words**: `word_bits` 256 and 512, the loaders taking `word_bits / lane_bits` elements a
   word into their banks. The ring delivers a block at 512 bits (256 words for 16 antennas).
2. **The Gram matrix read once**: `MUL_AH` with `B = A` (a flag on the command, or an op `GRAM`; say
   which), one operand burst on `s_in` feeding both loaders. The bit-exact model is `matmul(A, A,
   adjoint=True)`.
3. **Long panels**: `Kmax` up to 256, so the Gram matrix is one panel, and its buffers sized for it.
   State the buffers' BRAM.

Each with: the bit-exact model (`waveflow/linalg/matmul.py`, unchanged in substance), the pysim module
(`systolic_engine.py`'s loaders and core), the HLS bodies (`waveflow/build/systolic_engine_*_task.h`), the
tests (`tests/linalg/`), the guide page (`docs/guide/dsp/systolic/systolic_engine.md`), and the cost
model's points.

## Gates

| Gate | What | Marker |
|---|---|---|
| Unchanged by default | every existing engine test, csim and XSI gate; every generated top byte-identical | fast, `-m vitis`, `-m xsi` |
| Each extension bit-exact | csim and RTL against `matmul`, at 8 x 8 and 16 x 16 | `-m vitis`, `-m xsi` |
| The search, fed | Part D's `aoa_pair` (Gram, scan, twice) at 16 x 16 with all three: each command's end at RTL; **target a search in about 600 to 1,200 cycles** (the tiles' 598, the fill, the input at 512 bits); pysim within a few percent | `-m xsi` |
| Timing closure | csynth at 4 ns with each extension, 16 x 16; DSP, LUT, FF, BRAM | `-m vitis` |
| Calibrated | the engine's cost model and timing records at the new points, filed | `-m vitis` |

If the target is missed, record where the cycles go (the input, the panel handoffs, the drain) and stop
there with the measurement: that is what the design needs to know.

## Then

Part D's unit (`plans/aoa_devices_rtl.md`, *Then the unit itself*) on the fed engine, and Part E's
stand-in replaced by it; `units.ENGINE_AS_BUILT_CYCLES` gains the fed engine's measured search.

## Read first

- `plans/aoa_devices_rtl.md`, Part D's Record; `examples/systolic/aoa_points.py` and `.json`
- `waveflow/linalg/systolic_engine.py`, `waveflow/linalg/matmul.py`, `waveflow/build/systolic_engine_*_task.h`
- `plans/systolic_characterization.md`, `docs/guide/dsp/systolic/systolic_engine.md`
- `tests/examples/test_aoa_engine_map.py` (the search's mapping onto the engine)

## Record

### 2026-11-28: the three options, bit-exact; the search fed in 612 cycles -- branch `lab/engine-fed`, from `origin/main` `6253eddf`

All numbers: Vitis HLS / Vivado xsim **2025.1**, `xczu48dr-ffvg1517-2-e` at 4 ns, this machine (8 cores).

**The forms.**

- **The Gram matrix: an op, `MatmulOp.GRAM` (3)**, not a flag on the command: a command that does not
  name it is unchanged, and `op` is already where the receiver decides what a burst is. `GRAM` is
  `MUL_AH` with `B = A`: per output and panel one burst, the stored `A` (`kp x m`), forwarded by the
  receiver to both loaders in the same cycle. It needs `n = m`, no `keep_a`, and **`a == b`**: the one
  burst is read as both operands, so they must be one format. An engine whose formats differ refuses it
  (`BAD_OP`) and compiles today's receiver, loader and core unchanged (`SAME_AB`, a compile-time constant
  from the traits, is false). No new field: a field moves every module identity, and with it every
  calibration record's key.
- **Wide words: `word_bits` 256 and 512** (`lanes.WORD_BITS_WIDE`; the array utilities for them are
  generated only where a build asks, so the default headers are unchanged). The `B` loader takes a word a
  cycle at every width already. At 256 bits and more the `A` loader lands a **transposed** block
  (`MUL_AH`, `GRAM`) whose rows fill whole words a **word** a cycle: a stored row's `LW` values go to `LW`
  distinct rows of `X`, each bank written by a constant index. `MUL`'s `A` stays a value a cycle -- a
  word's values share a row's bank -- and that is enough: the scan's `A` is 16 words against its `B`'s
  256. At 512 bits a word is 16 values, so `C >= 16`.
- **Long panels: `Kmax` up to 256.** Nothing in the bodies was sized below it. With `Pmax` 1 the
  accumulator stays at `Kmax · Pmax` = 256 products, the width of the search's as-built point.

**Unchanged by default.** The 15 generated engine tops (the centre at 32, 64 and 128 bits, the 8 LTBF
points, the two aoa points as built, the memory wrapper at 64 and 128) hash identically before and after,
and `tests/build/test_system_top_unchanged.py` passes. The engine's tests before any change: fast 272
passed / 44 skipped, `-m vitis` 12 passed, `-m xsi` 4 passed; after: fast 286 passed / 44 skipped (the 14 new among them), `-m vitis` 15 passed (the three csim
gates new), `-m xsi` 7 passed (three new; 28 minutes, two 16 x 16 csynths). The whole fast suite: 6,323
passed, 140 skipped, 8 xfailed, 1 xpassed, and the 8 environmental failures of this machine
(`test_xsi_workspace_copies`, the two `test_markov_figures`, four `test_init_project`,
`test_generated_code_is_excluded_by_default`).

**C simulation, a gate the engine did not have** (`examples/systolic/engine_csim.py`). Vitis 2025.1's C
model of `hls::stream_of_blocks` hands a block to its reader at the writer's `write_acquire`, before it is
filled, so the free-running top under csim returned every C word zero: the store read the collector's
block while it was empty (found by firing the six bodies in turn, which gives the right words). The gate
fires the bodies itself, one firing at a time in the top's task order, each when its command is in: a
dataflow schedule, deterministic, generated from the same `TopSpec` as the top. Today's engine on `test`:
272 words and 6 statuses, every one the model's. The fed engine on `fed` (`Aᴴ` at full `Kmax`, with
`keep_a`, three `GRAM` commands): at the centre with `a == b`, at 8 x 8 / 256 bits and at 16 x 16 / 512
bits (1,130 words), every word the model's.

**RTL**: the harness through `compare` on `fed`, RTL against pysim word for word: 8 x 8 / 256 bits
(`Mmax` 16, `Kmax` 256, `Nmax` 64; csynth 69 s, xsim 47 s) and 16 x 16 / 512 bits (`Kmax` 256, `Nmax`
256; csynth 613 s, xsim 144 s): exact. One framework fix on the way: the trace manifest named a banked
block's lock nets with an index per partitioned dimension, but Vitis gives a dimension of one element no
index (`C = LW` at both points: `b_blk_0_read`, not `b_blk_0_0_read`); `composite_gen` now skips it (no
existing engine has such a dimension; the unchanged-tops golden passes).

**Timing closure**, csynth at 4 ns, 16 x 16 at 16 lanes, `Mmax` 16, `Nmax` 256 (`examples/systolic/fed_points.json`):

| Point | est. clock | DSP | LUT | FF | BRAM_18K | csynth |
|---|---|---|---|---|---|---|
| as built (128 bits, `Kmax` 16, `Pmax` 16; Part D) | 2.92 ns | 1,049 | 170,137 | 219,137 | 84 | 564 s |
| wide words alone (512 bits) | 2.92 ns | 1,044 | 175,609 | 220,293 | 105 | 609 s |
| `GRAM` alone (`a = b`, 128 bits) | 2.92 ns | 1,049 | 170,527 | 219,181 | 84 | 952 s * |
| long panels alone (`Kmax` 256, `Pmax` 1, 128 bits) | 2.92 ns | 1,049 | 168,671 | 217,613 | 292 | 950 s * |
| **all three** | **2.92 ns** | **1,044** | **174,264** | **218,410** | **329** | 613 s |
| all three at 8 x 8 (256 bits, `Nmax` 64) | 2.92 ns | 276 | 60,129 | 68,152 | 149 | 69 s |

(* beside two xsim runs; peak memory 2.0 to 2.1 GB at 16 x 16.) `GRAM` is free (the receiver's second
write). The wide words cost the `A` loader's word path (6.4 k LUT against 1.9 k) and a 513-bit `A` FIFO
(29 blocks against 8). The long panels' blocks are the BRAM: at all three, 329 = the `B` blocks 192 (16
banks of 2 x 4,096 x 24, in 2K x 9 columns), the `X` blocks 32, the `A` loader's `keep_a` copy 32, `C`
22, and the `A` and drain FIFOs 51 -- 15 % of the part's 2,160.

**The search, fed** (`examples/systolic/aoa_points.py`, `r16c16l16_fed`: all three options, `a = b`; the
search's two commands are `GRAM m = n = 16, kp = 256` in one panel and `MUL m = 16, kp = 16, n = 256`):

| | Gram alone | scan alone | `aoa_pair` ends | a search back to back |
|---|---|---|---|---|
| as built (Part D) | 4,246 | 2,436 | 4,246 / 6,468 / 9,406 / 11,628 | 5,160 |
| **fed, RTL** | **590** | **842** | **590 / 1,136 / 1,202 / 1,748** | **612** |
| fed, pysim | 571 | 826 | 1,696 (the last) | |

**612 cycles a search, inside the 600 to 1,200 target** (8.4 times as built). Where the cycles go: the
Gram matrix alone is 258 words in (the command and the block, a word a cycle), the array's 256 tile steps
and its 32-step run-out, 17 words out and 27 of pipeline; the scan alone is 274 words in, while the
`A` loader lands its 256 values, 16 tiles of 16 steps and the run-out, then `C`'s 256 words once its
block is full. Back to back each command's input overlaps the array's work on the one before, so the
pace is the array's own -- 576 steps a search -- plus 36: compute-bound, where as built it was the input.
pysim, with the core's phase calibrated at this point, is 3.0 % fast on the pair (1.9 to 3.2 % on each
command): the receiver's command handling and the core's restart are not phases (the engine's documented
limit, 5 to 12 % at the centre).

**Calibrated.**

- **Timing records** (the core's `panel` phase, fitted at RTL on `workload("calib")` and filed by identity
  in `waveflow/linalg/calib/modules/`): 8 x 8 / 256 bits `engine_core-eb8584fc`, **6 + 1.00 · steps**;
  16 x 16 / 512 bits `engine_core-f2ad9941`, **5 + 1.00 · steps**; residuals 0 (`examples/systolic/fed_measure.py
  calibrate`, 80 s and 424 s of traced xsim).
- **The cost model at the new points** (`waveflow/linalg/cost.py`, `fed_points.json`). Its counted parts
  are corrected from these reports, each change leaving the 23 calibration points as they were (the
  resource tests pass unchanged): the binding takes **the cheapest 18K shape** (a 4,096-deep bank in 2K x 9
  columns, not 1K x 18; at a depth of 1,024 or less 1K x 18 is always the cheapest); a **two-deep FIFO is
  registers** whatever its width (`payb` at 513 bits); the **`A` loader's `keep_a` copy** is counted (block
  RAM from `Kmax` 256: one 512 x 36 a bank where only the value loop uses it, two 1K x 18 where the word
  loop shares it); and the `A` loader has **two index DSPs at 256 and 512 bits**, not seven. DSP and BRAM
  are then exact at all five points. The fitted LUT and FF terms are **scored once** at the five and not
  refitted (`plans/calib_2025_1.md`, rule 2): LUT 9.2 % mean (worst 10.6 %), FF 9.2 % mean (worst 14.9 %,
  the 8 x 8 point) -- within the 10 % target. The misses are where the fit extrapolates: the core at 16 x 16
  (its fit is from `R, C <= 8`) and the `A` loader's word path, a structure the fit has not seen.

**Gates**: fast, `tests/examples/test_systolic_fed.py` (the rules, the operand order, the loader's rate,
pysim exact on `fed` at three points with the flat model within 3 %, the measured search, the cost model
recomputed and the records) and the engine's other fast tests; `-m vitis`, csim at three points; `-m xsi`,
`compare` at both points and the search's ends exactly. `WANT_XSI_GATES` 411 -> 414.

**For the user.** Nothing to decide here. The engine's LUT/FF fit at 16 x 16 rests on `R, C <= 8`: a
sweep at 16 x 16 would make it an interpolation (about 10 csynths of 10 to 16 minutes), if the study needs
LUT closer than 10 %.

### 2026-11-29: the fed engine implemented -- branch `lab/engine-fed-dut`, from `lab/engine-fed` `80afe92d`

The design-space study's request of 2026-11-28. Vivado 2025.1 out of context at 4 ns (`export_design
-flow impl` on each point's csynth, Vitis HLS 2025.1; `examples/systolic/fed_impl.py` ->
`examples/systolic/fed_impl.json`), the three runs side by side with other tool jobs on this machine:

| Point | WNS | achieved | LUT | FF | DSP | BRAM_18K (tiles) | URAM | Vivado |
|---|---|---|---|---|---|---|---|---|
| **16 x 16, 512 bits, `GRAM`, `Kmax` 256** (`Nmax` 256) | **-0.847 ns** | 4.847 ns | 85,894 | 149,117 | 1,043 | 266 (133: 124 RAMB36, 18 RAMB18) | 0 | 7,486 s |
| csynth's estimate | (2.92 ns est.) | | 174,264 | 218,410 | 1,044 | 329 | | |
| 8 x 8, 256 bits, the search's (`Nmax` 256) | +0.231 ns | 3.769 ns | 28,371 | 37,395 | 276 | 259 (129.5: 121, 17) | 0 | 1,642 s |
| csynth's estimate | (2.92 ns est.) | | 63,331 | 68,160 | 276 | 277 | | |
| 8 x 8, 256 bits, the gate's (`Nmax` 64) | +0.207 ns | 3.793 ns | 24,746 | 36,784 | 275 | 110 (55: 47, 16) | 0 | 1,759 s |
| csynth's estimate | (2.92 ns est.) | | 60,129 | 68,152 | 276 | 149 | | |

Implemented over csynth: LUT 0.41 to 0.49, FF 0.54 to 0.68, DSP 1.00, BRAM 0.74 to 0.94 (Vivado packs the
shallow banks: csynth's 18K count is an upper bound).

**Missed: the 16 x 16 point does not close at 4 ns** (TNS -14,964 ns; about 206 MHz). Its worst path is in the
core's step loop, from the loop's own exit compare (`t < steps`) to the partial-sum store's write
(`accs_r[ac_q][i][cg·L + l]`, LUTRAM): 4.771 ns, 90 % of it routing (5 levels: LUT2, two LUT6, MUXF7, MUXF8) --
the loop control fanning out to every element's store. At `Pmax` 1 that store is never written (an output is
one panel, rounded straight to `C`): a compile-time `PMAX > 1` around the store and its drain would remove
it. Not tried, as asked (stop with the measurement); the 8 x 8 points close with 0.2 ns to spare.

**The 8 x 8 fed search** (`aoa_points.py`, `r8c8l8_fed`: 256-bit words, `GRAM`, `Kmax` 256; xsim 2025.1): the
Gram matrix alone 1,615 cycles (4,278 as built), the scan alone 2,123 (3,188), `aoa_pair` ends 1,615 / 3,154 /
3,733 / 5,272 -- **2,118 cycles a search back to back** (5,912 as built; the 16 x 16's 612). The array's own
steps at 8 x 8: the Gram matrix four tiles of 256 and the scan 64 tiles of 16, 2,048 a search and 2,080
with the run-outs: compute-bound.
