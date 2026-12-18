---
title: Ideas
parent: Examples
nav_order: 7
summary: "Designs Waveflow suits that are not built yet, each one where the timing depends on the data -- shared units, queues, bursts, a variable amount of work -- so an untimed golden and a short RTL run cannot say whether it keeps up: a multi-user MIMO detector whose filters are computed on demand, an LDPC decoder that stops early, a radar detector with a variable number of targets, a triggered spectrum monitor, a packet receiver under bursty traffic, a beam tracker that searches only when it loses lock. Each with why its timing depends on the data and the blocks it would start from."
---

# Ideas

Designs Waveflow suits that are not built yet. Each one has timing that depends on the data: shared units,
queues, bursts, a variable amount of work. That is where an untimed golden and one short RTL run cannot say
whether a design keeps up, and where Waveflow's calibrated simulation of the whole design earns its place
([Motivation](../overview/motivation.md)). A design where every input takes the same path in the same time
does not need it.

To start one, open a coding agent on a folder of your own and ask it how you would build it in Waveflow;
[Get started](../gettingstarted/) shows that conversation on a channel estimator.

| idea | why its timing depends on the data | where it would start |
|---|---|---|
| **A multi-user MIMO detector with filters on demand**: the whitening or MMSE filter recomputed only when a user's channel changes | how many users need a new filter in a slot varies, and the solve competes with the detection for the same units; the filter's delay is the scheduler's delay | [`SystolicEngine`](../guide/dsp/systolic/systolic_engine.md) for the Gram matrix, CG on the [`VecUnit`](../guide/dsp/vecunit/index.md); in progress as [MU-MIMO whitening with CG](mimo_cg/index.md) |
| **An LDPC decoder that stops early** | a codeword takes as many iterations as its noise needs, so a pool of decoders sees a queue whose length depends on the SNR; the question is how many decoders hold the p99 latency | a pool of workers ([`StreamDispatch`](../guide/streams/dispatch.md), as in `examples/cg_pool`) |
| **A radar detector with a variable number of targets**: CFAR on a range-Doppler map, then angle estimation per detection | the front end runs at a fixed rate but the per-target work does not; a crowded scene backs up the angle stage | the library FFT ([`SsrFft`](../guide/dsp/ssr_fft/index.md)) for range and Doppler, a shared angle unit as in [the emitter detector](aoa_detect/index.md) |
| **A triggered spectrum monitor**: wideband FFTs, and a capture of the raw samples around each event | events arrive in bursts; each one asks for memory bandwidth to save its window while the FFTs keep running | [`SsrFft`](ssr_fft/index.md), the [RF capture buffer](rf_shot_rx/index.md), memory adaptors |
| **A packet receiver under bursty traffic**: detection, synchronization, then decoding of each packet found | packets come and go with the traffic; the decoder is busy only when there is a packet, and two close together queue | a correlator ([FFT correlator](fft_corr/index.md)), a shared decoder behind an arbiter ([one FFT shared by every channel](os_filterbank/index.md)) |
| **A beam tracker that searches only when it loses lock** | tracking is cheap and regular; a search is expensive and comes when the channel changes, so its cost depends on how the users move | a ray-traced workload ([the channel sounder](rt_sounder/index.md)), the matched filter as a [vector program](vecunit_mf/index.md) |

These are starting points, not specifications: the rates, sizes and the part decide the architecture, and
an agent asked about one will ask for them.
