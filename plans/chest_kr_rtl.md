# chest_kr to RTL: C6 of the Get started example

**Status: done (2026-12-17)**, on the lab machine (Vitis HLS, Vivado and xsim 2025.1). Results and what
departed from the steps: [Result](#result), at the end.
**C6b, leaner arithmetic: done (2026-12-17)**: 24 DSPs, the same bits ([C6b](#c6b-leaner-arithmetic), after the result).

## Goal

`examples/chest_kr` is the [Get started](../docs/gettingstarted/index.md) example: an OFDM channel estimator
for 5G NR uplink DMRS, carried from a question to a timed pysim (C1–C4,
[the page](../docs/examples/chest_kr/index.md)). Its timing is a plan: two seeds are assumed
(`SEEDS = {"rx.enter": 2, "fir.depth": 16}` in `chest.py`), and its resources are not measured.

C6 takes it the last step: HLS bodies for its two kernels, csynth for resources, an RTL run checked word for
word against pysim, the seeds replaced by values fitted from the RTL, and pysim and RTL drawn on one timeline.
The point for the reader: the whole flow, end to end, on a small case. Be honest on the page: the design is
fixed-rate, so the RTL should confirm the plan's formula, and a single RTL run would have been enough here
(the [Overview](../docs/overview/index.md) says when it is not).

Not in scope: the equalizer, the FFT, the Rfdc device, a host program, a board run, more scenarios.

## What exists

- `examples/chest_kr/chest.py`: the schemas (`SlotCmd`, `TableHdr`, `Tag`, `Resp`, `Status`), the edge types
  (`E_RE`, `E_HP`, `E_SIGN`, `E_TAP`, `E_H`), the scenarios (`SCENARIOS`: `test`, `stream`, `bad_table`),
  the stimulus and the expected outputs, and three modules:
  - `DmrsLs`: cut-through at the link rate; the DMRS symbol's pilots times the conjugate sign go to `m_p`
    (`HP_FMT`), the data symbols to `m_d`; the command's tag to the FIR.
  - `WienerFir(macs_per_cycle=8)`: per subcarrier, a 65-tap complex FIR over the pilots with the user's
    table (130 distinct rows of `W_FMT`, streamed in per slot on `s_table`), `ii = ceil(4*65/P)` cycles a
    subcarrier; a table for the wrong user answers `BAD_TABLE` and halts.
  - `ChestEst`: the composite (`DEPTH = {"tag": 4, "p": 4}`).
- `examples/chest_kr/golden.py`: the bit-exact fixed point (`ls_fixed`, `fir_fixed` with `cx.cmult`, a
  `fixed_sum` and one quantize to `H_FMT`), and the formats table in its docstring.
- `tests/examples/test_chest_kr_pysim.py`: golden match per stage and composite; the latency at P = 8 is
  `(33 + 16) + 3275 * 33 = 108,124` cycles.
- `examples/chest_kr/timeline.py`: the activity diagram and the latency sweep from pysim.

## Pattern to copy

`examples/fft_corr` is the closest: hand-written stage bodies in `src/*_task.h`, everything else
generated, a build DAG (`fft_corr_build.py`: `add_system_steps` per scenario, `add_calib_steps` per stage on
a `calib` workload, `run_dag_cli`), and fitted records under `calib/`. `examples/stream_kernel` is the small
version. Read before writing a body: the `waveflow-kernel-hls` skill and
`docs/guide/vectorization/hls/loop_optimization.md`; for the timing, `waveflow-performance`; for the
diagram, `waveflow-timeline` (`add_activity_step` after a traced XSI run).

## Steps

1. **HLS bodies** (`examples/chest_kr/src/`):
   - `dmrs_ls_task.h`: one firing per slot command; 14 symbols, each `N_SC / 4` words; pilots on the DMRS
     symbol multiplied by the conjugate sign (`cmult` to `HP_FMT`), data passed through. II = 1 a word.
   - `wiener_fir_task.h`: read the table for the slot (check the user; `BAD_TABLE` halts), then per
     subcarrier `ii` cycles of `P` complex MACs over the 65-pilot window (edge rows at both ends), the sum
     exact, one quantize to `H_FMT`. The table lives in BRAM/URAM; the pilot window in a shift register or
     a small circular buffer. Use the generated lane routines, never pack words by hand.
   - The bit-exact rule: the body's arithmetic is the golden's, call for call (`waveflow-fixed-point`).
2. **Build DAG** (`examples/chest_kr/chest_build.py`), after `fft_corr_build.py`: `add_system_steps` for the
   composite on `test` and on `bad_table`, through `compare`; a `calib` workload in `chest.scenario()` if
   the calibration needs one, and `add_calib_steps` for `DmrsLs` and `WienerFir` alone, filing records in
   `examples/chest_kr/calib/`.
3. **csynth** of each stage at P = 8 (and P = 4, 16 if cheap): II achieved, latency, LUT / FF / DSP / BRAM /
   URAM. Name the tool version next to every number.
4. **RTL** of the composite on `test` (and `stream`, 4 slots, if it fits the time): word for word against
   pysim, and the latency measured.
5. **Calibrate**: replace `SEEDS` with the fitted values from the records (keep the seeds only as a
   fallback when no record exists), rerun `timeline.py`, and check the latency against the RTL.
6. **Timeline**: pysim and RTL lanes side by side for one slot (`waveflow-timeline`); save it as
   `figures/timeline_rtl.svg` and the HTML beside it.
7. **Docs**: a short **C6** section on `docs/examples/chest_kr/index.md`: the resources table, RTL against
   pysim (the latency, the seeds before and after), the figure, and one honest sentence: for this
   fixed-rate design the RTL confirms the formula, and one RTL run would have answered it alone. Update
   the brief's open questions if anything changed, and this plan's status.
8. **Tests**: keep `tests/examples/test_chest_kr_pysim.py` passing with the calibrated values (update the
   expected latency to the measured one); add an `-m xsi` test that runs the compare, after
   `tests/examples/` siblings that do.

## Done when

- `python -m examples.chest_kr.chest_build` reaches `compare` with no mismatch on `test` and `bad_table`.
- The pysim latency with the fitted values matches the RTL's (cycle-exact, or the difference explained).
- csynth numbers and the timeline are on the page, each with Vitis 2025.1 named.
- `pytest -m "not vitis and not xsi and not gem5 and not sionna" tests/examples/test_chest_kr_*` passes, and
  `pytest -m xsi` on the new test passes on the lab machine.

## If something does not fit

If Waveflow lacks something the bodies or the calibration need (for example, the CFO run's finding that a
timed phase cannot start its output partway into its input), do not work around it: name it as an extension
in this plan and stop for review.

## Result

All of *Done when* holds (Vitis HLS / xsim 2025.1, xczu48dr, 4 ns):

- **Bodies** (`examples/chest_kr/src/`): every loop at II = 1. Bit-exact first in a throwaway C testbench at
  P = 4, 8, 16 and 32, then at RTL.
- **compare**: no mismatch on `test`, `bad_table` and `stream` (the four Munich slots fitted easily).
- **csynth**: the estimator at P = 8 takes 44 DSP, 52 BRAM_18K, 4,344 FF and 7,286 LUT, the clock estimated
  at 2.91 ns. The FIR alone at P = 4 / 8 / 16 takes 16 / 32 / 64 DSP and 50 / 50 / 52 BRAM_18K.
- **Latency**, from the last pilot to the estimate's last word: 108,122 cycles at RTL, 108,120 in pysim
  with the fitted records (108,124 with the seeds). End to end pysim is 3 cycles early. The three cycles
  are the composite's two register slices and the pilot link's FIFO, which a pysim interface does not carry.
  fft_corr shows the same kind of gap (-2).
- **Tests**: `tests/examples/test_chest_kr_pysim.py` now pins the calibrated values. The new
  `tests/examples/test_chest_kr_xsi.py` has four `-m xsi` gates (`WANT_XSI_GATES` 653 -> 657) and one
  tool-free test of pysim against the RTL's cycles.
- **Docs**: a C6 section on the page with `timeline_rtl.svg` / `.html`; the brief's metrics updated.

Where it departed from the steps, and why:

- **The phases.** `rx.enter` (command -> first data word) measured the gap before symbol 0, not the body.
  `DmrsLs` now has `tag` (two leads: the command, the signs), `data` and `pilots` (a symbol's first word in
  to its first word out). `WienerFir` gained `resp`, `status` and `bad` beside `fir`. `SEEDS` holds a seed
  for each, and each is the fallback where no record exists (P != 8: P is a template argument, so another
  P is another piece of RTL).
- **Calibration in shells** (`harness(..., context="internal")`, `shell_of`), the stage on FIFOs as it
  sits in the estimator (`waveflow-performance`). The `calib` workload made each lead bind in some slot.
  The first one did not, and the FIR's table lead was fitted to the gap it happened to see (2,489, now
  1,686): the fit takes a lead's lower envelope.
- **Two body faults that only RTL showed.** (1) The FIR's spare tap past T read a pilot word never
  written. Its weight was zero, but X x 0 is X at RTL, so the operand is now zeroed too. (2) `rx` ran one
  loop over the slot's 14 symbols. Its pipeline held each symbol's last words until the next symbol
  pushed them out, so the DMRS pilots left 5,644 cycles late. It is now a loop per symbol, which drains
  as it ends. The model was right; the RTL check against it found the fault.

Nothing Waveflow lacked blocked a step. One observation for later: a pysim interface carries no FIFO or
register-slice latency, so a composite's pysim runs a few cycles early end to end, by the count of slices
and FIFOs on the path.

## C6b: leaner arithmetic

**Status: done (2026-12-17)**, on the lab machine (Vitis HLS, Vivado and xsim 2025.1). Results and what
departed from the steps: [C6b result](#c6b-result), at the end.

**Why.** A baseline without Waveflow
([`docs/evaluation/agent_skills/without_waveflow.md`](../docs/evaluation/agent_skills/without_waveflow.md))
built the same estimator in 12 DSPs against C6's 44. Two of the reasons are arithmetic the golden chose and
the bodies copied, and chest_kr is a reference example that later runs copy:

- `rx` multiplies each pilot by its sign through `cx.cmult` / `complex_utils::cmult` with the sign an
  `ap_fixed<2,2>`. The sign is only ever `+-1 +- j`, but a `<2,2>` also holds -2 and 0, so HLS keeps the
  multipliers: 12 DSPs that adders would do.
- The FIR's products use `cmult` (4 multiplies); `cmult3` gives the same bits with 3.

Expected after both: `rx` 0 DSP, the FIR at P = 8 24 DSP, the estimator about 24. The H estimate is the
same bits (both changes are exact), so the expected outputs and the latency should not move. The 65-tap
length stays: it is what meets 0.25 dB on Munich. The fixed-point skill's rule 6 now states both rules.

### Steps

1. **The missing helper: a complex product by a sign** (Waveflow has none; the skill says to propose it,
   and this plan does). Follow `cmult3` (`waveflow/utils/complexutils.py`, `waveflow/build/complex_utils.hpp`,
   `tests/linalg/test_cmult3.py`):
   - Python `cx.cmult_sign(va, a, vs, s)` and `cx.cmult_sign_format(a)`: `va * vs` where every component of
     `vs` is `+1` or `-1` (assert it); computed with negations and adds only. The exact result format is
     the operand's plus one bit, `(W+1, I+1)` (a component is `+-ar +- ai`).
   - C++ `complex_utils::cmult_sign(a, s)`: the same, reading only each component's sign bit of `s`, so no
     multiplier is built; the same result type as Python's format.
   - Tests: Python against `cx.cmult` on every sign and corner values (equal values, format one bit
     narrower); the C++ against the Python in the same harness the `cmult3` conformance uses
     (`tests/examples/test_complex_conformance.py`, `-m vitis` where it needs csim).
   - Docs: a row in the fixed-point skill's twin table (`waveflow/skills/waveflow-fixed-point/SKILL.md`,
     copied to `.claude/skills/` and `.agents/skills/`), and change rule 6's sign item from "propose it" to
     "use `cmult_sign`"; a line in `docs/guide/vectorization/hls/complex.md` beside `cmult3`.
2. **The golden** (`examples/chest_kr/golden.py`):
   - `ls_fixed`: `cx.cmult_sign(yq_p, Y_FMT, conj(xq_p), ...)`. `HP_FMT` becomes the helper's format,
     `<17, 4>` instead of `<20, 7>`: take it from `cmult_sign_format`, never typed. Update the formats table
     in the docstring and everything downstream that names a width (the `E_HP` edge, the FIR's product and
     accumulator formats, `chest_config.h` via the build).
   - `fir_fixed`: `cx.cmult3` in place of `cx.cmult`.
   - Check: `tests/examples/test_chest_kr_*` (tool-free) pass, and the H estimates are bit-identical to
     before on every scenario (add an assertion against the pre-change expected outputs, or compare the
     saved ones).
3. **The bodies**, call for call: `dmrs_ls_task.h` with `complex_utils::cmult_sign`, `wiener_fir_task.h`
   with `complex_utils::cmult3`. Remove the `NOTE (2026-12): not the leanest arithmetic` header in each.
4. **csynth** of each stage at P = 8 (P = 4 and 16 if cheap), as in C6 step 3. If `rx` still takes DSPs or
   the FIR more than 24, find out why before going on (a pragma, a bind, the pre-adder width) and say so.
5. **RTL**: `compare` on `test`, `bad_table` and `stream`, word for word; the latency measured. If it moved
   from 108,122, recalibrate (C6 step 5) and redraw `timeline_rtl`; if not, keep the records.
6. **Docs**:
   - `docs/examples/chest_kr/index.md`: remove the "Not the leanest arithmetic" box; update the resources
     table, the summary and the C6 text with the new numbers (Vitis 2025.1 named), and one sentence that the
     DSPs fell from 44 to N after the baseline.
   - `docs/gettingstarted/rtl.md` and `docs/gettingstarted/diagram.md`: their DSP numbers.
   - `docs/evaluation/agent_skills/without_waveflow.md`: the hardware table and "What we changed" with the
     measured numbers, in place of "expected".
   - This section's status, and a short result as in C6.
7. **Tests**: `pytest -m "not vitis and not xsi and not gem5 and not sionna"` passes; `pytest -m xsi
   tests/examples/test_chest_kr_xsi.py` passes; the new helper's `-m vitis` test passes.

### Done when

- `cmult_sign` exists in Python and C++, tested against `cmult`, and the skill uses it.
- csynth at P = 8 on Vitis 2025.1: `rx` 0 DSP and the FIR 24 DSP, or the difference explained.
- `compare` passes on the three scenarios, and the latency matches pysim as in C6.
- The pages above carry the measured numbers, and no "not the leanest" note is left.

If something does not fit, stop as in C6: name it here and wait for review.

### C6b result

All of *Done when* holds (Vitis HLS / xsim 2025.1, xczu48dr, 4 ns):

- **`cmult_sign`** in `complexutils` (with `cmult_sign_format`), `complexfield` (the `DataArray` operator) and
  `complex_utils.hpp`. Tested against `cmult` on every corner pair under every sign
  (`tests/utils/test_cmult_sign.py`), the C++ in the complex conformance in csim (6 new cases, `-m vitis`,
  bit-exact) and its result type in `tests/hw/test_complex_utils_hpp.py`. The skill's rule 6 uses it, and
  its twin table lists it.
- **The same bits.** Every `m_out` word on `test`, `bad_table`, `stream` and `calib`, and every LS word, equal
  to C6's; `test_chest_kr_pysim.py` pins a digest of each scenario's estimate.
- **csynth**: the estimator at P = 8 takes **24 DSP** (44 in C6), 50 BRAM_18K (52), 3,383 FF (4,344) and
  7,668 LUT (7,286), the clock estimated at 2.91 ns. `rx` 0 DSP, the FIR 24. The FIR alone at P = 4 / 8 / 16:
  12 / 24 / 48 DSP and 48 BRAM_18K each. The adders cost `rx` about 600 LUTs (710 -> 1,323 alone).
- **RTL**: `compare` clean on `test`, `bad_table` and `stream`. From the last pilot to the estimate's last
  word, 108,122 cycles, as before. Every status leaves 3 cycles earlier (135,012 for `test`'s first). LS
  now takes 1 cycle, not 4: the pilots leave `rx` 1 cycle after the DMRS symbol's last word.
- **Records**: the stages' identities changed with the pilot link's width (160 -> 144 bits), so both were
  recalibrated and the C6 records removed. The FIR's fitted values are unchanged; `rx.pilots` is 1. pysim
  is still 3 cycles early end to end. `timeline_rtl` and the pysim timeline were redrawn (the pilots 3
  cycles earlier), and so was the chest_kr block diagram (it had been stale since C4).
- **Tests**: the tool-free `tests/examples/test_chest_kr_*` and `tests/utils/test_cmult_sign.py` pass;
  `pytest -m xsi tests/examples/test_chest_kr_xsi.py` passes (4 gates, the cycles updated); the complex
  conformance passes under `-m vitis`.

Where it departed from the steps, and why:

- **The format is `(W+2, I+2)`, not `(W+1, I+1)`.** A part of the product is `+-ar +- ai`, and `-ar - ai` with
  both at the format's minimum is `2^I`, one past what `(W+1, I+1)` holds. Y saturates at -4, so the
  corner can occur. `HP_FMT` is `<18, 5>`, not `<17, 4>`. It still fits the DSP48E2's 18-bit port, so the FIR
  still takes one DSP a multiply.
- **The FIR's operand order.** `cmult3(Hp, w)`, the golden's order, made 24 DSPs but missed timing in HLS's
  estimate: the per-antenna pre-add `hp_r + hp_i` went into a DSP of its own, chained with the multiply in
  one cycle (2.40 + 1.00 ns, 3.39 ns against the 2.92 ns budget). `config_op mul -latency 4` did not help.
  `cmult3(w, Hp)` sums the weight, the same for the 4 antennas, once outside the DSPs. Each per-antenna
  pre-add then sits in a DSP that also post-adds (1.69 ns): 2.91 ns, 24 DSPs, the same bits. The golden
  passes the operands in the same order, and the skill's `cmult3` item now says so.
- **More pages than listed**: `brief.md` (the resources, the latency from the DMRS symbol, question 6),
  `docs/gettingstarted/calibrate.md` (the fitted LS delay), `docs/guide/build/codegen.md`.

Nothing Waveflow lacked blocked a step, beyond the helper this plan added. Two observations for later.
`tests/viz/test_gallery.py` fails on `main` for `aoa_detect` (the redrawn page differs from the committed
one, an absolute path among the differences), as it did for chest_kr before this redraw; not touched here.
And `cmult_sign` costs `rx` about 600 LUTs (a negation, a select and an add a part); an add/subtract
followed by a conditional negation might be leaner, untested.
