---
title: Examples
parent: Waveflow
nav_order: 3
has_children: true
summary: "Designs built with Waveflow, each from a question to RTL: an emitter detector on shared hardware where queueing sets the delay, a channel estimator taken from a chat to calibrated RTL, a filter bank on one shared FFT, an FFT correlator, a channel sounder in a ray-traced street, and algorithms as programs on a programmable vector unit. Then the reference examples agents copy from: one per construct (a kernel, a pipeline, memory, a bus, credits, the RF converter) and one per library block, each checked at RTL."
---

# Examples

Designs built with Waveflow, each taken from a question to RTL and checked against it. Each card says
what the design is and what it found; the picture opens the design. For designs not built yet that
Waveflow suits, see [Ideas](ideas.md).

<div class="wf-gallery">

<div class="wf-card">
  <a class="wf-pic" href="aoa_detect/"><img src="aoa_detect/images/arch_overview.svg" alt="The emitter detector: a capture writes a ring of samples, a controller dispatches jobs to pools of systolic and vector units"></a>
  <div class="wf-body">
    <h3><a href="aoa_detect/">Emitter detection and angle of arrival</a></h3>
    <p>C channels watched for emitters that come and go, every channel's jobs on shared units, so the
    detection delay depends on queueing. A three-sector site traced with Sionna RT.</p>
    <p class="wf-result">At equal memory, a pool of buffers keeps the block error at 1.5% where a ring
    reaches 10%; pysim gives the RTL's answers at a 250th of the cost per design.</p>
    <p class="wf-links"><a href="aoa_detect/diagram.html">diagram</a></p>
  </div>
</div>

<div class="wf-card">
  <a class="wf-pic" href="chest_kr/"><img src="chest_kr/sndr_loss.png" alt="SNDR loss against SNR for four channel estimators in two ray-traced scenes"></a>
  <div class="wf-body">
    <h3><a href="chest_kr/">A channel estimator, from a chat to RTL</a></h3>
    <p>An OFDM channel estimator for 5G NR uplink pilots, built a step at a time with an agent: a brief,
    ray-traced channels, a golden, a timed model, the RTL. The <a href="../gettingstarted/">Get started</a> design.</p>
    <p class="wf-result">The metric changed the algorithm (0.13-0.30 dB of loss against 0.4-2.3 dB);
    pysim within 3 cycles of the RTL over a slot (Vitis 2025.1).</p>
    <p class="wf-links"><a href="chest_kr/diagram.html">diagram</a> · <a href="chest_kr/timeline.html">timeline</a></p>
  </div>
</div>

<div class="wf-card">
  <a class="wf-pic" href="os_filterbank/"><img src="cards/os_filterbank.svg" alt="Block diagram: three channel fronts, an arbiter, one FFT, a post stage and demuxes routing results back"></a>
  <div class="wf-body">
    <h3><a href="os_filterbank/">One FFT shared by every channel</a></h3>
    <p>A three-channel overlap-save filter bank on one FFT, used forward and then inverse for every block:
    an arbiter, a tag beside the FFT, credits on the loop, results routed back by channel.</p>
    <p class="wf-result">Bit-exact end to end and within 0.5% of <code>np.convolve</code>, pysim and RTL
    recordings equal; without the credit it deadlocks and the run still returns.</p>
    <p class="wf-links"><a href="os_filterbank/diagram.html">diagram</a></p>
  </div>
</div>

<div class="wf-card">
  <a class="wf-pic" href="fft_corr/"><img src="fft_corr/images/activity.svg" alt="Activity of the correlator at RTL: input, the two forward FFTs, the inverse and the output, channel by channel over time"></a>
  <div class="wf-body">
    <h3><a href="fft_corr/">An FFT correlator from library FFTs</a></h3>
    <p>A circular cross-correlation at L = 1024 from three library FFTs, two forward and an inverse, and
    three small stages of its own.</p>
    <p class="wf-result">Bit-exact against the FFT's model; pysim, calibrated stage by stage and never on
    the whole, lands within 0.14% of the RTL.</p>
    <p class="wf-links"><a href="fft_corr/diagram.html">diagram</a></p>
  </div>
</div>

