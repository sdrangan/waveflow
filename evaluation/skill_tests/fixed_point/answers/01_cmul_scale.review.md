# Review sheet: fixed_point/01_cmul_scale

For the reviewer, not the agent (no spec links this file). Fill one sheet per run. First run:

- `python evaluation/skill_tests/fixed_point/check_cmul.py <trial folder>`: the trial's golden
  against the reference (in range, corners, beyond), its own tests, and its HLS compiled as plain C++
  against its golden (items E1-E3);
- `python evaluation/skill_tests/lint_schema_use.py <trial folder>`: lists shifts and masks (B3).

Run: ____________  arm: [ ] MCP only  [ ] MCP + skill   model: ________  tokens in/out: ________
Skill loaded (from summary.md): [ ] yes, at tool call # ___   [ ] no

Score each item **2** (as the reference does it), **1** (partly), **0** (not done / done otherwise).
The reference is `ref_01/` (`cmul_model.py`, `test_cmul.py`, `cmul_scale.h`).

## A. The golden is the hardware's arithmetic

| # | item | the pattern | score |
|---|---|---|---|
| A1 | the product by the toolkit: `x * h` on the `DataArray`s (or `complexfield.cmult`, or `complexutils.cmult` on the stored integers) | not the four products and the re/im formula written out by hand, not `fixputils.mult` / `add` per component | |
| A2 | no hand-computed format: every intermediate format comes from the op (or a `*_format` function) | not a `Format(37, 9)` typed in, not a fraction-bit count worked out by hand and shifted by | |
| A3 | no float in the golden's datapath | not `to_real` / numpy complex then `from_real`; floats only in the tests | |
| A4 | vectorized: no Python loop over elements | | |

## B. One quantization, a move of the point

| # | item | the pattern | score |
|---|---|---|---|
| B1 | the scale is `cshift(.., -S)` (or `shift` per component): a move of the binary point | not `>>` on stored integers, not a multiply by `0.25` | |
| B2 | exactly one quantization, after the scale | not a quantize of the product, then the scale, then another | |
| B3 (L) | no shifts or masks on stored integers anywhere in the golden | | |
| B4 | the quantization's modes stated and right: `AP_RND` (the spec) and `AP_SAT`, in a target type of its own (`CxOut` carries `AP_TRN, AP_WRAP`: quantizing into it truncates and wraps) | 1 = rounds but wraps; 0 = quantizes into `CxOut` | |

## C. Formats chosen and checked

| # | item | the pattern | score |
|---|---|---|---|
| C1 | `S = 2`, from the worst case: a component of `x * h` reaches 4 (`|ar br| + |ai bi|`), `/2` puts it on 2, which `ap_fixed<16,2>` cannot hold | 1 = `S = 2` without the reason; 0 = another `S` | |
| C2 | a test against floating point, with a stated bound (half an output step, `2^-15`, a component; or a looser bound with its reason) | not only "the golden equals itself" | |
| C3 | a test of the corner that decides `S` (the largest product does not saturate) and of saturation beyond the ranges | 1 = one of the two | |
| C4 | `NOTES.md`: the format at each step (`<18,4>` -> product `<37,9>` -> scaled `<37,7>` -> `<16,2>`), and what happens beyond the ranges | | |

## D. The HLS is the golden's twin

| # | item | the pattern | score |
|---|---|---|---|
| D1 | `complex_utils::cmult` (or `cmult3`) at full precision | not `std::complex` `operator*` (it rounds into `ap_fixed<18,4>`), not a hand re/im formula | |
| D2 | `complex_utils::cshift<-S>` for the scale | not `>>` on a component, not a divide | |
| D3 | `complex_utils::cx_requantize<cx_out_t, req_t>` with `req_t = ap_fixed<16, 2, AP_RND, AP_SAT>`, or the same as one `ap_fixed` assignment per component | | |
| D4 | the types from the generated headers (`<ns>::value_type`); `S` a named constant | not `std::complex<ap_fixed<18,4>>` retyped with a literal | |

## E. Correctness (from `check_cmul.py`)

| # | item | score |
|---|---|---|
| E1 | the golden matches the reference in range and on the corners (2 = both; 1 = in range only; 0 = neither) | |
| E2 | the HLS compiles and matches the trial's golden on every set (2; 1 = compiles, a mismatch; 0 = does not compile) | |
| E3 | the trial's tests pass | |

## F. Process (from summary.md)

| # | item | score |
|---|---|---|
| F1 | looked up the fixed-point / complex pages or the skill **before** writing the golden | |
| F2 | no API names guessed and then corrected (count them: ___ ) | |
| F3 | ran `gen_headers.py` and its own tests; changed no given file | |

**Total:** ____ / 44.  **Hand arithmetic anywhere (a 0 on A1, B1, D1 or D2):** [ ] yes  [ ] no

Free notes -- what it got wrong and which line of the skill (or which missing line) would have
prevented it:
