# chest_kr to RTL: C6 of the Get started example

**Status: not started (2026-12-17).** For a session on the lab machine (Vitis HLS, Vivado and xsim 2025.1).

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
