---
title: "Wrapping vendor IP: the Vitis FFT"
parent: Reference examples
nav_order: 14
has_children: true
example_dir: examples/vitis_fft
summary: "Wrapping vendor IP, worked end to end: AMD's Vitis L1 SSR FFT as a Waveflow module -- four AXI-Stream lanes in, four out, the vendor's xf::dsp::fft::fft<> as the hardware body and a bit-exact Python model as the simulation, bit-exact at RTL on the RFSoC 4x2. Also a worked calibration of a black box (a phase-dependent latency, its mean and its spread on the platform) and a cautionary tale: the module passed every functional test while running at a tenth of the rate AMD states, and how that was found. For an FFT in a design, use the SSR FFT example."
---
# Wrapping vendor IP: the Vitis FFT

> **For an FFT in a design, use [Waveflow's FFT, at full rate](../ssr_fft/index.md):** the same bits on
> the same ports, 7.5 to 10 times this module's rate. This example is about putting a vendor block inside
> Waveflow, and measuring it.

`VitisFft` (`waveflow/vitis_l1/hw.py`) is AMD's Vitis L1 SSR FFT (`xf::dsp::fft::fft<>`) as an ordinary
Waveflow module: the vendor call as its HLS body, a bit-exact Python model as its simulation, a timing
model calibrated at RTL on the platform. [The Vitis FFT](../../guide/vitis_l1/fft/index.md) in the guide
describes it.

## Learning objectives

1. **Wrap a vendor HLS library block as a `FreeRunMod`**: the vendor call as the body
   ([`kernel_task()`](../../guide/vitis_l1/fft/synthesis.md)), a bit-exact Python model of its arithmetic
   as the simulation, an `R`-wide port group of four AXI-Stream lanes ([the testbench](test.md);
   `test_pysim_is_bit_exact_and_timed_from_the_platform`).
2. **Calibrate a black box whose latency depends on what the model cannot see** (the arrival phase): an
   exact interval, the mean delay, the spread stated as the error, a lookup per length that refuses an
   unmeasured `L` ([timing](timing.md#the-model-calibrated-on-the-platform);
   `test_vitis_fft_pysim_within_the_measured_spread`, `test_an_unmeasured_length_is_refused_not_extrapolated`).
3. **Check a vendor block against its stated rate at RTL**, not against csynth or a datasheet: this one
   passed bits, csynth and XSI at a tenth of AMD's stated rate ([how it was found](timing.md#how-this-was-found);
   `test_vitis_fft_rtl_back_to_back_cycles`).

## What it computes

A forward FFT of `L` complex samples, `R = 4` samples a cycle on four AXI-Stream lanes (sample `n` on lane
`n % R`), `NO_SCALING`, natural order.

| parameter | calibrated values |
|---|---|
| `L` | 16, 64, 256, 1024, 4096 |
| input | `ap_fixed<16, 2>` complex, packed into 32-bit words (real in the low half); `<12, 2>` at `L = 64` |
| twiddles | `ap_fixed<18, 2>` |
| output | `ap_fixed<W, I>` complex, `W = in_w + log2 L + 1` (21 at `L = 16`) |

## Driving it

```
StreamDriver x 4  ->  VitisFft (L, R = 4)  ->  StreamSink x 4
```

The testbench is a graph (`VitisFftTB`, `waveflow/vitis_l1/testbench.py`): the same object runs pysim
and, cut at the FFT by `VitisFftSystem` (`waveflow/vitis_l1/rtl.py`), is the system whose generated top
and harness drive the RTL, from the same burst bundles and against the same golden. There is no
hand-written C++: the body is `waveflow/build/vitis_fft_task.h`, the vendor headers stay in the Vitis
install, the `ap_ctrl_none` top comes from `composite_top_spec`
([including it in your design](../../guide/vitis_l1/fft/build.md)).

## Measured

On the platform `waveflow/calib/platforms/rfsoc4x2_bfm_250mhz` (`xczu48dr-ffvg1517-2-e`, 250 MHz):
resources are csynth estimates of the `vitis_fft_task`, the cycles from XSI. The records do not name a
tool version; the supported one is 2025.1, and `test_vitis_fft_platform_measurements_are_current`
rechecks the timing against the installed toolchain.

| L | frame interval (cycles) | isolated frame, mean (min - max) | DSP | BRAM_18K | LUT | FF |
|---|---|---|---|---|---|---|
| 16 | 41 | 39 (39 - 39) | 12 | 0 | 7,998 | 4,679 |
| 64 | 120 | 117.1 (105 - 123) | 24 | 0 | 13,044 | 8,469 |
| 256 | 480 | 454.8 (390 - 484) | 36 | 28 | 19,262 | 12,952 |
| 1024 | 2,556 | 2,177.7 (1,908 - 2,304) | 48 | 40 | 23,069 | 19,237 |
| 4096 | 10,240 | 9,932.9 (9,009 - 10,571) | 60 | 55 | 28,388 | 25,356 |

The calibrated pysim reproduces the mean processing span and the interval to 0.0 cycles at every length.

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/rfsoc4x2_bfm_250mhz/modules/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/rfsoc4x2_bfm_250mhz/modules) (`vitis_fft-*`).
<!-- records:end -->

## Estimating a configuration not measured

Do not: timing is a `LookupCalibModel`, exact where measured, and an unmeasured `L` or width is refused
with the command that calibrates it. A law `b0 + b1 L + b2 L log2 L` fitted on 16 to 256 predicts 1024
14% low (proc) and 20% low (ii), across an implementation change. Calibrate the configuration instead,
one command ([extending it](timing.md#what-is-calibrated-and-how-to-extend-it)):

```bash
python -m waveflow.calib.fixtures.vitis_fft --work <dir>
```

DSP alone follows a rule: 12 per stage boundary.

## Using it

```python
from waveflow.vitis_l1.hw import VitisFft

fft = VitisFft(name="fft", sim=sim, clk=clk, L=1024)
```

Its parameters: [the guide](../../guide/vitis_l1/fft/parameters.md).

## The pages

| page | answers |
|---|---|
| [The testbench](test.md) | the graph, the two scenarios, how the RTL is timed, the gates |
| [Timing](timing.md) | what the RTL measured, why the core runs at a tenth of its rate, why latency depends on arrival phase, the calibrated model and its error, what XSI costs against it |
| [Resources](resource.md) | what the core costs per length, and how resource records reach the platform |

## Run it

```bash
python -m examples.vitis_fft.vitis_fft                       # pysim: bit-exact + frame timing
python -m examples.vitis_fft.vitis_fft_build                 # generate, then csynth (needs Vitis)
pytest tests/examples/test_vitis_fft_xsi.py -m xsi           # the RTL gates (needs Vivado)
python -m waveflow.calib.fixtures.vitis_fft --work <dir>     # recalibrate the platform
python -m examples.vitis_fft.vitis_fft_figures               # redraw this example's figures
```
