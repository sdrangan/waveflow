---
title: Waveflow's FFT, at full rate
parent: Reference examples
nav_order: 11
has_children: true
example_dir: examples/ssr_fft
summary: "Waveflow's own SSR FFT (SsrFft): one RadixWord stream in and out -- four complex samples a beat -- a new frame every L/R cycles -- the rate the architecture is built for and 7.5 to 10 times AMD's Vitis L1 core as shipped -- bit-exact with that core. Built as free-running Waveflow modules: one hls::task per commutator, stage and buffer, the top generated from the module graph, the XSI testbench from the testbench graph. Measured at RTL on the RFSoC 4x2 from L = 16 to 4096: the interval, a latency that does not depend on arrival, the pysim against the RTL, and what the throughput costs in resources."
---
# Waveflow's FFT, at full rate

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside, hover for its resources.

A streaming FFT with four lanes should take a new frame every `L/R` cycles, forever: that is what
its commutators are for. AMD's Vitis L1 FFT, as shipped, takes 7.5 to 10 times longer
([why](../../guide/vitis_l1/fft/index.md#why-vitisfft-is-far-below-the-architectures-rate)).
`SsrFft` keeps that library's arithmetic -- so its output is bit-exact with it -- and rebuilds the
data movement in Waveflow, one free-running task per piece of hardware. This example is the
end-to-end run at RTL. [The SSR FFT](../../guide/dsp/ssr_fft/index.md) in the guide describes the
module.

## Learning objectives

What this adds to the examples before it, in the order the pages teach it:

1. Build a **streaming DSP block as a composite** of many free-running tasks -- here 7 to 20 of them,
   one per commutator, stage and buffer -- whose top is generated from the module graph, and whose pysim is
   one process per task.
2. Write a pipeline that runs at **one word per cycle without stopping**: no per-frame function to
   return from, frames visible only as a counter, and no blocking read at a loop head.
3. Keep the **bits single-sourced** across three backends: one Python model, a pysim that calls it per
   block, and C++ whose formats and tables are generated from the same geometry.
4. **Measure** a block at RTL -- interval, latency, isolated-frame latency, resources -- and compare it
   to the vendor core on the same platform.

## The design

```
StreamDriver  ->  SsrFft (L, R = 4)  ->  StreamSink        one RadixWord a beat each way
```

The golden is the [Vitis FFT example](../vitis_fft/index.md)'s, on the same input frames: the bits
are the vendor's. The ports are wider than 64 bits -- 128 in, 184 out at `L = 64` -- and travel
through the pysim, the scenario files and the XSI BFMs as 64-bit chunks
([wide words](../../guide/dsp/ssr_fft/interfaces.md#wide-words-end-to-end)). With
`SsrFft(lanes=True)` the testbench becomes `VitisFft`'s four drivers and four sinks instead, and the
scenario files are shared with it too.

| | |
|---|---|
| input | `ap_fixed<16, 2>` complex, four a beat: a 128-bit `RadixWord` (real in each lane's low half) |
| output | `ap_fixed<W, I>` complex, `W = 16 + log2 L + 1`, four a beat: derived from the model |
| gated length | `L = 64`, both reorders (`tests/dsp/ssr_fft/test_xsi.py`); measured `L = 16 .. 4096` |
| target | RFSoC 4x2, `xczu48dr-ffvg1517-2-e` at 250 MHz |

**There is no hand-written C++ in the example**, and none from a vendor: the task bodies are the
framework's (`waveflow/dsp/ssr_fft/src/`), the per-configuration header and task wrappers are
generated, the top comes from `composite_top_spec` on the module and the harness from the testbench
graph. `include/`, `gen/`, `xsi/` and `vectors/` are build output.

## Running it

```bash
python -m examples.ssr_fft.ssr_fft                       # pysim: bit-exact + frame timing
python -m examples.ssr_fft.ssr_fft_build                 # generate, then csynth (needs Vitis)
pytest tests/dsp/ssr_fft/test_xsi.py -m xsi              # the RTL gates (needs Vivado)
python -m examples.ssr_fft.ssr_fft_measure               # measure every length at RTL -> measured.json
python -m examples.ssr_fft.ssr_fft_figures               # redraw this example's figures
python -m examples.ssr_fft.ssr_fft_runtime --rtl         # untimed vs pysim vs RTL, per frame
```

What each of these costs per frame, against an untimed model and the RTL, is measured in
[Evaluation: the SSR FFT](../../evaluation/sim_speed/fft.md).

## The pages

- [The testbench](test.md) -- the graph, the scenarios, how the RTL is timed, the gates.
- [Timing](timing.md) -- the interval at every length, a latency that does not depend on arrival,
  and the pysim against the RTL.
- [Resources](resource.md) -- what the full rate costs, against the vendor core.
