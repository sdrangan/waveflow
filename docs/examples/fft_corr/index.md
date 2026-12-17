---
title: An FFT correlator from library FFTs
parent: Examples
nav_order: 14.5
has_children: true
example_dir: examples/fft_corr
summary: "The library FFT used as a block in your own design: a circular cross-correlation z = IFFT(FFT(x) conj(FFT(y))) at L = 1024, built from three SsrFft instances -- two identical forward FFTs and an inverse -- and three small stages of its own: rx splits a 256-bit input word into x and y, mult multiplies one spectrum by the other's conjugate at full precision and quantizes once, tx frames the answer. Command-response with command and data in-band; the FFTs frame by count, so rx sends tx one tag a frame beside the datapath; errors are fatal (n = 0, a burst that ends early). The two identical FFTs need nothing from the designer: the build gives the second its own copy of the generated functions, so each keeps its own state, and each FFT is one call in the generated top. The multiply is a free-running stage that joins two streams; every stage streams frames back to back, since an idle cycle between frames is a cycle lost in every FFT behind it. Bit-exact end to end against the FFT's own model, close to the float correlation, each stage alone and the whole in pysim and at RTL, with the activity of a run at RTL. pysim's timing is calibrated, not fitted to the whole: each stage's timed phases are fitted alone in its own harness at RTL, the FFTs' latencies come from the platform, and the correlator built from them lands within 0.14% of its RTL."
---

# An FFT correlator from library FFTs

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside, hover for its resources.

The circular cross-correlation of two frames `x`, `y` of `L = 1024` complex samples, by FFT:

$$
z = \mathrm{IFFT}\big(\mathrm{FFT}(x) \cdot \overline{\mathrm{FFT}(y)}\big), \qquad
z[k] = \sum_n x[n+k]\,\overline{y[n]} .
$$

A lagged copy, `y[n] = x[n - d]`, makes `|z|` peak at `k = -d`, index `L - d`. That is how a receiver
finds a known preamble's delay.

The example is about one thing: **using [Waveflow's FFT](../ssr_fft/index.md) as a block in a design of
your own.** Three `SsrFft` instances do the transforms: two forward FFTs of one configuration, and an
inverse. Three small stages written for the example do the rest: `rx` splits the input into `x` and `y`,
`mult` multiplies one spectrum by the other's conjugate, and `tx` frames the answer.

## Learning Objectives

Only what this example adds to the [shared FFT](../os_filterbank/index.md) and
[the FFT itself](../ssr_fft/index.md), in the order the pages teach it:

1. Put **library `SsrFft`s in your own composite**: children, links at the FFT's edge widths, two FFTs of
   one configuration, and an inverse.
2. **Carry the command beside a datapath** that frames by count: a tag a frame, written after the frame so
   it can report the frame's error.
3. **Scale a product into the next block's format** without wrapping: products at full precision, then
   one quantization with the binary point moved, chosen before the golden is written.
4. Write a **free-running stage that joins two streams**, a word from each when both have one, through
   the generated lane routines.
5. Keep every stage **streaming frames back to back** -- an idle cycle between frames is a cycle lost in
   the FFT behind it, no more -- and read the gaps off the activity of a run at RTL.
6. **Time pysim by calibration, each stage alone**: declare a stage's timed phases, fit them in its own
   harness at RTL, and check that the composite assembled from those records matches its own RTL.

## The pages

- [The architecture](architecture.md) -- the tasks and channels, the composite in Python, two identical
  FFTs, the command beside the datapath and the two errors.
- [Precision](precision.md) -- the formats, the scale and why the multiply is at full precision; how close
  the result is to the floating-point correlation.
- [The Python model](model.md) -- the schemas, the golden, each stage in pysim, the scenarios.
- [The multiply](mult.md) -- the one HLS body with something new: a free-running stage that waits on two
  streams, and the generated lane routines it reads and writes with.
- [Timing](timing.md) -- streaming frames back to back, the activity of a run at RTL, and the numbers.
- [The timing model](calibration.md) -- each stage's timed phases fitted alone at RTL, then composed:
  pysim within 0.14% of the RTL.

## Running it

```bash
python -m pytest tests/examples/test_fft_corr.py -m "not xsi"     # pysim: each stage alone, then the whole
python -m examples.fft_corr.fft_corr_build --through compare     # codegen, csynth, RTL, compared to pysim
python -m pytest tests/examples/test_fft_corr.py -m xsi           # the RTL gates, five scenarios
python -m examples.fft_corr.fft_corr_build --through mult_calib_phases   # a stage's timing, fitted alone
python -m examples.fft_corr.fidelity                              # pysim's cycles against the RTL's
```

## Where next

- [One FFT shared by every channel](../os_filterbank/index.md): one FFT shared by several channels,
  forward and inverse, with an arbiter, tags and credits.
- [Waveflow's FFT, at full rate](../ssr_fft/index.md): the FFT itself, its stages and formats.
- [Building the FFT](../../guide/dsp/ssr_fft/build.md): its sources, in your own top.
