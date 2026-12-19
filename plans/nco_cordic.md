# Plan: NCO and CORDIC -- a sincos core, a rotation core, and the kernels on them

**Status: PROPOSED 2026-12-19. Stage 0 (this plan) written with the user; nothing built.**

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
- **D7. Port widths are independent; the compute lanes `L` are derived.** Each port has its own word
  width and element format (`W_in`, `W_out`, and `W_data` for the mixer's data input). Each port's
  packing factor follows the word layout rule (`pf = W // elem_bits`, `lane_capacity<W>()`). The block
  computes `L` elements a loop iteration:
  - `L = min(pf over the ports)` by default, capped by an optional `lanes=` to spend less on unrolled
    copies;
  - `L` must divide every port's `pf`; otherwise the block refuses at build time and names the widths
    that work. That way no word ever straddles an iteration, so no gearbox is needed.
  - A port reads or writes a word every `pf_port / L` iterations, with a one-word buffer (a lane
    array) per port. `loop_optimization.md`'s two forms are the ends of this range: form A is
    `L = pf`, form B is `L = 1`.
  - The rate is `L` samples a cycle at II = 1. A port with more room than that simply runs part-empty;
    nothing stalls inside the block, and the slower port's neighbour sees ordinary backpressure.
  - Lane `k` of an iteration uses phase `φ + k·Δ`; the accumulator advances by `L·Δ` an iteration;
    the `k·Δ` offsets are computed once a command.
  - Following the lane loop in `docs/guide/vectorization/hls/loop_optimization.md`, words are
    unpacked through the generated `<elem>_array_utils`, never by hand.
  - The pattern is not NCO-specific: if it works, it belongs in the loop-optimization page as the
    general lane loop (Stage 5).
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
| `SinCos` | `s_in`: angles; `m_out`: (cos, sin) | `impl`, `W_in`, `W_out`, angle and output formats, `lanes` cap, `n_iter` | Interface 1. No state. Is it a plain stream block, like `StreamBroadcast`, or command-response (open question 5)? |
| `Nco(source=True)` | `s_cmd`; `m_out`: e^{jθ} samples + `Resp`; `m_status` | `impl`, `W_out`, `out_fmt`, `lanes` cap, `Wp`, `Wa` | A tone generator: `phase_acc` → `sincos`. |
| `Nco(source=False)` | the same, plus `s_data`: complex samples in, rotated out | as above, plus `W_data`, data format, `datapath`, `gain_comp`, `shift` | Interface 2, the mixer. Down-conversion is a negative `dphase`. |
| `CxMult` (Stage 7) | `s_a`, `s_b` → `m_out`, element-wise complex product | widths, formats, `out_fmt`, `shift`, `lanes` cap | So one tone can be shared: `Nco(source=True)` → `StreamBroadcast` → N × `CxMult`. Whether it is a library block or an example's pattern is open question 6. |
| `CordicVector` (Stage 8) | complex in → (magnitude, angle) out | `n_iter`, formats, `lanes` | `atan2` / magnitude, for phase detectors and AGC. |

`source=True` only drops `s_data`: the command schema, the accumulator and its tests are the same. That is
the same kind of change as `SsrFft`'s `direction="runtime"` adding a port. If the two forms turn out to
share little code, they split into two blocks (an exit, not the plan).

Timing is set by the design: one word a cycle, II = 1, and a latency of `n_iter` + a few cycles
(CORDIC) or a fixed handful (LUT). Each kernel states it as a timed phase, and the RTL checks it
(Stage 6).

## Where it lives

| what | where |
|---|---|
| core models | `waveflow/dsp/nco/model.py` (`phase_acc`, `sincos`, `cordic_rotate`, `cordic_vector`, the LUT tables) |
| schemas | `waveflow/dsp/nco/types.py` (`NcoCmd`, `NcoResp`, `NcoStatus`, sample words) |
| pysim kernels | `waveflow/dsp/nco/hw.py` (`SinCos`, `Nco`, later `CxMult`, `CordicVector`) |
| HLS | `waveflow/dsp/nco/src/wf_cordic.h`, `wf_sincos_lut.h`, `nco_tasks.h`; codegen in `waveflow/dsp/nco/hls.py` |
| calibration | `waveflow/dsp/nco/calib.py`, records on `xczu48dr_250mhz_vitis2025_1` |
| tests | `tests/dsp/nco/` (model, pysim, codegen; `-m vitis` csim / csynth; `-m xsi` gates) |
| guide | `docs/guide/dsp/nco/index.md` (the blocks), `cordic.md` (the theory: iterations, gain, error against width and iterations, LUT vs CORDIC); rows in `systems/library.md`, removed from *What no block covers* |
| skills | a line in `waveflow-rf` (the NCO beside the RFDC's hard mixer) and `waveflow-fixed-point` (the core functions), sources in `waveflow/skills/` and their two copies |

The layout mirrors `waveflow/dsp/ssr_fft/` (`model.py`, `hw.py`, `hls.py`, `calib.py`, `src/`).

## Stages

| stage | what | done when |
|---|---|---|
| 0 | this plan | accepted, open questions 1-4 answered |
| 1 | the core models: `phase_acc` (wrap, lanes, `continue_phase`), `cordic_rotate`, `sincos` (cordic and lut); tests against floating point: max error and SFDR against `n_iter`, `Wa` and the output width, as the theory predicts; quadrant edges (0, ±¼, ½ turn) exact | model tests pass; a table of error against parameters for the guide |
| 2 | the HLS twins `wf_cordic.h`, `wf_sincos_lut.h`, bit-exact against the models on random and edge vectors (csim, `-m vitis`) | csim matches the model on every vector, at Vitis 2025.1 |
| 3 | `SinCos`: pysim kernel, codegen, harness test that asserts counts | pysim and codegen tests pass |
| 4 | `Nco`, source and mixer, both datapaths, `gain_comp`: pysim, codegen; tests: a phase carried across commands, a tone's frequency exact to the bin, a rotated tone lands at DC, the fatal error on a bad `n` | pysim and codegen tests pass |
| 5 | guide pages, library rows, skill lines | the pages build into the `kb` index; `waveflow kb search "NCO mixer frequency offset"` finds them first |
| 6 | RTL: `-m xsi` gates for `SinCos` and `Nco` (both datapaths; `L` = 1 and 4; one point with `pf_in ≠ pf_out`), exact cycle counts; csynth resources on a grid (impl, widths, `n_iter`, lanes) filed on `xczu48dr_250mhz_vitis2025_1`; a 250 MHz routed probe as `streams/rfsoc_probe.py` does | gates pass at Vitis / Vivado 2025.1; records `EXACT` on the grid; timing met or the slowest path named |
| 7 | the shared tone: `CxMult`, and the pattern `Nco(source=True)` → `StreamBroadcast` → N × `CxMult`, priced against N mixers | pysim and RTL; the crossover N where sharing wins, by DSP and LUT |
| 8 | `cordic_vector` and `CordicVector` | as Stages 1-3 and 6 for it |
| 9 | a curated example (frequency-offset correction after the RFDC, or an RF-loop tone), written to `waveflow-example` | the user's call, as for `StreamDispatch` |

## Open questions

1. **Widths and lanes.** Which (`W_in`, `W_out`, formats, `L`) points matter first for the calibration
   grid, for example the RFDC's 128-bit words, a 64-bit internal stream, and `L` = 1, 2, 4, 8? `L` sets
   how many CORDIC pipelines run in parallel.
2. **Precision targets.** Which SFDR or phase error to aim at by default (e.g. 16-bit outputs, about
   90 dBc)? This fixes the defaults for `Wp` (32?), `Wa`, `n_iter`, and whether `gain_comp` defaults on.
3. **Is `dphase` per command or per sample?** Per sample (FM, Doppler or carrier tracking in a loop)
   would add a `s_dphase` stream to `Nco`. The plan assumes per command; a loop's update arrives as the
   next command with `continue_phase`.
4. **Dithering** of the truncated phase, to trade spurs for noise: is it wanted, or left out until a
   design asks?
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
| 2026-12-19 | 0 | Revised with the user: port widths independent, `L` derived (D7); an output format and shift on the rotating kernels (D9). |
| 2026-12-19 | 0 | Plan written with the user: a sincos core separate from rotation, CORDIC and LUT implementations, the mixer's two datapaths, separate kernels by interface. |
