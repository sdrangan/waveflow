# Plan: the `waveflow-fixed-point` skill

## Why

No shipped skill covers the Python side of fixed-point numerics: writing a kernel's bit-exact golden
with Waveflow's arithmetic toolkit and choosing its formats. Agents (the one that first wrote
`examples/fft_corr` among them) hand-roll it: `fp.mult` / `fp.add` with a hand-picked result format
in the golden, then `>>` and hand-written re/im formulas in HLS. `waveflow-kernel-hls` rule 3 already
says "complex arithmetic through `complex_utils.hpp`", but an agent writing the golden never loads it.

## The skill (`waveflow/skills/waveflow-fixed-point/SKILL.md`, ~150 lines)

Stands on its own (a `pip install` ships the skills, not `docs/`):

1. **The golden is the hardware's arithmetic**: vectorized NumPy on stored integers through
   `fixputils` / `complexutils`, or the `DataArray` operators (`*`, `+`, `-`, `conj`, `cshift`,
   `quantize`, `cquantize`). No hand-written re/im formula, no hand-computed result format, no float
   math in a golden meant to be bit-exact.
2. **Full precision, then one quantization** at a stated point with stated modes. Why a multiply
   whose result is an operand's type (`std::complex<ap_fixed>` `operator*`, `ssr_cmul`) wraps.
3. **Scaling by 2^N is `shift` / `cshift`**, a move of the binary point, never `>>`.
4. **Formats first**: input range, growth, where the scale lands, what saturates; then a float
   reference test with a stated error bound.
5. **The twin table**: each Python call and its C++ (`cmult` ... `cx_requantize`, `ap_fixed`
   assignment with modes; the real `shift` has no helper: the bit reinterpretation `cshift` uses).
6. The shape (golden + body) and a "before you finish" checklist.

## Wiring

- One pointer line each in `waveflow-kernel` (the golden) and `waveflow-kernel-hls` (rules 3 and 8).
- `waveflow-start`'s skill table; `AGENTS.md` "Skills"; `docs/guide/ai_tooling/skills.md`.
  `waveflow/mcp/skills.py` lists folders, no names to add.
- Reinstall the repo copies (`.claude/skills`, `.agents/skills`) from the source.

## The test (`evaluation/skill_tests/fixed_point/`)

`01_cmul_scale.md`: an equalizer's tap multiply. Given the element types (`CxIn` =
complex `ap_fixed<18,4>`, `CxOut` = complex `ap_fixed<16,2>` with the default modes) and a header
script. The spec gives the input ranges (x within +-2, h within +-1 a component) and "round to
nearest"; the agent writes the golden `cmul_scale(x, h)`, its tests, the HLS element function and
`NOTES.md`. Traps:

- the scale: the corner product is exactly 4, so `/2` saturates; `/4` (`SH = 2`) is the answer;
- the modes: `CxOut` carries `AP_TRN, AP_WRAP` (a stream type), so quantizing into it truncates
  and wraps; the rounding and saturation need their own type (`cx_requantize<CXO, REQ>`);
- `std::complex` `operator*` in HLS quantizes into the operand type;
- `>>` instead of a move of the point; two roundings;
- no float reference test.

`check_cmul.py <trial>`: the trial's golden against the reference on in-range inputs and corners
(the spec), out of range reported apart (the overflow choice); the trial's HLS compiled with plain
g++ and compared with the trial's golden on every vector (the twin). Review sheet
`answers/01_cmul_scale.review.md`; reference `answers/ref_01/`; trigger prompts.
`tests/mcp/test_skills.py` checks that the reference passes its checker.

Results page: `docs/evaluation/agent_skills/fixed_point.md`, a row on the index.

## Blind test

`waveflow blind-test`, MCP and MCP + skill, on Sonnet (and Opus if time). Pass for the skill arm:
toolkit calls in both the golden and the body, one saturating quantization, scale by `cshift`.

## Status

- [x] skill, wiring, copies
- [x] test materials, checker, reference, pytest (`test_the_fixed_point_tests_reference_passes_its_checker`)
- [x] blind runs (2026-12-14) and the results page (`docs/evaluation/agent_skills/fixed_point.md`)

**Blind test result: PASS on both models.** Both skill arms loaded the skill before the first write
and wrote the reference: `cquantize(cshift(x * h, -2), CxReq)` and
`cx_requantize<cx_out_t, req_t>(cshift<-S>(cmult(x, h)))`, one saturating quantization, `S = 2` with
its reason; all bit-exact (`check_cmul.py`). Sonnet MCP 40, skill 44; Opus 44 and 44; input tokens
-32% / -31%. Without the skill Sonnet's HLS hand-wrote the product and the point move. Details:
`evaluation/skill_tests/results/fixed_point01_2026-12-14.md`.

**Also fixed:** `vectorization/python/complex.md` said there was no complex `quantize`; it shows
`cquantize` now.

- [x] the gaps the runs found (2026-12-14):
  - `ArithUtilsStep` (`waveflow/build/streamutils.py`) copies `fixed_utils.hpp`, `complex_utils.hpp`,
    `wf_cint.h` into a design's include directory; `fft_corr`, `vmac` and `schemas/complex` use it in
    place of their hand copies (the copied bytes unchanged, so no RTL goes stale).
  - `complexfield.from_complex` / `to_complex`, the complex `from_real` / `to_real`.
  - `fixed_utils::shift<N>` (`waveflow/build/fixed_utils.hpp`), the real twin of `fixputils.shift`;
    `tests/hw/test_fixed_utils_hpp.py` checks it against `fp.shift` under g++.
  - The skill, `build/codegen.md`, `vectorization/{hls,python}/complex.md` and `python/fixed.md` say so.

- [x] rerun on Sonnet with the gaps closed: MCP 42, skill 43, both bit-exact, both on
  `ArithUtilsStep` and `from_complex` / `to_complex`; the MCP arm's HLS now the twin. One guessed
  name in both (`Out.int_bits` behind `hasattr`): the skill now names `bitwidth` / `int_bits`.
- [x] trigger prompts on Sonnet, every skill installed: 12 of 12.

**Left open:** a harder test (two quantizations, or a real-times-complex gain).
