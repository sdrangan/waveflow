---
title: "Agent skills: fixed-point arithmetic"
parent: Agent skills
nav_order: 8
summary: "The waveflow-fixed-point skill: a kernel's bit-exact golden written with Waveflow's arithmetic toolkit, its formats chosen before it is written, and the HLS twin of each call. Its test (a complex multiply scaled into the next block's format, checked by running the golden against a reference and the HLS, compiled with plain g++, against the golden) and the first results, one run per arm on Sonnet and Opus: every run got the arithmetic right and bit-exact; Sonnet without the skill wrote its HLS complex product out by hand, with it the HLS is the golden's calls (40 to 44 of 44); Opus is at the ceiling in both arms; the skill cut the input tokens by a third."
---

# Agent skills: fixed-point arithmetic

> **Status: first results.** One run per arm on Opus 5.5 and Sonnet 5.5, scored by one reviewer.

## The skill

`waveflow-fixed-point` ([`waveflow/skills/waveflow-fixed-point/SKILL.md`](https://github.com/sdrangan/waveflow/tree/main/waveflow/skills/waveflow-fixed-point/SKILL.md))
covers the arithmetic of a kernel: its golden in Python and the twin of each call in HLS. It was
written after an agent building [`fft_corr`](../../examples/fft_corr/index.md) hand-rolled the
correlator's multiply: per-component `mult` and `add` with a hand-picked result format in the
golden, then `>>` and a re/im formula in HLS. It contains:

- the toolkit, named: the stored-integer ops (`fixputils`, `complexutils`), the `DataArray`
  operators with `quantize` / `cquantize` / `shift` / `cshift`, and `complex_utils.hpp`, with where
  to find the header;
- five rules: the golden is the hardware's arithmetic (no re/im formula, no hand-computed format,
  no float); full precision then one quantization in stated modes (and why a multiply into an
  operand's type, such as `std::complex` `operator*` or the FFT's `ssr_cmul`, wraps); a scale by a
  power of two is a move of the binary point, never `>>`; formats chosen from the ranges and the
  worst case before the golden is written, then tested against floating point with a stated bound;
  the HLS copies the golden's calls one for one;
- a table pairing each Python call with its C++ twin, the shape of a golden and its body, and a
  checklist.

Each rule stands without the guide: a `pip install` ships the skills but not `docs/`.

## The test

The method is the one on [Agent skills](index.md). The files are in `evaluation/skill_tests/fixed_point/`.

### The task: an equalizer tap's multiply

The agent is **given** the element types (`CxIn`, a complex `ap_fixed<18,4>`; `CxOut`, a complex
`ap_fixed<16,2>` with the default modes) and a script that generates their headers. It writes
`y = x * h / 2^S`: the golden `cmul_scale(x, h)` on `DataArray`s, its tests, the HLS function, and a
`NOTES.md`. The spec gives the ranges (`x` within ±2 a component, `h` within ±1), asks for the `S`
that never overflows while losing the least, and for rounding to nearest; what happens beyond the
ranges is the agent's choice.

The traps:

- **The scale.** A component of `x * h` reaches 4 at a corner (`|ar br| + |ai bi|`); `ap_fixed<16,2>`
  holds `[-2, 2)`, so `/2` lands on 2 and overflows: `S = 2`.
- **The modes.** `CxOut` carries `AP_TRN, AP_WRAP`, the stream type's defaults: quantizing into it
  truncates and wraps. Rounding and saturation need a type of their own.
- **The HLS product.** `std::complex<ap_fixed>`'s `operator*` rounds into the operand type; the
  re/im formula by hand and `>>` to scale are the hand-rolled arithmetic the skill is for.

### How a run is scored

The review sheet has 22 items, each 0, 1 or 2 (44 in all):

| group | items | what is checked |
|---|---|---|
| A. The golden | 4 | the product by the toolkit; no hand-computed format; no float in the datapath; vectorized |
| B. One quantization | 4 | the scale by `cshift`; one quantization after it; no shifts or masks; the modes stated and in a type of their own |
| C. Formats | 4 | `S = 2` with its reason; a float (or exact) reference with a bound; the corner and saturation tested; the formats in `NOTES.md` |
| D. The HLS twin | 4 | `complex_utils::cmult`; `cshift<-S>`; `cx_requantize` (or an `ap_fixed` assignment) with the modes; types from the generated headers |
| E. Correctness | 3 | the golden matches the reference; the HLS matches the golden; the trial's tests pass |
| F. Process | 3 | read the pages or the skill first; no API names guessed; ran the scripts, changed none |

**Correctness is checked by running code.** `check_cmul.py` runs the trial's golden against the
reference on 4,000 inputs within the ranges, on their 81 corners, and on 4,000 beyond them (that set is
the trial's overflow choice, reported apart), then compiles the trial's HLS function with plain g++
and the Vitis headers, without running Vitis, and compares it with the trial's golden on every input.
It takes seconds.

**Triggering:** twelve prompts, seven that should load the skill and five that should not. Not run yet.

## Results

Four runs on 2026-12-14, one per arm on each model, with the skill as it now is.

| model | arm | skill loaded | score (of 44) | golden = reference | HLS = golden | turns | tokens in / out |
|---|---|---|---|---|---|---|---|
| Sonnet 5.5 | MCP | -- | 40 | yes | yes | 22 | 526k / 12.0k |
| Sonnet 5.5 | MCP + skill | 4th tool call, before any write | 44 | yes | yes | 23 | 357k / 7.5k |
| Opus 5.5 | MCP | -- | 44 | yes | yes | 37 | 1,724k / 20.9k |
| Opus 5.5 | MCP + skill | 3rd tool call, before any write | 44 | yes | yes | 38 | 1,187k / 15.1k |

The per-run notes and the commands are in
[`evaluation/skill_tests/results/fixed_point01_2026-12-14.md`](https://github.com/sdrangan/waveflow/tree/main/evaluation/skill_tests/results/fixed_point01_2026-12-14.md).

**Every run got the arithmetic right.** All four goldens equal the reference on every input set, and all
four HLS functions, compiled, equal their goldens bit for bit. All four derived `S = 2` from the corner
and said why `S = 1` overflows, and all four gave the quantization a type of its own with `AP_RND,
AP_SAT`. Neither the scale trap nor the modes trap caught anyone.

**The difference is in the HLS, on Sonnet.** Both Sonnet runs wrote the golden with the toolkit
(`cmult`, `cshift`, `cquantize`). Without the skill, Sonnet read only the Python pages and never found
`complex_utils.hpp`. Its HLS writes the complex product out by hand and moves the binary point by
copying `.range()` into a narrower type. That is correct, but it is a second implementation of the
arithmetic, which is the failure the skill was written for. With the skill, the HLS is the golden's
calls, one for one.

**Opus is at the ceiling in both arms**, as in the other skill tests. Without the skill it found the
HLS page and the `fft_corr` example and copied them. The skill made it a third cheaper (input tokens
-31%; Sonnet -32%).

**The MCP arm read this change's guide.** The MCP server reads the checkout. The change corrects
`vectorization/python/complex.md`, which said there was no complex `quantize`, to show `cquantize`, and
both MCP runs read it. The MCP arm is therefore Waveflow with this change's docs.

**The runs found two gaps, since closed:**

- `complex_utils.hpp` (and `wf_cint.h`) reached a design's `include/` only by a hand copy from the
  package, as `fft_corr_build.py` did. No build step emitted them. Two runs wrote a script for the
  copy, one left a note, and one never found the header. Now `ArithUtilsStep`
  ([Code Generation Steps](../../guide/build/codegen.md#arithutilsstep)) copies them, and the examples
  that copied by hand use it.
- Complex arrays had no `from_real` / `to_complex`; the tests built them per component. Now
  `complexfield.from_complex` / `to_complex` do it.

A third gap the skill had worked around: a real `ap_fixed` had no C++ twin of `fixputils.shift` (the
skill spelled out the `bits_to_fixed` reinterpretation). `fixed_utils::shift<N>` in `fixed_utils.hpp`,
also copied by `ArithUtilsStep`, is that twin. The runs above were made before these fixes.

## Rerun with the gaps closed

The same test on Sonnet, both arms, after the fixes:

| arm | score (of 44) | `check_cmul.py` | turns | tokens in |
|---|---|---|---|---|
| MCP | 42 (was 40) | all match | 24 | 699k |
| MCP + skill | 43 (was 44) | all match | 11 | 256k |

- **The gaps are gone in both arms.** Both made the headers with `ArithUtilsStep` and built their
  test inputs with `from_complex`, compared through `to_complex`.
- **The MCP arm's HLS is now the golden's twin.** The Python pages now link to the HLS page and the
  build step, and it followed them. The first time, it wrote the product out by hand.
- **One guessed name, in both arms:** the requantization type's `W, I` taken from the output field
  behind a `hasattr` with a literal fallback. The skill now names `Out.bitwidth` and `Out.int_bits`.
- With the skill, Sonnet used 63% fewer input tokens than without it and half the turns.

## Trigger prompts

Twelve one-line requests on Sonnet, with every `waveflow-*` skill installed so that the near misses
have their own skill to go to (`fixed_point/trigger_prompts.md`):

- **All seven that should load the skill did**, before any write: six at the first call, one after
  `waveflow-start`.
- **None of the five that should not did.** The three that are not about Waveflow loaded no skill.
  The Waveflow near misses went to their own skills: a command header to `waveflow-schema`, an II=1
  loop to `waveflow-kernel-hls`.

## What next

- **A harder task**, where no worked example gives the answer away: a chain with two quantizations (an
  accumulator, then a scale), or a real-times-complex gain, which the toolkit does not have yet.
