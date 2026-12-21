# Plan: NCO and CORDIC -- a sincos core, a rotation core, and the kernels on them

**Status: ACCEPTED 2026-12-19. Stages 1, 2, 3, 4, 6a DONE (core, its C++ twin bit-exact on Vitis 2025.1's own `ap_fixed`; `SinCos` and `Nco` in pysim with codegen; the five RTL gates pass on the xczu48dr at 4 ns, Vitis / Vivado 2025.1, end cycles pinned; the whole gate suite passes). Stage 6c: the model DONE but for FF's worst case -- a ledger of 34 csynth runs (`models/nco_resources/ledger/`, Vitis HLS 2025.1, xczu48dr at 4 ns, every II 1, every clock under 4 ns) and a three-level model on it (`calib.estimate`, `get_rm` on `SinCos` and `Nco`): EXACT where measured, INTERPOLATED (the fit, corrected by the nearest measured point of the same structure and regime) inside the measured range, EXTRAPOLATED outside with the command that measures the point. DSP and BRAM counted, exact on all 34. Held out a parameter value at a time, INTERPOLATED: LUT 0.87 % mean, 3.9 % worst; FF 3.51 % mean, **16.0 % worst** (the gain-compensated CORDIC mixer at S = 4), over the 10 % bar -- met since (2026-12-21, the five gates filed: 39 points, FF 1.88 % mean, 9.5 % worst). Open: the gain multiply's register threshold unmeasured at 22-23 bits; `cmult3` over HLS's budget (3.392 ns); the larger range. NEXT: 6b (timing calibration).**

## Why

`docs/guide/systems/library.md`, *What no block covers*, lists CORDIC, phase (`atan2`) and NCOs as gaps.
Every radio design ends up needing one of them: a frequency-offset correction after the RFDC, a tone to
sound a channel, a second mixing stage at baseband, the phase of a correlation peak. Today a design writes
its own each time, and nothing gives its cost.

Two interfaces came up first, and they are not the same block:

1. **angles in, (cos, sin) out**: no state, one sample in, one sample out;
2. **phase0 and dphase in a command, complex samples in, the samples rotated out**: a phase accumulator
   that carries from sample to sample (and maybe across commands), in the command-response shape.

A port set that changes with a `mode=` parameter would mean every schema, test, timing record and guide
page splits by case. So the plan follows the `SsrFft` precedent instead. **One shared core of functions**
(each a bit-exact Python model with its HLS twin), and **thin kernels on top, one per interface**.
Parameters are for variations that keep the ports the same (formats, lanes, which implementation).

## Decisions

- **D1. Separate the sincos core from rotation.** A mixer does not always need the rotation, and a tone
  does not need a data path. In CORDIC terms, sincos is rotation applied to a constant:
  `sincos(z) = cordic_rotate(1/K, 0, z)`. So the code is shared, and HLS trims the first stages after
  constant-propagating the fixed input.
- **D2. Two sincos implementations**, behind one signature, with `impl` as a build parameter:
  - `"cordic"`: shift-add stages, no DSP, no BRAM, latency about one stage per bit;
  - `"lut"`: a quarter-wave table plus a first-order Taylor correction,
    `sin(θ0 + δ) ≈ sin θ0 + δ·cos θ0` (the usual DDS form). One or two BRAMs plus one DSP, low
    latency. It is often smaller than CORDIC at moderate precision.
- **D3. Two mixer datapaths**, with `datapath` as a build parameter of the mixer (the ports do not change):
  - `"cordic"`: CORDIC rotation on the data sample. No DSP; the gain K lands on the data (D6);
  - `"multiply"`: sincos, then a complex multiply (`cmult` / `cmult3` in `complex_utils.hpp`). 3-4 DSP
    per lane; the precision is easy to control, and one sincos can be **shared by many channels**
    (Stage 7).
- **D4. Phase is unsigned, in turns**: a `Wp`-bit word where `2^Wp` is a full turn, so the accumulator
  wraps for free. An angle input is in turns as well, never radians. Sincos uses the top `Wa ≤ Wp` bits
  (truncated; dithering is open question 4). The CORDIC's `atan` table is in turns.
- **D5. Quadrant pre-rotation.** The top two bits of the angle (three for an octant fold in the LUT) map
  it into `[-π/4, π/4]`, so the CORDIC converges and the LUT holds a quarter wave.
- **D6. CORDIC gain on data.** `gain_comp=True` multiplies by `1/K` (a constant, CSD shift-add or one
  DSP a component). `False` leaves the gain `K ≈ 1.6468` in and reports it on the block, so a design can
  fold it into a later scale. The default is open question 2. Sincos always folds `1/K` into its initial
  `x`, so this question is only for rotation.
- **D7. Lanes.** The packing factor is not a parameter of its own. It follows the word layout rule
  (`pf = W // elem_bits`, `lane_capacity<W>()` in the generated array utils). Ports carry different
  elements, though: an angle of `Wa` bits, a (cos, sin) pair of `2·Wo`, a complex sample of `2·Wd`. So
  one shared word width `W` would give each port a different PF, and the ports would not keep up with one
  another. The block therefore takes **`S`, the samples a cycle**, and derives each port's word width as
  `S × its element's bits`, as `SsrFft` derives `2·W·R` from `R` (`waveflow/dsp/ssr_fft/types.py`).
  A design that has to meet a given width, such as the RFDC's `samp_per_word`, gets a small helper that turns
  that width into `S`; it is not a block parameter. With `S` samples a word, lane `k` uses `φ + k·Δ`, and the accumulator
  advances by `S·Δ` a word. The `k·Δ` offsets are computed once a command, not once a word. The lane loop follows
  `docs/guide/vectorization/hls/loop_optimization.md`: one word per iteration with the compute
  unrolled, and words unpacked through the generated `<elem>_array_utils`, never by hand.
- **D8. `Nco` follows `docs/guide/systems/command_response.md`.** A command carries `tx_id`, `n`,
  `phase0`, `dphase` and a `continue_phase` flag (ignore `phase0` and keep the accumulator). The results
  are headed by a `Resp` that echoes it, with a `Status` per command on its own stream. An `n` that is not
  a multiple of `S` is an error and is fatal: close the output, report it, stop taking input.
- **D9. The output format is the user's, and a shift sets where the scale lands.** The rotating
  kernels (`Nco` mixer, `CxMult`, `CordicVector`'s magnitude) take `out_fmt` and an integer `shift`.
  The full-precision result (the rotation's or `cmult`'s growth, plus the CORDIC gain if
  `gain_comp=False`) is scaled by `2^shift` (`cshift`, moving the binary point, not the bits), then
  requantized to `out_fmt` with its rounding and overflow modes (`cx_requantize`; `quantize` in the
  golden). Defaults: `shift = 0`, round to nearest, saturate. A shift cannot absorb `K ≈ 1.6468`, which
  is not a power of two; it can only bring it within a factor of √2. That is why `gain_comp` stays a
  separate choice. `SinCos` and the tone source have unit amplitude by construction: `out_fmt` only.

## The core (functions, not kernels)

```text
phase_acc(phase0, dphase, n, lanes)           # the NCO's state -> per-sample phases, wrapping
sincos(angle, impl="cordic"|"lut", fmt...)    # angle in turns -> (cos, sin)
cordic_rotate(x, y, z, n_iter, fmt...)        # used by sincos(impl="cordic") and by the mixer
cordic_vector(x, y, n_iter, fmt...)           # later (Stage 8): -> (magnitude, angle)
```

Each function is a bit-exact integer model in numpy, vectorized over samples, built on `fixputils` /
`complexutils` formats (`waveflow-fixed-point`). Next to it is a floating-point reference that the tests
measure the error against (max error, SFDR of a tone). Internal CORDIC widths are the input width plus
`ceil(log2 n_iter) + 2` guard bits. The HLS twins are templated headers:

- `wf_cordic.h`: `cordic_rotate`, `cordic_vector`, `sincos_cordic`; fully unrolled, PIPELINE II=1;
- `wf_sincos_lut.h`: `sincos_lut`, its table generated from the same Python that the model reads.

## The kernels

| block | ports | parameters | notes |
|---|---|---|---|
| `SinCos` | `s_in`: angles; `m_out`: (cos, sin) | `impl`, `S`, angle and output formats, `n_iter` | Interface 1. No state. Is it a plain stream block, like `StreamBroadcast`, or command-response (open question 5)? |
| `Nco(source=True)` | `s_cmd`; `m_out`: e^{jθ} samples + `Resp`; `m_status` | `impl`, `S`, `out_fmt`, `Wp`, `Wa` | A tone generator: `phase_acc` → `sincos`. |
| `Nco(source=False)` | the same, plus `s_data`: complex samples in, rotated out | as above, plus the data format, `datapath`, `gain_comp`, `shift` | Interface 2, the mixer. Down-conversion is a negative `dphase`. |
| `CxMult` (Stage 7) | `s_a`, `s_b` → `m_out`, element-wise complex product | `S`, formats, `out_fmt`, `shift` | So one tone can be shared: `Nco(source=True)` → `StreamBroadcast` → N × `CxMult`. Whether it is a library block or an example's pattern is open question 6. |
| `CordicVector` (Stage 8) | complex in → (magnitude, angle) out | `n_iter`, `S`, formats | `atan2` / magnitude, for phase detectors and AGC. |

`source=True` only drops `s_data`: the command schema, the accumulator and its tests are the same. That is
the same kind of change as `SsrFft`'s `direction="runtime"` adding a port. If the two forms turn out to
share little code, they split into two blocks (an exit, not the plan).

Timing is set by the design: one word a cycle, II = 1, and a latency of `n_iter` + a few cycles
(CORDIC) or a fixed handful (LUT). Each kernel states it as a timed phase, and the RTL checks it
(Stage 6).

## Timing and resources: harnesses, models, held-out checks

Each kernel gets its own harness and its own records, as `waveflow-performance` says. Nothing is fitted
to a parent.

**Timing.**
- Every kernel declares timed phases at its own ports: per command, a `start` span from the command's
  read to the first output word (the pipeline fill: `n_iter` + c for CORDIC, a few cycles for the LUT),
  then a word a cycle at II = 1, then a `drain` span to the `Resp` / `Status`.
- The seeds come from the body's structure and are labelled placeholders until calibrated.
- `workload("calib")` sweeps `n` and gaps between commands; `calib_holdout` holds out values of `n`
  (for example 48 and 200).
- `add_calib_steps` times it at RTL and files the fit through `ModuleStore` on
  `xczu48dr_250mhz_vitis2025_1`.
- A kernel meant to sit inside a composite (`CxMult` in the shared-tone pattern) is also calibrated
  with `context="internal"`.

**Resources: a `VitisResourceModel` per kernel.**
- `resource_structure()` sits beside each body, as `FirCompute`'s does
  (`docs/guide/resource_model/vitis.md`).
- **Counted, no free parameters:**
  - DSPs: `MultGroup`s for the LUT sincos's Taylor correction (2 a lane), the `"multiply"` datapath
    (4 a lane, or 3 with `cmult3`), and `gain_comp` (2 a lane, unless it becomes shift-add);
  - BRAM: the LUT's quarter-wave sine table (`2^lut_addr` entries). Cos is read from the same table
    at the mirrored address, so each lane uses both ports of its own copy: `S` copies,
    `bram_estimate(S, 2^lut_addr, W_tab, part)`, and a LUTRAM count when it falls below the threshold;
  - the `hls::stream`s through `fifo_blocks`.
- **Fitted LUT / FF basis**, starting from the body's terms:
  - `S · n_iter · w_int`: the CORDIC's x, y, z adder bits, `w_int` the internal width;
  - `S · W_out`: the output requantize;
  - `S`: per-lane glue;
  - `Wp`: the accumulator.
  - A term is kept only if it lowers the leave-one-out error. Each counter gets its own subset
    (`fit_basis`).
- **The sweep** runs csynth on Vitis HLS 2025.1, xczu48dr, 4 ns:
  - `S` ∈ {1, 4};
  - `impl` ∈ {cordic, lut};
  - `datapath` ∈ {cordic, multiply};
  - `n_iter` ∈ {10, 14, 18};
  - the output and data widths ∈ {12, 16, 18}.
  - The points are chosen to cover the space, not the full product, about 30-40 builds.
- **Held out:** about 6 points chosen before the fit and never fitted (an interior `n_iter` = 14
  point, a width of 18 against a fit at 12 / 16, both values of `S`). The model is judged only on them:
  - DSP and BRAM exact;
  - LUT and FF within 5 % mean and 10 % worst. The `SystolicEngine` model reached 3.7 / 3.3 % mean
    held out.
  - The numbers and the held-out table go on the guide page, with the tool version.
- **Extrapolation:** the model's range is the sweep's box. Outside it, `lookup` refuses and names the
  command that measures the point.

## Resuming on the lab machine

The rules are AGENTS.md's *Tests*: a gate never synthesizes, a skip fails a gate run, a measurement is
run by hand and recorded with its part, clock and tool version, and the tests check the record.

1. **Stage 2.** `pytest tests/dsp/nco/test_hls_core.py`: with Vitis installed it compiles the core
   against Vitis's own `ap_fixed` headers (`find_vitis_include_dir`) and must not skip. It needs `g++` on
   PATH: on Windows, the mingw g++ bundled with Vivado (the one the XSI flow's `run.bat` uses).
2. **Stage 6a, build.** `python -m waveflow.scripts.xsi_prereqs --only nco`: the five gates, each on the
   xczu48dr at 4 ns (`NCO_PART`, `NCO_PERIOD_NS` in `rtl.py`; the generated `gen/nco*.tcl` must say so), the
   `tests/gates/nco/<name>_build.py`, each codegen then csynth in `tests/gates/nco/<name>/`. A body that
   fails csynth is fixed in `waveflow/dsp/nco/src/` (never in a generated file), and the g++ core test
   rerun. Note each top's achieved II from its csynth report: the sample loops must reach II = 1.
3. **Stage 6a, run.** `pytest -m xsi tests/dsp/nco/test_xsi.py -n 4 --dist loadgroup`. A mismatch:
   compare pysim's and the RTL's recordings in `tests/build/_xsi_work/<top>/`, decide which is
   wrong against the model, fix it. Then pin each gate's end cycle in the test, as the other system
   gates do, and record the five cycle counts and IIs in the progress log with the tool version.
4. **Then the whole gate run** (`python -m waveflow.scripts.xsi_prereqs`, then
   `pytest -m xsi -n 4 --dist loadgroup`): `WANT_XSI_GATES` is 426 with the NCO's five.
5. **Stage 6b**, timing (`waveflow/dsp/nco/timing.py`; its docstring says how). Each of 39
   configurations -- the five gates and the 34 of the resource ledger, reusing their builds -- through
   `rtl.build_dag(..., calibrate=True)` `--through calib_phases`: its `workload("calib")` traced at RTL,
   the spans fitted (`nwords` 48 and 200 held out on the mixer and source), a record per
   configuration filed in the platform's `ModuleStore`, which the blocks' phases load
   (`hw._calib_dir`), and each report in `models/nco_timing/ledger/<label>.json`. Then, off the lab
   machine as for resources: a model across configurations (latency against the csynth pipeline depth
   and the I/O around it; fill and status), EXACT where measured, and the seeds in `hw.py` replaced.
6. **Stage 6c**, resources (`waveflow/dsp/nco/calib.py`; its docstring says how). The sets are
   pre-registered (`RESOURCE_FIT`, 28 points; `RESOURCE_HOLDOUT`, 6), the smaller range the user
   chose: `s` 1 and 4, `n_iter` 10 / 14 / 18, `out_w` and `data_w` 12 / 16 / 18, `wa` 14 / 18 (16 held
   out), `lut_addr` 8 / 10 / 12, each kernel, implementation, datapath and gain compensation. Every
   point compiles under g++ (all 34 tops, `-fsyntax-only`), and the core is bit-exact at the sweep's
   corners (`test_hls_core.py`, `sweep*`).
   1. `python -m waveflow.dsp.nco.calib sweep <dir> fit`, then `... sweep <dir> holdout`: one csynth a
      point (about 30 s each, so about 20 min), each in `<dir>/<label>/`, a row `<dir>/<set>_<i>.json`
      each (LUT, FF, DSP, BRAM_18K, the estimated clock, the sample loop's II). Resumable; a failed
      point is reported and the rest carry on. `<dir>` is build output, outside the repository or
      git-ignored.
   2. Before fitting, read the fit rows' DSP and BRAM against `counted()`: the per-structure DSP counts
      (`DSP_LUT` 2, `DSP_CMULT` 3, `DSP_GAIN` 2 a lane) are a hypothesis -- small products (the table's
      correction is 6-12 bits by 14-20) may go to LUTs. Correct the rule from the **fit** rows only, and
      say so in the log. Note any point whose estimated clock is over 4 ns or whose II is not 1.
   3. The rows and their csynth XML reports are filed as a ledger
      (`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_resources/ledger/`, its
      `README.md`). The model is rebuilt from it anywhere, with no Vitis: `python -m
      waveflow.dsp.nco.calib fit` fits LUT and FF on all of it, runs the evaluation and files
      `params.json` beside it.
   4. **Three levels** (`calib.estimate(kind, **params)`, and `SinCos.get_rm` / `Nco.get_rm` for
      `estimate_system`): EXACT, the ledger's row; INTERPOLATED, inside the range measured for the
      point's structure and in a regime measured there, the fit times the measured-to-fitted ratio of
      the nearest such point; EXTRAPOLATED, the fit alone, what crossed the edge, and the command that
      measures it (`calib measure <dir> <kind> k=v ...`, a row `added_<label>.json` the ledger reads).
   5. **The evaluation** (filed in `params.json`, checked by `test_calib.py`): leave one point out, and
      leave out every point with one value of one parameter; the basis chosen afresh in each fold; each
      held-out point predicted at the level the rest give it. The bar applies at INTERPOLATED.
   6. Later: the 250 MHz routed probe, the larger range (widths past the 18-bit DSP edge), the gain
      multiply's register threshold at 22-23 bits.

## Where it lives

| what | where |
|---|---|
| core models | `waveflow/dsp/nco/model.py` (`phase_acc`, `sincos`, `cordic_rotate`, `cordic_vector`, the LUT tables) |
| schemas | in `waveflow/dsp/nco/hw.py` (`NcoCmd`, `NcoResp`, `NcoStatus`, `NcoCode`) |
| pysim kernels | `waveflow/dsp/nco/hw.py` (`SinCos`, `Nco`, later `CxMult`, `CordicVector`) |
| HLS | `waveflow/dsp/nco/src/wf_nco.h` (the core), `nco_sincos_task.h`, `nco_task.h`; the configuration struct and body steps in `waveflow/dsp/nco/hls.py`; codegen and the build DAG in `waveflow/dsp/nco/rtl.py` |
| calibration | `waveflow/dsp/nco/calib.py` (the sweep, the ledger, the three-level model, the evaluation, `python -m waveflow.dsp.nco.calib`), records on `xczu48dr_250mhz_vitis2025_1`; `resource_structure()` in `hw.py` |
| tests | `tests/dsp/nco/` (`test_model.py`, `test_hw.py`: pysim and codegen, `test_hls_core.py`: the C++ core under g++, `test_xsi.py`: the `-m xsi` gates); the gates' builds in `tests/gates/nco/` |
| guide | `docs/guide/dsp/nco.md` for now (a short page); later `docs/guide/dsp/nco/index.md` (the blocks), `cordic.md` (the theory: iterations, gain, error against width and iterations, LUT vs CORDIC); rows in `systems/library.md`, removed from *What no block covers* |
| skills | a line in `waveflow-rf` (the NCO beside the RFDC's hard mixer) and `waveflow-fixed-point` (the core functions), sources in `waveflow/skills/` and their two copies |

The layout mirrors `waveflow/dsp/ssr_fft/` (`model.py`, `hw.py`, `hls.py`, `calib.py`, `src/`).

## Stages

| stage | what | done when |
|---|---|---|
| 0 | this plan | accepted, open questions 1-4 answered |
| 1 | the core models: `phase_acc` (wrap, lanes, `continue_phase`), `cordic_rotate`, `sincos` (cordic and lut); tests against floating point: max error and SFDR against `n_iter`, `Wa` and the output width, as the theory predicts; quadrant edges (0, ±¼, ½ turn) exact | model tests pass; a table of error against parameters for the guide |
| 2 | the HLS twin `wf_nco.h` (CORDIC and table in one header), bit-exact against the model on a phase ramp and a rotation sweep: `tests/dsp/nco/test_hls_core.py`, g++ on the `ap_fixed` headers (the open-source ones, or Vitis's own when installed). The task bodies are checked at RTL by 6a, not by a separate csim | the test passes on Vitis 2025.1's own headers |
| 3 | `SinCos`: pysim kernel, codegen, harness test that asserts counts | pysim and codegen tests pass |
| 4 | `Nco`, source and mixer, both datapaths, `gain_comp`: pysim, codegen; tests: a phase carried across commands, a tone's frequency exact to the bin, a rotated tone lands at DC, the fatal error on a bad `n` | pysim and codegen tests pass |
| 5 | guide pages, library rows, skill lines | the pages build into the `kb` index; `waveflow kb search "NCO mixer frequency offset"` finds them first |
| 6a | RTL gates: `-m xsi`, five configurations (`tests/gates/nco/gates.py`): each kernel, each implementation, each datapath, `S` = 1 and 4. Built by `xsi_prereqs`, never by the gate; the RTL's recordings equal pysim's, which the golden step checks against the model | the five gates pass at Vitis / Vivado 2025.1, each one's end cycle pinned |
| 6b | timing calibration: `add_calib_steps` per kernel, records filed | pysim within the fit's bound of the RTL on the held-out `n` |
| 6c | resource sweep and model: csynth on the grid, the `VitisResourceModel` fitted, checked on the held-out points; a 250 MHz routed probe as `streams/rfsoc_probe.py` does | DSP / BRAM exact, LUT / FF ≤ 5 % mean, ≤ 10 % worst held out; timing met or the slowest path named |
| 7 | the shared tone: `CxMult`, and the pattern `Nco(source=True)` → `StreamBroadcast` → N × `CxMult`, priced against N mixers | pysim and RTL; the crossover N where sharing wins, by DSP and LUT |
| 8 | `cordic_vector` and `CordicVector` | as Stages 1-3 and 6 for it |
| 9 | a curated example (frequency-offset correction after the RFDC, or an RF-loop tone), written to `waveflow-example` | the user's call, as for `StreamDispatch` |

## Open questions

1. ~~Throughput~~ **DECIDED 2026-12-19: `S` = 1 and 4.**
2. **Precision targets.** The plan assumes a 16-bit output, `Wp` = 32, `Wa` = 18, `n_iter` = 16
   (CORDIC) and `gain_comp` on, unless the user says otherwise. Stage 1's error table shows what each
   choice buys.
3. ~~`dphase` per command or per sample~~ **DECIDED 2026-12-19: per command** (a loop's update arrives
   as the next command with `continue_phase`).
4. ~~Dithering~~ **DECIDED 2026-12-19: none.**
5. **`SinCos`'s protocol**: a plain stream block (no command; the framing passes through, as with
   `StreamBroadcast`), or command-response like everything else? The plan leans to a plain stream,
   because it holds no state and has no error to report.
6. **`CxMult`**: a library block, or a pattern in an example? *Library blocks* says to write a dedicated
   kernel for simple work; the shared-tone pattern is the argument for a block.
7. **The RFDC's hard NCO**: should the guide page say when to use the converter's mixer instead
   (`docs/guide/rf/rfdc/index.md`), and should `Rfdc` model it? The plan says yes to the first and
   leaves the second out of scope.

## Progress log

| date | stage | what happened |
|---|---|---|
| 2026-12-21 | 6c | **The five RTL gates filed in the resource ledger: 39 points, refitted; their reports to come from the lab.** Each gate's csynth (Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e at 4 ns, every II 1) as its timing record holds it (`csynth_rebuilt` false: the gate's own build) written as `rows/added_<label>.json`; the gates answer `EXACT`. `calib file-gates` (`file_build`) files a point from a finished build, its row and its XML reports; the lab runs it to add `reports/<label>/` (the rows it writes must equal these). DSP and BRAM counted exactly on all 39. Refit on 39: the same basis for LUT and FF. Evaluation, INTERPOLATED, a value held out (16), mean / worst with the neighbour: LUT 0.92 / 3.7 % (the fit alone 0.89 / 3.6 %), FF 1.88 / **9.5 %** (was 3.51 / 16.0 %) -- **FF's worst now meets the 10 % bar**: fit_15 (the gain-compensated CORDIC mixer at S = 4) has the gate `mix_cordic_s1` (its configuration at S = 1, n_iter 16) as a measured neighbour in its regime, 0.4 %; the worst is now the table SinCos at S = 4 with lut_addr 10 held out. `NEIGHBOURS` stays 1 (FF lowest; LUT within 0.03 % of the fit alone). Before they were filed, the 34-point model had predicted the five within 3 % on LUT and FF. |
| 2026-12-21 | 6b | **A short burst's fill is its own.** `TimedPhase.pipeline` (both paths): a load that came short (TLAST before the words asked for) no longer waits the fill fitted on the asked-for words; the store's own beats and the tail rule price it, as the HLS loop exits at the TLAST. The mixer gates' `test` workload, pysim with the records against RTL (Vivado xsim 2025.1, xczu48dr at 4 ns): `mix_cordic_s1` 132 against 133 (was 137), `mix_multiply_lut_s4` 122 against 123 (was 127): a cycle early on every command, the +4 on the TLAST_EARLY command gone. |
| 2026-12-21 | 5, 9 | **The docs brought up to date, and a block example.** `docs/guide/dsp/nco.md`: no longer "in progress"; setting the frequency (`dphase`, the sign, `CONTINUE_PHASE`) with a run snippet (`snippets: run`), choosing a configuration (accuracy from Stage 1, cost from the ledger), beside the converters. `systems/library.md`: a row for `SinCos` / `Nco`, and CORDIC and NCOs off *What no block covers*. Skills: an NCO section in `waveflow-blocks`, a line in `waveflow-rf`. `examples/nco/` (a library block in its harness, catalogued): a QPSK stream's 31.25 MHz offset removed at 1 GS/s in two commands, pysim word for word with the model, within 1.45 LSB of the clean signal; its page tabulates the five gates' csynth (Vitis HLS 2025.1, xczu48dr at 4 ns) beside the resource model's estimates (within 3 %, fitted without them) and their timing records, pysim against RTL; `tests/examples/test_nco.py` checks both tables against the records. The plan's Stage 9 showcase (frequency-offset correction after the RFDC) is still open. |
| 2026-12-21 | 6b | **The 5 left timed: 39 of 39 configurations have a record.** Vitis HLS / Vivado xsim 2025.1, xczu48dr-ffvg1517-2-e at 4 ns, main at `fad9531e`; `timing run ~/nco_sweep` kept the 34 and ran mixer fit_14, fit_22, holdout_2 and source fit_26, holdout_5 in 47 s (their system tops regenerated: the only pads TDATA `[35:32]`; no csynth re-run, each identical to the resource ledger). Every row clean, `max_abs_residual` 0 on every span, held-out `nwords` 48 / 200 exact, tool `vitis 2025.1`. Mixer `latency` = SAMPLES depth + 1 (fit_14 depth 9: 10; fit_22 15: 16; holdout_2 11: 12), `start` 14 / 21 / 17, binding on the 9 back-to-back commands and `latency` on the 3 late ones; source `start` 12 (fit_26, TONE depth 7) and 14 (holdout_5, depth 8); fill nwords - 1, status 1. |
| 2026-12-21 | 6b | **Three fixes after the lab's run (34 of 39 points timed, every span exact); the 5 left not yet re-run.** (1) `build/system_top.py`: a 32-bit port on a 36-bit net (S = 1 with an 18-bit word) padded TKEEP / TSTRB as `[3:4] = 0'd0` (36 // 8 == 32 // 8), which xelab refuses (VRFC 10-1219); `_narrow_bits` now gives no pad for a signal that is not narrower. This failed mixer fit_14, fit_22, holdout_2 and source fit_26, holdout_5. (2) `SinCos._overlap` (f1317c1) was an instance attribute, which the module identity hashes: every SinCos key moved and its records went unread. It is now a method, the keys are back to what they were, and the 16 SinCos records were re-filed under them (renamed, key and signature replaced: the old keys rebuild exactly). A test now checks that every point in the timing ledger loads its record. (3) A record's `max_abs_residual` scored a lower bound on rows where the other bound held (`latency` 15 to 23 on every mixer) and a fixed span against its rows (`fill_time` 127 on every SinCos): `fit_phase` now keeps those rows apart (`above`, `floor`) and `max_abs_residual` counts them only when the RTL is shorter than predicted; the 34 records' residuals were recomputed from their ledger rows, all 0. A timing record's tool now names the version, from the csynth report (`vitis 2025.1`). Correction to 6a: csynth's sample-loop depth is 12 for `mix_cordic_s1` (not 13) and 9 for `src_cordic_s4` (not 10). The fits (Vitis HLS / Vivado xsim 2025.1, xczu48dr at 4 ns): SinCos latency = depth (7 to 11), fill 0 fixed; mixer latency = depth + 1, start = depth + 4 to 7; source start = depth + 4 to 6; fill nwords - 1, status 1 throughout. pysim with the records against RTL on the test workload: the mixer one cycle early a command (137 against 133: +4 on the TLAST_EARLY command, whose fill pysim prices on the commanded words), SinCos 34 against 35. |
| 2026-12-21 | 6b | **34 of 39 configurations calibrated at RTL, every span exact; 5 fail to elaborate (a system-top bug on 36-bit words).** Vitis HLS / Vivado xsim 2025.1, xczu48dr-ffvg1517-2-e at 4 ns, main at `f1317c10`. **Mixer gate** (`mix_cordic_s1`) with its two bounds: `start` 18 binds on the 9 back-to-back commands, `latency` 13 on the 3 late ones (csynth's SAMPLES iteration latency is 12: depth + 1), fill nwords - 1, status 1; all 12 rows clean, residual 0. pysim with the record on the test workload: statuses 26 / 48 / 81 / 108 / 137 against RTL's 27 / 49 / 82 / 109 / 133 -- a cycle early, as every burst, except the last command's, which ends early (TLAST_EARLY, 3 of 8 words): its fill is priced on the commanded `nwords` (7 cycles; RTL 2), so +4 (the seed: 172). **SinCos**: `f1317c10`'s `self._overlap` is an instance attribute, so it is in the structure signature and moved every SinCos key (the gate's `9c8d2fd5` -> `b7f7e0db`, its record orphaned and the seed loaded); the gate point re-run, the same fit re-filed; pysim then a cycle early on every burst (last word 34 against RTL's 35; the seed 44). **The run** (`timing run ~/nco_sweep`, 18 min 25 s on one process): 26 csynths re-run (the 14 SinCos and 12 mixer points of the first sweep, and the 3 that then failed) -- codegen copies the current `include/nco_task.h` (`71b32102`, the source body only) over the copy each point's stamp hashed, and the stamp hashes `include/` flat, SinCos included; all 29 identical to `models/nco_resources/ledger/rows/` (LUT, FF, DSP, BRAM, clock, II). **Results**, every row of every span clean (neither side stalled), worst residual 0.00 cycles, held-out `nwords` 48 / 200 exact, the refit from the corpus equal to the filed fit: SinCos (16) latency = csynth's element-loop iteration latency on every point (7-11), fill fixed 0; mixer (14) `latency` = SAMPLES depth + 1 on every point, `start` = depth + 4 to 7, `start` binding on 9 rows and `latency` on 3 everywhere, fill nwords - 1 (II 1), status 1; source (4) `start` = TONE depth + 4 to 6, fill nwords - 1, status 1. **Failed** (`calib_system_xsi`, xelab VRFC 10-1219, part-select direction): fit_14, fit_22, holdout_2 (mixer), fit_26, holdout_5 (source) -- S = 1 with an 18-bit data or output word, so the widest word is 36 bits; `build/system_top.py` makes the device's nets 36 bits and pads a 32-bit output's TKEEP / TSTRB `[3:4] = 0'd0` (36 // 8 = 32 // 8). Not changed here. **Odd**: a record's `max_abs_residual` counts a lower bound's held-out rows where the other bound held (mixer `latency` 15-23 on every mixer record) and a fixed span's rows (SinCos fill 127); its `tool` is `vitis` with no version. The orphaned `sin_cos-9c8d2fd5` is not checked in. |
| 2026-12-21 | 6b | **The lab's next points: the source clean, the mixer needing a second bound; added, not yet re-run.** RTL (Vivado xsim 2025.1, xczu48dr at 4 ns): SinCos with the fill fixed -- latency 10 (csynth's depth), the test workload's last word 42 against RTL's 35, the rest from `overlap=2` holding short bursts (4 matched within a cycle): `SinCos` now overlaps `max(2, depth)` bursts. `src_cordic_s4`: start 14, fill nwords - 1, status 1, residual 0. `mix_cordic_s1`: the latency from the data's first word was 21 on the first command and 34 after, because each input port's two-word register slice takes the next data while the body is still on the previous command; the command (its last word to the first sample) is 18 throughout. So the mixer's first sample has two lower bounds, `latency` (s_data.first) and `start` (s_cmd.last). Framework: `pipeline()` takes leads (spans from another endpoint's event to the store's first beat) as `produce()` does, and a stream's stall flag allows a millionth of a cycle (a float tie had marked unheld bursts stalled). The mixer's `calib` workload adds three commands whose data comes `LATE_DATA_GAP` = 512 cycles after the data before, so `latency` binds on those. The mixer's pysim at 172 against RTL's 133 on the test workload is the placeholder seed (start 25): with start 18 it is 137. The lab's mixer record is to be deleted and the point re-run. |
| 2026-12-20 | 6b | **The lab's first point (`sincos_cordic_s1`) found SinCos's fill fitted wrong; fixed, not yet re-run.** RTL (Vivado xsim 2025.1, xczu48dr at 4 ns): latency 10 cycles on all 8 bursts (csynth's depth 10); fill nwords - 1 (II 1). SinCos's phase has no feature, so `fit_phase` filed the fill's mean, 49 cycles, and pysim then held every burst under 50 words for 49 cycles (the test workload's last word at 260 against RTL's 35; the seed gives 72). The fill of a free-running element loop is a fact of its structure, not a measurement: its input paces its output (`pipeline`'s tail, last input + latency), so its fill bound is 0. Framework: `TimedPhase(..., fixed=(span,))` -- a fixed span is reported against its rows and keeps its seed (`fit_phase`); SinCos's `fill_time` is fixed. The lab's record and ledger entry for that point are to be deleted and the point re-run. |
| 2026-12-20 | 6b | The timing calibration written, not yet run: `rtl.build_dag(..., calibrate=True)` adds `add_calib_steps` (the block's `workload("calib")`, sharing codegen and csynth), its record filed in the packaged platform's store, where the phases now look (`hw._calib_dir`; the seeds stand until a configuration's record exists). `timing.py` runs it on the five gates and the 34 ledger configurations and files each report as `models/nco_timing/ledger/<label>.json`. The pysim half runs here on each kind (`calib_golden` passes); the RTL half is the lab's. |
| 2026-12-20 | 6c | **Why the fit is kept, and where 6c stops.** Against what an agent would do by hand -- take the nearest measured point of the same structure -- on the same folds (a parameter value left out, INTERPOLATED): nearest point LUT 18 / 46 %, FF 17 / 43 % (mean / worst); the fit with its neighbour LUT 0.9 / 4 %, FF 3.5 / 16 %. Scaling the nearest point by its lanes does not close the gap (EXTRAPOLATED: about 30 % mean against 3-6 %). The sweep is sparse, so the nearest point differs in two or three parameters at once. The user's call: the model is good enough for now -- how an agent will use an estimated or extrapolated value is not yet known, so the fit is not tuned further. A possible later step: list the nearest measured points in every non-EXACT answer's facts. |
| 2026-12-20 | 6c | **The model rebuilt on the ledger, in three levels; nothing resynthesized.** The user's direction: a measured point is exact, the fit is for what is not measured, and the fit is judged by pretending values were never measured. `calib.py`: `ledger()` reads the 34 rows; `estimate(kind, **params)` keys a query by every parameter, the defaults filled from the block, and answers EXACT from the ledger, INTERPOLATED or EXTRAPOLATED by `tier()` -- a point's structure (kind, datapath, the sine's implementation, gain compensation) must have measured points; each parameter that reaches its hardware inside their range (`s` at a measured value: no fold tests a lane count in between); and its regime (gain multipliers registered, `d * 2 pi` on a DSP) measured there. INTERPOLATED is the fit scaled by the measured-to-fitted ratio of the nearest point of the same structure and regime (`NEIGHBOURS` 1); EXTRAPOLATED is the fit alone, with what crossed and `calib measure ...`. `get_rm` on `SinCos` and `Nco` returns it (`NcoResourceModel`): `estimate_system` prices a mixer by its ledger row at EXACT. Leave-one-out now in closed form (the same basis and error as the lab's fit on the 28 fit rows, 0.6 s against minutes). **Fit on all 34**: LUT on `s`, `s*cordic_bits`, `s*data_w`, `s*lut*tab_w`, `command`, `s*gain_reg`, `s*command`; FF as before; DSP and BRAM counted, exact on all 34. **Evaluation** (Vitis HLS 2025.1, xczu48dr at 4 ns; the basis chosen afresh in each of 34 + 14 folds), mean / worst, linear -> with the neighbour: a point left out, INTERPOLATED (17): LUT 1.11 / 5.1 -> 0.82 / 2.6 %, FF 3.47 / 17.1 -> 3.39 / 12.2 %; a value left out (`n_iter`, `out_w`, `data_w`, `wa`, `lut_addr`, a value at a time), INTERPOLATED (15): LUT 1.01 / 5.9 -> 0.87 / 3.9 %, FF 5.76 / 33.8 -> **3.51 / 16.0 %**; EXTRAPOLATED, a value left out (73): LUT 2.78 / 13.3 %, FF 6.42 / 35.7 % (linear; the neighbour does not help there, so it is not used). Of 1, 2 or 3 neighbours, chosen on these figures: 1 (FF lower, LUT within 0.1 %). The candidate terms were written after the fit set's reports were read, so the evaluation tests the model's form on unmeasured values, not the choice of terms. **Bar** (at INTERPOLATED, a value left out): LUT met; FF's mean met, its worst not -- 16.0 %, fit_15, the gain-compensated CORDIC mixer at S = 4, its x/y chain started a stage later by HLS (the 6c row before). The old `score` and its once-only held-out set are retired: every row has been seen. |
| 2026-12-20 | 6c | **The sweep checked in as a ledger** (`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_resources/ledger/`), for the resource model to be rebuilt off the lab machine; nothing refitted, resynthesized or scored. `rows/`: the 34 rows (`fit_0`-`fit_27`, `holdout_0`-`holdout_5`), unchanged; `reports/<label>/`: each point's csynth XML reports, unchanged (4 for a `SinCos` point, 5 for a mixer or source point; 156); `README.md`: tool, part and clock (Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e at 4 ns), the builds, a line per row. **191 files, 5.95 MB** (reports 5.92 MB, under the 20 MB line, so all kept). Built from: the 29 `SinCos` and mixer points `67421a7f` (2026-12-20, 06:29-06:44 EST), the five source points `71b32102` (07:55-07:57 EST, after its body's fix). **They still describe the current bodies**: `67421a7f..71b32102` changed only `nco_task.h` under `waveflow/` besides `calib.py` and `params.json`; a fresh codegen of all 34 points (`rtl.generate_for`, no csynth) matches each point's build-time `include/` and `gen/` file for file, but for the 29 older points' `include/nco_task.h` (`67421a7f`'s). The `SinCos` tops do not include it; the mixer tops instantiate only `nco_task`, identical in text and line numbers in both versions -- the change is `nco_src_task`'s body, which no mixer top instantiates, and the header comment. No point affected. The held-out rows have been seen, so the ledger counts them as points like the others, not a clean test. |
| 2026-12-20 | 6c | **The source's body fixed, its points re-measured, FF refitted; not scored.** (1) **`nco_src_task`** (`waveflow/dsp/nco/src/nco_task.h`) takes the mixer's 6a shape: a phase register a lane, `ph[k] = phi0 + k * dphase`, each advanced by `S * dphase` a word, `last = n - S` made once a command, one exit at the bottom on the final word. The phase the command leaves is a register the loop carries through a select, `end = final_word ? ph[0] : end`. Tried first, `phase = ph[0]` after the loop: at S = 1 HLS still sums the recurrence, whose trips it can count, into `phi0 + n * dphase` (`mul i32 %cmd_dphase, %cmd_n`, 3 DSPs; gone at S = 4); the select-carried register has no closed form, and the multiply is gone at every S. No pragma. Bit-exact: `pytest tests/dsp/nco -m "not xsi"` passes, `test_hls_core.py` 24, none skipped. (2) **Gates**: `xsi_prereqs --only nco` rebuilt the five tops (Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e at 4 ns): `src_cordic_s4` 2.897 -> 2.742 ns, depth 11 -> 10, DSP 0; the other four unchanged (2.856, 2.740, 2.742, 3.392 ns, depths 10, 8, 13, 12), every II 1. The five gates pass cold (xsim, Vivado 2025.1, 17.4 s); `src_cordic_s4`'s `END_CYCLE` 102 -> 98, re-pinned: its loop a stage shorter, each of the four answered commands ends a cycle sooner (first status 24 -> 23, last tone word 96 -> 92), and the `BAD_N` status after them with them. (3) **Re-measured** (fit_24-27 and holdout_5: rows and builds deleted, holdout_5's unopened, then `sweep ... fit` and `... holdout`; Vitis HLS 2025.1, xczu48dr at 4 ns), clock and DSP before -> after: fit_24 (CORDIC, S = 1) 2.742 -> 2.742 ns, 3 -> 0; fit_25 (CORDIC, S = 4) 2.865 -> 2.773 ns, 3 -> 0; fit_26 (table, S = 1) 2.74 -> 2.74 ns, 5 -> 2; fit_27 (table, S = 4) **4.491 -> 2.74 ns**, 15 -> 12; holdout_5 2.742 -> 2.742 ns; every II 1. `DSP_SRC_PHASE` removed: DSP and BRAM exact on all 28 fit rows. (4) **FF, read from the fit rows' csynth reports.** fit_15 and fit_17 do not part at the CORDIC's stage cut: HLS cuts the x/y chain two iterations a stage on every CORDIC fit row (an adder 0.81-0.96 ns at 12-26 bits and its select 0.32-0.38 ns: two fit the 2.92 ns budget, three do not; z, an add of a constant, runs three a stage), so a stage count says what `s*cordic_bits` says (the cut's x/y registers as a term: leave-one-out 9.15 % against 9.20 %). fit_15's extra FFs are its eight gain multipliers, which HLS registers in their DSPs (`mul_24s_18ns_42_2_1`, latency 1, 125 FF each: 1000 FF); fit_17's are combinational (`mul_21s_18ns_39_1_1`, 0 FF). Three terms added (`CANDIDATES`), each lowering FF's leave-one-out error: `s*gain_reg`, two registered gain multipliers a lane for an x/y operand wider than `GAIN_MUL_REG_W` = 21 bits (the fit rows: 20 and 21 combinational, 24 and 25 registered; 22-23 unmeasured), 9.20 -> 7.09 %; `quarter_carry`, SinCos's quarter-turn select, which its `if (!s_in.empty())` body turns into a phi HLS carries through every CORDIC stage once a block, 2 x xy_w x ceil(n_iter / 2) bits (exact on its six CORDIC rows: fit_2's 468 FF), -> 5.63 %; `s*command`, a lane's 32-bit phase register and offset in the mixer and the source, -> 3.81 %. Tried, not kept (no lower error, FF or LUT): the cut's x/y registers; the values csynth books at a flat 64 FF and 32 LUT, whatever their width, once carried three stages (a lane's quadrant, the multiply datapath's sample, the block's control); `s*gain_comp`. `MAX_TERMS` 5 -> 7. **Refit** (`calib fit ~/nco_sweep`; Vitis HLS 2025.1, xczu48dr at 4 ns): FF on `s*cordic_bits`, `s*lut*tab_w`, `s*multiply*tone_w`, `command`, `quarter_carry`, `s*gain_reg`, `s*command` -- leave-one-out mean 3.81 % (worst 16.5 %, fit_17; 2 of 28 over 10 %), in-sample mean 2.83 %, worst 14.2 % (fit_17); LUT on `s`, `s*cordic_bits`, `s*data_w`, `s*lut*tab_w`, `s*multiply*tone_w`, `command`, `s*command` -- leave-one-out mean 1.95 % (worst 9.8 %), in-sample mean 1.26 %, worst 5.1 % (fit_23); DSP and BRAM exact. **What FF does not see**: with gain compensation HLS starts the x/y chain a stage later, so three of a lane's direction bits (`pos`, `wf_nco.h`) wait three stages and csynth books each at 64 FF (fit_17: 12 of them, 768 FF) -- the scheduler's choice, with no quantity before csynth (fit_12, gain-compensated at `n_iter` 10, has none). This corrects the previous row: FF follows the registers HLS adds, not the CORDIC's stage cut. Seen by mistake, after the model was filed: holdout_5's resources, which `sweep` prints and its log keeps (`~/nco_sweep/sweep_holdout*.log`); nothing changed after. Not scored. |
| 2026-12-20 | 6c | **Swept and fitted; not scored.** First, after pulling the codegen fix: `xsi_prereqs --only nco` rebuilt the three tops whose header changed (`sincos_cordic_s1`, `sincos_lut_s4`, `src_cordic_s4`; same clock, II and depth), the five gates pass cold with every `END_CYCLE` unchanged (17.4 s), and `test_hls_core.py` runs 24, none skipped, on Vitis 2025.1's headers. **The sweep** (`python -m waveflow.dsp.nco.calib sweep ~/nco_sweep fit`, then `holdout`; Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e at 4 ns, one csynth at a time, about 27 s a point): 28 of 28 and 6 of 6 measured, none failed, **every sample loop at II 1**. Estimated clocks: **one over 4 ns, fit_27** (`nco_src`, table, S = 4, `lut_addr` 10): **4.491 ns** -- the source still reads `phi + off[k]` from one shared phase, the chain fixed in the mixer in 6a (the CORDIC source at S = 4 meets it, 2.865 ns); the seven multiply-datapath points (fit_18-23, holdout_4) all 3.392 ns, inside 4 ns but over HLS's 2.92 ns budget (`cmult3`'s pre-adder, as in 6a); every other point 2.74-2.89 ns. **The DSP rule, corrected from the fit rows only** (the held-out rows' resources not read): BRAM matched `counted()` on all 28; DSP missed on 9, for two reasons the csynth schedules name. (1) The table has a third product, `d * two_pi()` (`wf_nco.h`, the residual times a constant): HLS puts it in LUTs for a 4-bit `d` (fit_6, 8, 10, 23, 26) and on a DSP for a 6- or 8-bit one (fit_7, 9, 11, 18, 20, 27) -- `DSP_LUT_TWO_PI` 1 when `d` is wider than `DSP_LUT_D_W` 4 bits (5 bits unmeasured). (2) The source has 3 DSPs a block, at every S and impl: HLS replaces the phase a command leaves (`phase = phi` after the TONE loop) by its closed form `phi0 + n * dphase`, a 32 x 32 multiply (`mul i32 %cmd_dphase, %cmd_n`); the mixer's loop exits on its data, so it has none -- `DSP_SRC_PHASE` 3. With both, DSP and BRAM exact on all 28 fit rows. **The fit** (`python -m waveflow.dsp.nco.calib fit ~/nco_sweep`, filed at `models/nco_resources/params.json`): LUT on `s`, `s*cordic_bits`, `s*data_w`, `s*lut*tab_w`, `command` -- leave-one-out mean 3.2 %, in-sample mean 2.3 %, worst 10.7 % (fit_23, the table mixer at S = 4, `lut_addr` 12); FF on `s*cordic_bits`, `s*lut*tab_w`, `s*multiply*tone_w`, `command` -- leave-one-out mean 9.2 %, in-sample mean 7.9 %, worst 31.2 % (fit_15, the CORDIC mixer at S = 4 with gain compensation: 5914 measured, 4066 predicted). FF follows where HLS cuts the CORDIC's adder chain into stages more than the adder bits (fit_15, `n_iter` 14, has more FFs than fit_17, `n_iter` 18), so a held-out FF score under 5 % is unlikely. Not scored: the held-out set is spent once, the user's call. |
| 2026-12-20 | 6a | **The whole gate suite** (step 4), on main at `9a116bae` in a worktree seeded with the lab checkout's csynth projects (each judged by its content stamp; the RTL simulations all run fresh): `xsi_prereqs` 871 s, everything built; `pytest -m xsi -n 4 --dist loadgroup` 30 min 2 s: 406 passed, 2 xfailed, no skip, 409 collected plus the quarantined `xsi` gates (the 426 floor met), and 1 failed only because the seeding copied `<top>_proj/` without its sibling `logs/` (`test_xsi_toy_unit_fused_dependent_passes` reads the csynth log); with the log copied it passes. Seen in passing: a `cg_pool` gate now leaves `examples/cg_pool/xw/` (not git-ignored). |
| 2026-12-20 | 6c | The sweep written (`waveflow/dsp/nco/calib.py`, `tests/dsp/nco/test_calib.py`), not yet run: 28 fit and 6 held-out configurations pre-registered over the smaller range (the user's choice: widths 12-18, below the DSP's 18-bit edge); DSP and BRAM counted (the DSP rule a hypothesis to check on the fit rows), LUT and FF fitted with leave-one-out basis selection, scored once. Generating all 34 tops found a bug the gates' default widths hid: `SinCos` and the source included the 16-bit data samples' lane routines, which their builds do not generate, so any `out_w` other than 16 failed to compile. Fixed: `render_cfg(..., data=)` emits them only for the mixer. This changes the `SinCos` and source gates' configuration header, so `xsi_prereqs` rebuilds those three. `test_hls_core.py` now also runs seven of the sweep's corners: bit-exact (g++ 13, open-source `ap_fixed`). |
| 2026-12-20 | 6a | **DONE.** Built by `xsi_prereqs --only nco` on the xczu48dr-ffvg1517-2-e at 4 ns (each `gen/nco*.tcl` checked), Vitis HLS 2025.1; csynth 23-33 s a top. **Main's bodies missed the clock in the mixer** (the sincos and source tops met it): `mix_cordic_s1` estimated 3.767 ns against HLS's 2.92 ns budget (4 ns less 1.08 ns uncertainty) -- the loop's exit (`i + S >= n` chained with the data word's TLAST into a `break`, 200-887) could not be split, so HLS sized every stage to it and packed three CORDIC stages a cycle; `mix_multiply_lut_s4` estimated 4.491 ns, over the target itself -- HLS turned the lanes' `phi + k*dphase` into a chain of adds on the loop-carried `phi`. **Fixed in `src/nco_task.h`** (the mixer only): a phase register a lane, `phi0 + k*dphase`, each advancing by `S*dphase` (one add a lane on the recurrence), and one exit at the bottom, `i == last || TLAST`, with `last = n - S` made once a command (loop_optimization.md's rule). Bit-exact behaviour unchanged (`pytest tests/dsp/nco -m 'not xsi'`: 73 pass, the core test's 10 among them). **After, csynth (estimated clock, sample loop II and depth):** `sincos_cordic_s1` 2.856 ns, II 1, depth 10; `sincos_lut_s4` 2.740 ns, II 1, 8; `src_cordic_s4` 2.897 ns, II 1, 11; `mix_cordic_s1` 2.742 ns, II 1, 13; `mix_multiply_lut_s4` 3.392 ns, II 1, 12. **Open:** that last one is inside 4 ns but over the 2.92 ns budget (slack -0.47): `cmult3`'s 17-bit pre-add (2.40 ns) into its multiply (1.00 ns) in one DSP, a path of the shared `complex_utils.hpp`, not the NCO's -- for 6c's routed probe to settle, or `cmult` (a DSP more a lane, bit-identical) if it fails. **RTL (xsim 2025.1):** `pytest -m xsi tests/dsp/nco/test_xsi.py -n 4 --dist loadgroup` -- 5 pass, 17.5 s cold, RTL equal to pysim word for word on the first run. Each gate now asserts its word and burst counts against the golden and pins the cycle its last word leaves (`END_CYCLE`): `sincos_cordic_s1` 35 (24 words), `sincos_lut_s4` 27 (18), `mix_cordic_s1` 133 (5 statuses; 36 words on `m_out`), `mix_multiply_lut_s4` 123 (5; 31), `src_cordic_s4` 102 (5; 27). pysim's run (`pysim.json`, the placeholder seeds) says 72, 28, 145, 90 and 120 cycles in the same order: uncalibrated until 6b. |
| 2026-12-20 | 6a | Fix: the gates were built for the code generator's default target (xc7z020 at 10 ns), copied from the stream blocks' gates; the NCO targets the xczu48dr at 4 ns, as the calibration platform does. `rtl.py` now defaults to `NCO_PART` / `NCO_PERIOD_NS` (xczu48dr-ffvg1517-2-e, 4 ns), and both kernels' pysim clock to 250 MHz. Any csynth already run at 10 ns is to be rebuilt. |
| 2026-12-20 | 2 | **DONE.** On the lab machine (Ubuntu 24.04, system g++ 13.3.0): `pytest tests/dsp/nco/test_hls_core.py` -- 10 pass, none skipped, `wf_nco.h` compiled against Vitis 2025.1's own `ap_fixed` headers (`/tools/Xilinx/2025.1/Vitis/include`, found by `find_vitis_include_dir`), bit-exact with the model on the five configurations (sincos over the angle ramp, rotate 20 000 samples). No change to the core. |
| 2026-12-20 | 6a | Gates written to the new test rules (pulled from main the same day: gates never build, `xsi_prereqs` builds, `--dist loadgroup`): `tests/gates/nco/gates.py` (five configurations), a `<name>_build.py` each (found by `xsi_prereqs`, `--dry-run` lists all five), `tests/dsp/nco/test_xsi.py` (one gate each, `XDIST_PER_TEST`), `WANT_XSI_GATES` 421 -> 426. Checked here without Vitis: each build runs through `golden` (codegen, pysim, the golden check); the gates collect and skip for want of Vivado. Stage 2 recast: the core's twin is `test_hls_core.py` on Vitis's own headers; the bodies are checked at RTL. Not yet run: csynth, the RTL. |
| 2026-12-19 | - | Paused and merged to main; the lab machine is busy. Resume at Stage 2's csim. |
| 2026-12-19 | 2-4 | `hw.py`: the schemas (`NcoCmd` with `continue_phase` in `flags`, `NcoResp`, `NcoStatus`, `NcoCode` OK / TLAST_EARLY / BAD_N), `SinCos` (a free-running element stage: no messages, input-paced) and `Nco` (command-response; `source` 1 makes the tone, 0 the mixer, whose commands and data are two streams because they come from different sources). Both fatal codes stop input; BAD_N (n zero or not a multiple of `S`) writes no Resp. `src/wf_nco.h` (the core, templated on a configuration struct), `src/nco_sincos_task.h`, `src/nco_task.h` (`nco_task`, `nco_src_task`); `hls.py` writes the configuration struct (types, the atan and sine ROMs, the constants as exact literals, the lane IO through the generated array utils); `rtl.py`: `make`, `generate_for`, `NcoCodegenStep`, `build_dag` (codegen then the system steps, as `waveflow/streams/rtl.py`). One configuration a top for now (the struct's name is the class's). **Checked, no Vitis:** `tests/dsp/nco/test_hw.py` (27): every block against its golden by count and value at S 1 and 4, both implementations, both datapaths, the fatal cases with nothing after them, the calib workload with its held-out lengths, the generated top's task and template arguments. `test_hls_core.py` (10, skipped without ap headers; `WAVEFLOW_AP_TYPES` or Vitis): `wf_nco.h` compiled by g++ 13 against the open-source `ap_fixed` headers, bit-exact with the model on 5 configurations (sincos over a phase ramp, rotate 20 000 samples). All six generated tops (`sincos` / mixer / source, CORDIC and LUT, S 1 and 4) compile under g++ `-fsyntax-only`. Not yet run: the task bodies on stimulus (Vitis csim), csynth, RTL. |
| 2026-12-19 | 1 | `waveflow/dsp/nco/model.py`: `phase_acc`, `phase_to_angle`, `sincos` (`"cordic"`: rotation of `(1/K, 0)` by the residual in `[-1/8, 1/8)` turn after the nearest quadrant; `"lut"`: a quarter-wave sine table at cell centres, cos from the mirrored cell, then `s0 + 2πδ·c0`, `c0 − 2πδ·s0`), `cordic_rotate`, and the whole paths `tone` and `rotate` (both datapaths, `gain_comp`, `shift`, one quantization). All arithmetic through `fixputils` / `complexutils`; the CORDIC's `y·2^-i` is a point move then a truncation into the internal type (the twin of `fixed_utils::shift<-i>` assigned). `tests/dsp/nco/test_model.py`: 36 pass. **Measured on the model (no tool):** defaults (`wa` 18, Q1.15 out, rounded, saturated), every one of the 2^18 angles: CORDIC `n_iter` 16 within 1.52 steps (rms 0.50), the table (`lut_addr` 10, 2 guard bits) within 0.72 (rms 0.30). CORDIC max error against `n_iter` 8 / 10 / 12 / 14 / 16 / 18: 256 / 64 / 16.4 / 4.5 / 1.52 / 0.78 steps, i.e. `2^(16-n)` plus the roundings. Tone SFDR (no window: the error against the exact exponential), `wa` 12 / 14 / 18: CORDIC 72.5 / 84.1 / 108.2 dBc, the table 72.4 / 84.4 / 109.0 -- the phase truncation's `6.02·wa` in each case. Both mixer datapaths within 2 steps of float. One design change from the plan: the table needs `S` copies (both ports for sin and cos), not `S/2`. |
| 2026-12-19 | 0 | The user's answers: `S` = 1 and 4, `dphase` per command, no dither. A section added on the timing and resource harnesses and a resource model judged on held-out points (Stages 6b, 6c). The lab machine is busy for about 10 hours: Stages 1, 3 and 4 (pysim, no Vitis) go first. |
| 2026-12-19 | 0 | Revised with the user: independent port widths with derived lanes were tried and set aside; D7 stays `S` samples a cycle, each port's width derived, because the body stays a plain lane loop. Kept from that revision: an output format and shift on the rotating kernels (D9). |
| 2026-12-19 | 0 | Plan written with the user: a sincos core separate from rotation, CORDIC and LUT implementations, the mixer's two datapaths, separate kernels by interface. |
