---
title: One FFT shared by every channel
parent: Examples
nav_order: 3
has_children: true
example_dir: examples/os_filterbank
summary: "The shared-kernel showcase: a three-channel overlap-save filter bank on ONE SsrFft, used forward and then inverse for every block of every channel. A StreamArbiter merges the channels' new blocks with the feedback frames (priority to the feedback); the arbiter's index sets the FFT's direction per frame; a tag beside the FFT says whose each frame is; each channel's filter is loaded once into a slot; per-channel credits bound the loop so the stage after the FFT never blocks; StreamDemuxes route each answer, status and credit back to its channel. Bit-exact end to end against the FFT's own model and within 0.5% of np.convolve; the channels answer out of order, and each channel's recordings at RTL equal pysim's; without the credit it deadlocks and the run still returns. Vitis 2025.1, xczu48dr at 250 MHz: 40 DSP, 12,424 LUT routed, WNS +0.904 ns; one shared FFT and its overhead against six fixed FFTs is about a quarter of the LUT and a sixth of the DSP. pysim, each stage calibrated alone, within 0.93% of the RTL."
---

# One FFT shared by every channel

An FFT is the most expensive block in most signal-processing designs, and most designs have several
streams that need one. This example shares **one** FFT among three channels, and uses it twice per
block, forward and inverse: a three-channel **overlap-save filter bank**, each channel with its own FIR
filter.

**Why it is worth reading.** Sharing a unit turns a pipeline into a loop, and a loop brings the problems
a pipeline never has: whose frame is this, which direction does the FFT run, what stops the loop from
filling and deadlocking, and how can a run whose channels finish in a timing-dependent order be checked
word for word. For a **user** it shows what sharing saves: one FFT and its sharing logic cost about a
quarter of the LUT and a sixth of the DSP of the six fixed FFTs the bank would otherwise need. For an
**agent** it is the reference for [sharing a kernel](../../guide/systems/shared_kernels.md): it uses each
part of that pattern once -- an arbiter, a direction per frame, a tag beside the unit, resident data in
slots, credits on the loop, demuxes back to the clients.

**Its timing depends on the traffic.** The arbiter interleaves the channels as their blocks arrive, and
feedback frames take priority over new blocks, so when a channel is answered depends on what the other
channels are doing. The scenarios vary the job lengths per channel so the channels finish out of order.

## What you will learn

1. **Share one unit around a loop without deadlock**: credits bound what is in the loop, every link in
   the loop holds what those credits allow, and feedback goes first -- and a deadlock witness proves the
   credits are what holds it ([architecture](architecture.md#why-it-cannot-deadlock);
   `test_without_the_credit_the_loop_deadlocks_and_the_run_still_returns`).
2. **Run one FFT in both directions, a frame at a time**, the arbiter's index setting the direction and a
   tag beside the FFT saying whose frame it is ([interfaces](interfaces.md#the-tag-beside-the-fft);
   `test_the_bank_matches_the_golden`).
3. **Check a design whose outputs arrive in a timing-dependent order** word for word: give each client its
   own output port through the demuxes, so every port's recording is the same in pysim and at RTL
   ([RTL](rtl.md#rtl-against-pysim); `test_rtl_recordings_match_pysim`).
4. **Find what binds a shared unit** from a run: the FFT is busy under half the time, and `post`, not the
   FFT, sets the rate ([RTL](rtl.md#what-binds-the-loop); `test_rtl_timing_is_exact`).

## Results

| metric | value | part, clock | tool |
|---|---|---|---|
| error against `np.convolve`, relative to the output's peak | under 0.35% every job (gated at 0.5%) | | numpy |
| answers | bit-exact with the golden; each channel's recordings at RTL equal pysim's | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| last status per channel, `test` / `long` | 827 / 1081 / 893 and 2315 / 2337 / 2381 cycles | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| FFT busy, `test` / `long` | 38% / 48% | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| resources, routed | 12,424 LUT (2,297 LUTRAM), 15,553 FF, 40 DSP, no BRAM | xczu48dr, 4 ns | Vivado 2025.1, out of context |
| timing, routed | WNS +0.904 ns at 4 ns | xczu48dr | Vivado 2025.1 |
| sharing, against six fixed FFTs | 9,343 LUT, 12,236 FF, 24 DSP against about 37,200 LUT, 47,700 FF, 144 DSP | xczu48dr, 4 ns | Vivado 2025.1 |
| calibrated pysim against RTL, last status | within 0.93% (`test`), 0.04% (`long`) | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |

Every number with its source is on [Results](results.md).

## The design

![The bank in pysim on the test scenario: channels in, the FFT's input and output, the feedback, the answers and statuses](images/timeline.svg)

Each channel's `front` sends a block with a credit; a `StreamArbiter` merges the three channels with the
feedback frames, feedback first; `pre` sets the FFT's direction from the arbiter's index; `post`
multiplies a forward frame by the channel's filter and sends it back round the loop, or answers an
inverse frame; three `StreamDemux`es return each answer, status and credit to its channel. The figure is
a pysim run of the `test` scenario: every block goes through the FFT twice, the second time as a feedback
frame ([the interactive timeline](timeline.html)). The [block diagram](diagram.html) is drawn from
`OsFilterBank`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | overlap-save on an FFT, the parameters, the assumptions |
| [Workload](workload.md) | the jobs per channel in each scenario, the signals and the filters |
| [Golden](golden.md) | the formats, the filter's scale, the bit-exact golden, how close to `np.convolve` |
| [Architecture](architecture.md) | the stages, the loop, why it cannot deadlock |
| [Interfaces](interfaces.md) | the messages on each port, the tag beside the FFT, the protocol |
| [pysim](pysim.md) | each stage in its harness, the bank, the deadlock witness, a run's timeline |
| [RTL](rtl.md) | the HLS bodies, synthesis and place and route, RTL against pysim, what binds the loop, what sharing costs |
| [Calibration](calibration.md) | each stage fitted alone at RTL, the bank in pysim against its RTL |
| [Results](results.md) | every number with its part, clock and tool version; what is open |
| [History](history.md) | the FFT's earlier delay-line commutators, and how pysim's timing gap was closed |

## Run it

```bash
pytest tests/examples/test_os_filterbank.py -m "not xsi"                     # pysim: stages, bank, deadlock witness, timing gate
python -m examples.os_filterbank.timeline                                    # the timeline on this page
```

With Vitis HLS and Vivado 2025.1:

```bash
python -m examples.os_filterbank.os_filterbank_build                          # the bank through compare
python -m examples.os_filterbank.os_filterbank_build --through long_compare   # the long scenario
pytest tests/examples/test_os_filterbank.py -m xsi                            # the RTL gates
```

## Where next

- [An FFT correlator from library FFTs](../fft_corr/index.md): the FFT as a block in a pipeline, three of
  them, no sharing.
- [Sharing a kernel](../../guide/systems/shared_kernels.md): the pattern this example uses, part by part.
- [The smallest feedback cycle](../ring_stub/index.md): the loop alone, without an FFT.
