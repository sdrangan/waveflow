---
title: Examples
parent: Waveflow
nav_order: 3
has_children: true
summary: "Designs built with Waveflow, each from a question to RTL: an emitter detector on shared hardware where queueing sets the delay, a channel estimator taken from a chat to calibrated RTL, a filter bank on one shared FFT, an FFT correlator, a channel sounder in a ray-traced street, and algorithms as programs on a programmable vector unit. The reference examples agents copy from, one per construct and one per library block, have their own section."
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
  <a class="wf-pic" href="os_filterbank/"><img src="os_filterbank/images/timeline.svg" alt="Timeline of the filter bank in calibrated pysim: three channels taking turns on one FFT, forward and inverse"></a>
  <div class="wf-body">
    <h3><a href="os_filterbank/">One FFT shared by every channel</a></h3>
    <p>A three-channel overlap-save filter bank on one FFT, used forward and then inverse for every block:
    an arbiter, a tag beside the FFT, credits on the loop, results routed back by channel.</p>
    <p class="wf-result">Bit-exact; one shared FFT costs about a quarter of the LUT of six fixed ones
    (Vivado 2025.1, routed); pysim within 0.93% of the RTL.</p>
    <p class="wf-links"><a href="os_filterbank/diagram.html">diagram</a> · <a href="os_filterbank/timeline.html">timeline</a></p>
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
  <a class="wf-pic" href="rt_sounder/"><img src="cards/rt_sounder.svg" alt="Block diagram: the host loads a transmit shot buffer that plays into the RF data converter's DAC, a ray-traced channel back into its ADC, a receive shot buffer that hands the host windows"></a>
  <div class="wf-body">
    <h3><a href="rt_sounder/">A channel sounder in a ray-traced street</a></h3>
    <p>A street canyon traced with NVIDIA Sionna RT, sounded through the RF data converter: a Zadoff-Chu
    sequence played from a transmit shot buffer, through the channel, captured into a receive shot buffer.</p>
    <p class="wf-result">Every traced tap within 30 dB of the strongest recovered at its own lag, within
    0.5 dB; only the declared loop latency passes (pysim).</p>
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
    <p class="wf-links"><a href="vecunit_cg/">CG</a> · <a href="vecunit_mf/">matched filter</a> · <a href="vecunit_cg/diagram.html">diagram</a> · <a href="vecunit_mf/timeline.html">timeline</a></p>
  </div>
</div>

</div>

## Reference examples

The smallest checked design for each construct, and a harness for each library block: what an agent
copies from. They have [their own section](../refexamples/index.md).