<div class="wf-card">
  <a class="wf-pic" href="rt_sounder/"><img src="cards/rt_sounder.svg" alt="Block diagram: a driver into the RF data converter's DAC, a ray-traced channel back into its ADC, a sink"></a>
  <div class="wf-body">
    <h3><a href="rt_sounder/">A channel sounder in a ray-traced street</a></h3>
    <p>A street canyon traced with NVIDIA Sionna RT, sounded through the RF data converter: a Zadoff-Chu
    sequence out of the DAC, through the channel, back into the ADC.</p>
    <p class="wf-result">Every traced tap within 30 dB of the strongest recovered at its own lag, within
    0.5 dB; the rendered signal replays through RTL word for word.</p>
    <p class="wf-links"><a href="rt_sounder/diagram.html">diagram</a></p>
  </div>
</div>

<div class="wf-card">
  <a class="wf-pic" href="vecunit_cg/"><img src="cards/vecunit_cg.svg" alt="Block diagram of the vector unit: load, execute and store tasks on queues"></a>
  <div class="wf-body">
    <h3><a href="vecunit_cg/">Algorithms as vector programs</a></h3>
    <p>Conjugate gradient and a multi-antenna matched filter as programs for Waveflow's programmable
    vector unit, against dedicated hardware.</p>
    <p class="wf-result">CG: a steady 8×32 solve in 3,447 cycles against the dedicated kernel's 3,581,
    at about four times its LUTs. The matched filter: 1.27× its input floor (Vitis 2025.1).</p>
    <p class="wf-links"><a href="vecunit_cg/">CG</a> · <a href="vecunit_mf/">matched filter</a> · <a href="vecunit_cg/diagram.html">diagram</a></p>
  </div>
</div>

</div>

## Reference examples

The smallest checked design for each construct, and a harness for each library block. They are what an
agent copies from: each one is listed with its patterns, the Waveflow names it shows and the tests that
check it in [`examples/catalog.yaml`](https://github.com/sdrangan/waveflow/blob/main/examples/catalog.yaml),
and `waveflow kb --text examples` finds them.

**Patterns** -- how to write your own kernel or device:

- [Free-running polynomial](stream_kernel/index.md) -- one kernel on streams, the command-response
  protocol, its HLS body, harness and system flow; [on a bus](stream_kernel_mm/index.md), behind
  memory-mapped queues with a software host.
- [Block equalizer](block_eq/index.md) -- a composite: stages at different rates, a `StreamBroadcast`,
  each stage in its own harness.
- [Composite kernel interleaver](interleaver/index.md) -- blocks of BRAM between stages, and a stage's
  own timing model fitted.
- [Block FIR with state](firblock/index.md) -- state across firings, fixed point, two bodies for one
  specification.
- [A memory reached three ways](bram_access/index.md) -- hand-written Verilog joined by a wrapper, a
  dual-port BRAM shared by two tasks.
- [A memory-mapped FIR](mm_fir/index.md) -- a register bank and queues, a config ordered against its data.
- [Two kernels on a bus](markov/index.md) -- a credit stream across the crossbar, several bus masters.
- Without a page yet (stage 5 of `plans/examples_restructure.md`): `examples/state_toy` (state that
  survives at RTL), `examples/bram_ring` (a BRAM window's port B), `examples/ring_stub` (the smallest
  feedback cycle with credits), `examples/rf_blk_delay` (the default RF pattern: a sample buffer at each
  end).
- [The host-launched polynomial](stream_inband/index.md) -- the legacy path (`ap_start`, a register
  map, a sequential testbench, csim and cosim), kept as the one example of it. New designs use the
  free-running polynomial.

**Blocks** -- a block in a harness: how to drive it and what it costs:

- [Waveflow's FFT, at full rate](ssr_fft/index.md) (`SsrFft`),
  [a systolic matrix multiply, measured](systolic/index.md) (`SystolicEngine`),
  [toy vector programs](vecunit/index.md) (`VecUnit`),
  [the Vitis FFT](vitis_fft/index.md) (vendor IP wrapped),
  [free-running memory copy](memcpy/index.md) (`MemRStream` / `MemWStream`),
  [what a crossbar costs](xbar_profile/index.md) (the AXI crossbar),
  [playing a stored waveform](rf_shot_tx/index.md), [capturing without losing anything](rf_shot_rx/index.md)
  and [measuring a delay with an address](rf_shot_loopback/index.md) (the RF shot buffers),
  [a micro-scheduler on a CPU](cpu_sched/index.md) (`Processor`); `examples/cg_pool`
  (`StreamDispatch`, no page yet).
- A template to copy and change rather than import: [vector multiply resource modeling](vecmult/index.md),
  a sweep and a resource model fitted from it.
