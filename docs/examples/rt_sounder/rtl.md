---
title: The sounder at RTL
parent: A channel sounder in a ray-traced street
nav_order: 6
---

# RTL

Source mode goes to RTL; channel mode stays in pysim, because `RtChannel` is the air, not hardware.
The example synthesizes nothing of its own: the DUT is the [RF loopback](../rf_loopback/index.md)'s
`rf_pass_through`, its RTL built there, and its RTL is word-agnostic.

## The replay

`rt_sounder_xsi.py` lowers `RtSourceTB` to an XSI harness in this example's own `xsi/` workspace (build
output, regenerated, not committed):

- the source's twin is `RfFileSource`, replaying the bundle `RtSignalSource.render_bundle()` wrote;
- the converters are the `xsi_rfdc.h` models in I/Q mode;
- the DUT is the RF loopback's RTL, through a file list that points at it;
- the one authored file, the counters main `src/rt_sounder_src_counters.cpp`, is copied in
  (`test_source_mode_counters_main_names_real_harness_members`).

The lowering itself needs no toolchain (`test_source_mode_lowers_to_a_replay_harness`). The geometry is
the RF loopback's I/Q gate's, 128 MSa/s, 8 blocks of 256 samples, so that gate's recorded transient and
drops are this gate's expectations.

## Word for word

That pass-through reads a whole 64-word block before it writes one, so while the DAC paces its writes
the ADC's words have nowhere to go. At RTL it drops 169 of the 1024 words, in 9 gaps, and 6 data blocks
reach the sink, among 31 grid periods. The first survives whole; the rest are spliced across source
blocks at the gaps. So the gate checks every word: each one that reaches the sink is the matching word
of the quantized source, in order, and the words between are exactly the recorded gaps. The gate also
checks that the replayed bundle is pysim's, bit for bit
(`test_source_mode_replays_through_the_rtl_word_for_word`).

```bash
python -m examples.rf_loopback.rf_dut_build --through csynth   # the RF loopback's RTL, if absent
python -m pytest -m xsi -rs tests/examples/test_rt_sounder_xsi.py
```

The drops are the pass-through's, not the source's: they are structural to a design that buffers a
whole block before writing, and the RF loopback's own gate records the same accounting.
