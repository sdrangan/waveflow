---
title: CG on the vector unit, golden
parent: CG as a vector program
nav_order: 3
---

# Golden

## The model

The golden is `waveflow.linalg.cg`, the bit-exact model of fixed-point CG: `cg_init`, `mm_step` (step
1) and `vec_step` (steps 2-9), and `cg_solve` for a whole solve. It is the same model the retired
dedicated kernel was checked against, so the program and the kernel are compared on the same bits.
Every register value is an `ap_fixed` stored integer computed with `waveflow.utils.fixputils`; a
hardware that keeps every product and sum exact and rounds where the model rounds is bit-exact with
it, whatever its summation order.

## The formats

`CgFormats` holds a format per register and the dividend widening `g_div`. The unit is built from it
(`cg_config`): the formats become the register groups', the scalars' and the queues' formats. The
default, `CENTRE` in `cg_unit.py` (the `W12g8` set of the measurements):

| register | format |
|---|---|
| `A`, `X` | `<12, 3>` |
| `B`, `P`, `R` | `<12, 4>` |
| `S`, `alpha` | `<12, 5>` |
| `beta` | `<12, 3>` |
| `ps` | `<20, 10>` |
| `rz` | `<20, 9>` |

All are signed, rounding (`AP_RND`) and saturating (`AP_SAT`); the dividends are widened by
`g_div = 6` fraction bits. How to choose them is the CG guide's
([the formats study](../../guide/dsp/legacy/cg_vector.md)).

## The check

`tests/examples/test_vecunit_cg.py` runs the program on the interpreter and compares every `P` the
store sends and the final `X` with `cg_solve`:

- four format sets (`W12g8`, `W10g0`, `W16g4`, `stress`), one to eight iterations, five shapes from
  `8 × 32` to `1 × 1` (`test_cg_program_equals_cg_solve`);
- element-major passes (the hardware's order), both work orders, with and without the last
  iteration's dead work (`test_element_major_passes_and_the_full_last_iteration`);
- a zero column and a converged column, where the guards fire (`test_zero_guards`).

pysim and the RTL are then held to the interpreter: [pysim](pysim.md), [RTL](rtl.md).
