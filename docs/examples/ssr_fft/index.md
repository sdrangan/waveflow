---
title: Waveflow's FFT, at full rate
parent: Reference examples
nav_order: 11
has_children: true
example_dir: examples/ssr_fft
summary: "Waveflow's own SSR FFT (SsrFft): one RadixWord stream in and out -- four complex samples a beat -- a new frame every L/R cycles -- the rate the architecture is built for and 7.5 to 10 times AMD's Vitis L1 core as shipped -- bit-exact with that core. Built as free-running Waveflow modules: one hls::task per commutator, stage and buffer, the top generated from the module graph, the XSI testbench from the testbench graph. Measured at RTL on the RFSoC 4x2 from L = 16 to 4096: the interval, a latency that does not depend on arrival, the pysim against the RTL, and what the throughput costs in resources."
---
# Waveflow's FFT, at full rate

`SsrFft` in its harness, measured at RTL from `L = 16` to `4096` on the RFSoC 4x2 (`xczu48dr`, 250 MHz,
Vitis 2025.1). [The SSR FFT](../../guide/dsp/ssr_fft/index.md) in the guide describes the module; this
page is how to drive it and what it costs.

## Learning objectives

1. **Configure and drive `SsrFft`** in a harness (`StreamDriver -> SsrFft -> StreamSink`), and check its
   output bit-exact against the vendor core's golden ([the testbench](test.md);
   `test_every_frame_out_and_bit_exact`, `test_example_pysim_is_bit_exact_at_the_measured_interval`).
2. **State its timing from `L` alone**: a frame every `L/R` cycles, and a gap of `g` cycles costing `g`;
   a latency that does not depend on arrival ([timing](timing.md);
   `test_frame_interval`, `test_buffered_interval_is_l_over_r_plus_the_gap`,
   `test_buffered_latency_does_not_depend_on_arrival`).
3. **Look up what a configuration costs** on the platform ledger, and measure one the ledger does not
   hold with one command ([resources](resource.md); `test_resource_table_is_the_measurements`).

## What it computes

