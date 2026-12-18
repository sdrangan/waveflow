---
title: An FFT correlator from library FFTs
parent: Examples
nav_order: 4
has_children: true
example_dir: examples/fft_corr
summary: "The library FFT used as a block in your own design: a circular cross-correlation z = IFFT(FFT(x) conj(FFT(y))) at L = 1024, the way a receiver finds a known preamble's delay, built from three SsrFft instances -- two identical forward FFTs and an inverse -- and three small stages of its own: rx splits a 256-bit input word into x and y, mult multiplies one spectrum by the other's conjugate at full precision and quantizes once, tx frames the answer. Command-response with command and data in-band; the FFTs frame by count, so rx sends tx one tag a frame beside the datapath; errors are fatal (n = 0, a burst that ends early). Every stage streams frames back to back: a correlation every 256 cycles within a command, one every 264 between one-frame commands. Bit-exact against the FFT's own model and within 1% of the float correlation; 176 DSP and 162 BRAM_18K, closing 4 ns (Vitis 2025.1, xczu48dr); RTL equal to pysim word for word; pysim, each stage calibrated alone in its own harness and never on the whole, within 0.14% of the RTL."
---

# An FFT correlator from library FFTs

A receiver finds a known preamble in what it hears by correlating the two: the correlation peaks at the
preamble's delay. For long frames the correlation is computed by FFT,

$$
z = \mathrm{IFFT}\big(\mathrm{FFT}(x) \cdot \overline{\mathrm{FFT}(y)}\big), \qquad
z[k] = \sum_n x[n+k]\,\overline{y[n]} ,
$$

here at `L = 1024` complex samples, a correlation every 256 cycles at 250 MHz.

**Why it is worth reading.** Most designs that need an FFT need it as one block among others. This
example is that case: three of [Waveflow's FFTs](../ssr_fft/index.md) -- two forward of one
configuration and an inverse -- with three small stages written around them. For a **user** it is the
shortest path from "I need an FFT in my datapath" to a design that is bit-exact, closes timing and runs
at the FFT's full rate. For an **agent** it is the reference for composing library blocks with stages of
one's own: how the links meet the FFT's edges, how a command travels beside a datapath that knows nothing
of commands, how a product is scaled into the next block's format, and how the composite's timing is
built from its parts rather than fitted to the whole.

The correlator's timing **does not depend on the data**: every frame takes the same path in the same
time. What changes the timing is the commands -- how many frames each carries, and an error that stops
the run -- and those are what its scenarios vary.

## What you will learn

1. **Compose library `SsrFft`s with stages of your own**, two of one configuration and an inverse, links
   at the FFT's edge widths, and the build giving the second FFT its own state
   ([architecture](architecture.md#two-identical-ffts); `test_the_two_forward_ffts_are_two_copies`).
2. **Carry a command beside a datapath that frames by count**: a tag a frame, written after the frame so
   it can report the frame's error, and both errors fatal
   ([interfaces](interfaces.md#the-command-beside-the-datapath); `test_the_correlator_matches_the_golden`).
3. **Scale a product into the next block's format without wrapping**: products at full precision, the
   binary point moved, one saturating quantization -- bit-exact with the golden and within 1% of the
   float correlation ([golden](golden.md#the-scale); `test_the_chain_is_the_correlation`).
4. **Keep every stage streaming frames back to back**, and read the gaps off the activity of a run at RTL
   ([RTL](rtl.md#frames-back-to-back); `test_rtl_streamed_commands_keep_the_frame_rate`).
5. **Time pysim by calibrating each stage alone** in its own harness, so the composite's match with its
   RTL is a test and not a fit ([calibration](calibration.md);
   `test_pysim_timing_is_within_tolerance_of_the_rtl`).

## Results

| metric | value | part, clock | tool |
|---|---|---|---|
| error against the float correlation, relative to the peak | under 0.1% (a lagged copy), under 1% (noise) | | numpy |
| throughput | a correlation every 256 cycles within a command; every 264 between one-frame commands | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| latency, first word in to first `z` out | 2,494 cycles (10 µs) | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| resources | 176 DSP, 162 BRAM_18K, 84,540 FF, 71,118 LUT | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 |
| timing | +0.02 ns slack at 4 ns | xczu48dr | csynth, Vitis HLS 2025.1 |
| RTL against pysim | word for word on five scenarios; calibrated pysim within 0.14% | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |

Every number with its source is on [Results](results.md).

## The design

![Activity through the correlator, the test scenario at RTL](images/activity.svg)

Six tasks. `rx` splits each 256-bit input word into a word of `x` and a word of `y` and feeds the two
forward FFTs in lockstep; `mult` multiplies each bin of one spectrum by the other's conjugate; the inverse
FFT turns the product back into `z`; `tx` frames the answer with a `Resp` and a `Status`. Beside the
datapath, `rx` sends `tx` one tag a frame. The figure is a run at RTL, a lane per channel: the two
forward spectra move on the same cycles, and `z` comes out two FFT latencies after the input. The
[block diagram](diagram.html) is drawn from `FftCorr`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | the correlation by FFT, why a lagged copy peaks at its lag, the parameters |
| [Workload](workload.md) | the five scenarios, what each exercises, the error cases |
| [Golden](golden.md) | the formats, the scale and why the multiply is at full precision, how close to the float correlation |
| [Architecture](architecture.md) | the tasks and channels, the composite in Python, two identical FFTs |
| [Interfaces](interfaces.md) | the messages on each port, the command beside the datapath, the two errors |
| [pysim](pysim.md) | each stage in its harness, then the whole |
| [RTL](rtl.md) | the multiply's HLS body, frames back to back, a run's activity, the tag link's depth, closing 4 ns |
| [Calibration](calibration.md) | each stage's timed phases fitted alone at RTL, then composed: within 0.14% |
| [Results](results.md) | every number with its part, clock and tool version; what is open |
| [History](history.md) | the FFT's earlier delay-line commutators, and the calibrations tried before this one |

## Run it

```bash
python -m pytest tests/examples/test_fft_corr.py -m "not xsi"     # pysim: each stage alone, then the whole
```

With Vitis HLS and Vivado 2025.1:

```bash
python -m examples.fft_corr.fft_corr_build --through compare            # codegen, csynth, RTL, compared to pysim
python -m pytest tests/examples/test_fft_corr.py -m xsi                 # the RTL gates, five scenarios
python -m examples.fft_corr.fft_corr_build --through mult_calib_phases  # a stage's timing, fitted alone
python -m examples.fft_corr.fidelity                                    # pysim's cycles against the RTL's
```

## Where next

- [One FFT shared by every channel](../os_filterbank/index.md): one FFT shared by several channels,
  forward and inverse, with an arbiter, tags and credits.
- [Waveflow's FFT, at full rate](../ssr_fft/index.md): the FFT itself, its stages and formats.
- [Building the FFT](../../guide/dsp/ssr_fft/build.md): its sources, in your own top.
