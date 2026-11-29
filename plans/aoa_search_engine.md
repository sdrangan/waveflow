# Proposal: the emitter example's systolic unit on `SystolicEngine`

**Status: DECIDED 2026-11-29** (the user delegated the decision to the cloud planning session). The
formats: $\hat{Q}$ at 16 bits (16-bit lanes), the scan's output $W$ at 24 bits with 14 bits of headroom
(32-bit lanes); no loss over float on the accuracy workload (`docs/examples/aoa_detect/param.md`). The
golden stores the conjugates as the engine computes them, and the mapping below is bit-exact against
`waveflow.linalg.matmul` on 48 of 48 channel-blocks. The lab's part: `plans/aoa_devices_rtl.md`, Part D,
extended to the unit itself (below, *If accepted*).

## Why

The systolic unit's computation is the one analytic number left on the decision time's critical path
(`docs/examples/aoa_detect/timing.md`, `results.md`: 598 cycles at 16 × 16, 1,880 at 8 × 8). By
`AGENTS.md`'s rules it should not be a new array: Waveflow has `SystolicEngine`
(`waveflow/linalg/systolic_engine.py`), bit-exact (`waveflow/linalg/matmul.py`), with HLS task bodies
and a cost model calibrated on `xczu48dr_250mhz_vitis2025_1`. Building the unit on it replaces the
estimate with a calibrated model now and a synthesized block later.

## The mapping

The ring holds a channel's block as `x[sample][antenna]`, that is $X^T$ ($B \times n_{rx}$).

1. **The Gram matrix, one `MUL_AH` command**, with `A = B = x` as stored ($k_p = B = 256$,
   $m = n = n_{rx} = 16$):
   $A^H B = \overline{X}\,X^T = \overline{\hat{Q}}\cdot B$ -- the **conjugate** of $\hat{Q}$, from the
   ring's layout with no transpose or conjugation. (Checked by hand against `golden.py`'s
   `Qr`, `Qi`: the engine's real part is `Qr`, its imaginary part `−Qi`.)
2. **The scan, one `MUL` command**, $\overline{W} = \overline{\hat{Q}}\,\overline{U}$ ($m = 16$,
   $k_p = 16$, $n = L = 256$), with $\overline{U}$ the conjugated steering table, constant.
3. **The power per direction**, $p_\ell = \mathrm{Re}(u_\ell^H w_\ell) = \sum_i \mathrm{Re}(U_{i\ell})
   \mathrm{Re}(W_{i\ell}) + \mathrm{Im}(U_{i\ell})\mathrm{Im}(W_{i\ell})$: the same number from the
   conjugates. Not a matrix product (a column-wise dot), so not the engine's: a short `VecUnit`
   program (`waveflow/vecunit/`), or a small leaf kernel, then the largest.

## What it changes, for the user to decide

- **The number formats.** The engine stores registers in `lane_bits`-wide lanes (16 by default,
  `waveflow/linalg/formats.py`, `mem_format`).
  - $\hat{Q}$ is 18 bits in the golden (`q_bits`): either 32-bit lanes, or $\hat{Q}$ at 16 bits.
    The golden's `requant` (round half up, then saturate) is `AP_RND` / `AP_SAT`, so the quantization
    itself carries over exactly.
  - $W$ is exact in the golden (about 39 bits). Through the engine it is a stored register, so it
    needs a format of its own (`w_bits`, `w_headroom`, and a shift), a new rounding step in the golden.
  - Either changes the golden's numbers, so `param.md`'s format table and the untimed phase's loss
    split would be rerun.
- **The scan's time.** The engine's tile period is $\max(k_p, RC/L, L)$ (`period()`): a tile's $R
  \times C$ outputs drain $L$ lanes a cycle. At $R = C = 16$ the scan's 16 tiles take 16 cycles each
  only if $L = 16$ (a 512-bit word of 16-bit complex lanes); at $L = 4$ they take 64 each, **1,024
  cycles** against the analytic 289, which would move the 16 × 16 points of `results.md`. This is the
  first thing to check, from the cost model, before anything is built.
- **What is calibrated.** The engine's core is characterized at $R \le 8$, $C \le 8$, $L \le 8$ and
  words of 64 or 128 bits (`waveflow/linalg/calib/modules/engine_core-*`). The 8 × 8 analytic
  numbers agree with its period model at $L = 8$ (a scan tile $\max(16, 64/8, 8) = 16$ cycles). **The
  16 × 16 points are outside it**: at $L = 8$ a scan tile is $\max(16, 256/8, 8) = 32$ cycles, a
  search's compute about 820 cycles rather than 598; $L = 16$ needs 512-bit words. So the best point of
  `results.md` (16 × 16, one 512-bit bank) rests on an engine configuration not yet characterized: a
  lab calibration at $R = C = 16$, $L = 8$ and 16, before the point is trusted.
- **The engine's sizes**: `Mmax`, `Kmax` ($\ge 256$ for the Gram), `Nmax` ($\ge 256$ for the scan),
  and whether the calibrated points cover them (`waveflow/linalg/calib/`).

## If accepted, the steps

1. pysim: `SearchUnit` built from `SystolicEngine` (+ the dot and the largest), the golden's formats
   updated to the engine's, the units' gates (`tests/examples/test_aoa_units.py`) bit-exact again;
   its time from the engine's cost model, replacing `systolic_cycles`.
2. Rerun `results.md`'s points with it.
3. A lab plan: the unit's csynth and XSI gate against pysim, at the chosen $R$, $C$, $L$.