A streaming FFT (or inverse) of `L` complex samples, `R = 4` samples a beat on one `RadixWord` stream in
and out, a new frame every `L/R` cycles. Its arithmetic is AMD's Vitis L1 FFT's, so the output is
bit-exact with it; the data movement is Waveflow's, one free-running task per commutator, stage and
buffer (7 to 20 tasks), 7.5 to 10 times the vendor core's rate
([why](../../guide/vitis_l1/fft/index.md#why-vitisfft-is-far-below-the-architectures-rate)).

| parameter | values | default |
|---|---|---|
| `L` | `4^S`, `S >= 2`; measured 16, 64, 256, 1024, 4096 | 64 |
| `inverse` | forward or inverse | forward |
| `direction` | `"fixed"`, or `"runtime"` (chosen per frame) | `"fixed"` |
| `reorder` | `"pingpong"` (`L/R` interval) or `"sob"` (`L/R + 5`) | `"sob"` |
| `lanes` | one `RadixWord` port, or four lane ports (`VitisFft`'s interface) | one port |
| `in_w`, `in_i` | input `ap_fixed<in_w, in_i>`; the output grows to `ap_fixed<W, I>`, `W = in_w + log2 L + 1` | 16, 2 |

All parameters are in [the guide's parameter table](../../guide/dsp/ssr_fft/parameters.md).

## Driving it

The harness is `SsrFftTB` (`waveflow.dsp.ssr_fft.testbench`), drawn as the
[block diagram](diagram.html):

```
StreamDriver  ->  SsrFft (L, R = 4)  ->  StreamSink        one RadixWord a beat each way
```

The golden is the [Vitis FFT example](../vitis_fft/index.md)'s, on the same input frames. Ports wider
than 64 bits (128 in, 184 out at `L = 64`) travel through pysim, the scenario files and the XSI BFMs as
64-bit chunks ([wide words](../../guide/dsp/ssr_fft/interfaces.md#wide-words-end-to-end)). There is no
hand-written C++: the task bodies are the framework's (`waveflow/dsp/ssr_fft/src/`), the configuration
header and task wrappers are generated, the top comes from the module graph and the harness from the
testbench graph.

## Measured

Vitis HLS / xsim 2025.1, `xczu48dr-ffvg1517-2-e` at 250 MHz, forward, ping-pong reorder; csynth
estimates, the cycles from XSI (`examples/ssr_fft/measured.json`):

| L | interval (cycles) | first frame (cycles) | DSP | BRAM_18K | LUT | FF | `VitisFft` interval |
|---|---|---|---|---|---|---|---|
| 16 | 4 | 37 | 12 | 5 | 5,414 | 3,016 | 41 |
| 64 | 16 | 113 | 24 | 6 | 9,837 | 5,601 | 120 |
| 256 | 64 | 397 | 36 | 34 | 14,225 | 10,633 | 480 |
| 1024 | 256 | 1,497 | 48 | 54 | 22,519 | 26,203 | 2,556 |
| 4096 | 1,024 | 5,861 | 60 | 154 | 43,444 | 76,740 | 10,240 |

The records are on the packaged platform
(`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/ssr_fft-*`), with the inverse, the
runtime direction, the SOB reorder and the lanes boundary at some lengths
([the records](../../guide/dsp/ssr_fft/calibration.md)).

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules) (`ssr_fft-*`).
<!-- records:end -->

## Estimating a configuration not measured

- **DSP** is exact: `12 (S - 1)` for `S = log4 L` radix-4 stages, one twiddle rotation a lane a stage boundary.
- **The interval** is `L/R`, plus 5 with `reorder="sob"`; a gap of `g` cycles between frames adds `g`.
- **BRAM and FF** grow with the commutators' buffers and the two-frame reorder buffer; between measured
  lengths, read the table, do not extrapolate past `L = 4096`.
- **Latency and resources of another configuration** are one command:
  `python -m examples.ssr_fft.ssr_fft_calibrate --length 2048 [--inverse] [--direction runtime]`, which
  files a record on the platform. Built with `platform_dir=` and no record, `SsrFft` refuses
  (`LookupError`) and names that command ([measuring your own](../../guide/dsp/ssr_fft/calibration.md#measuring-your-own)).

## Using it

```python
from waveflow.dsp.ssr_fft.hw import SsrFft

fft = SsrFft(name="fft", sim=sim, clk=clk, L=1024, reorder="pingpong")
```

As a block in your own design, see [the FFT correlator](../fft_corr/index.md) (two forward and an inverse)
and [Building the FFT](../../guide/dsp/ssr_fft/build.md) (its sources in your own top).

## The pages

| page | answers |
|---|---|
| [The testbench](test.md) | the graph, the scenarios, how the RTL is timed, the gates |
| [Timing](timing.md) | the interval at every length, a latency that does not depend on arrival, pysim against the RTL |
| [Resources](resource.md) | what the full rate costs, against the vendor core |

## Run it

```bash
python -m examples.ssr_fft.ssr_fft                       # pysim: bit-exact + frame timing
python -m examples.ssr_fft.ssr_fft_build                 # generate, then csynth (needs Vitis)
pytest tests/dsp/ssr_fft/test_xsi.py -m xsi              # the RTL gates (needs Vivado)
python -m examples.ssr_fft.ssr_fft_measure               # measure every length at RTL -> measured.json
python -m examples.ssr_fft.ssr_fft_figures               # redraw this example's figures
python -m examples.ssr_fft.ssr_fft_runtime --rtl         # untimed vs pysim vs RTL, per frame
```

What each costs per frame, against an untimed model and the RTL, is in
[Evaluation: the SSR FFT](../../evaluation/sim_speed/fft.md).
