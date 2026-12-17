---
title: From a question to a timed model
parent: Examples
nav_order: 15.5
example_dir: examples/chest_kr
summary: "The Try-it page's question -- an OFDM channel estimator for 5G NR uplink DMRS pilots -- carried from the first answer to a timed simulation, a step at a time, as a wireless researcher would with an agent: a one-page brief that pins the parameters (100 MHz at 30 kHz, 3,276 subcarriers, 4 antennas, the xczu48dr at 250 MHz); a seeded workload on channels ray-traced with NVIDIA Sionna RT (a street canyon and central Munich); the golden in floating point and then bit-exact fixed point, judged by the SNDR loss of an MMSE equalizer, where the first answer's Gaussian kernel regression gave way to a profile-aware Wiener filter whose 65-tap table the host computes from each user's delay profile (0.13-0.30 dB of loss against 0.4-2.3 dB); and a timed pysim of the two stages, bit-exact with the golden, whose sweep over the FIR's size meets the one-slot latency with 8 complex MACs a cycle and shows the price: the equalizer must buffer a slot of data. The timing is a plan from the bodies' structure: no RTL yet."
---

# From a question to a timed model

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside.

> **This design does not need Waveflow.** One user's channel estimator is fixed-rate: an untimed golden and
> a short RTL run would say what it costs and whether it keeps up. It is the [Get started](../../gettingstarted/)
> example because the steps are quick to follow; what Waveflow is for is in the [Overview](../../overview/).

[Try it](../../gettingstarted/try.md) asks an assistant how to build a channel estimator for 5G NR uplink DMRS
pilots, and gets back a first answer: least squares on the pilots, Gaussian kernel regression between
them, a host that precomputes the weights, and the questions that decide the rest. This example takes that
answer the next four steps, in the order a researcher would with an agent, each ending with what was
decided:

| step | what | in `examples/chest_kr/` |
|---|---|---|
| C1 | **the brief**: the parameters, the metrics and their targets, what the host computes | `brief.md`, `chest_sketch.yaml` |
| C2 | **the workload**: seeded scenarios on ray-traced channels | `workload.py`, `rt_channels.py`, `data/` |
| C3 | **the golden**: floating point, then bit-exact fixed point, and the curves the algorithm is chosen on | `golden.py`, `curves.py` |
| C4 | **the timed pysim**: the stages as kernels, timed, and a timeline of a run | `chest.py`, `timeline.py` |

The brief records each decision and when it was made; read it first. RTL, calibration and a design-space
study come after C4.

## C1: the brief

The first answer left the numbers open. The brief fixes them: 100 MHz at 30 kHz spacing (3,276
subcarriers, a 4,096-point FFT at 122.88 Msps), one front-loaded DMRS symbol of type 1 (1,638 pilots), 4
receive antennas and one layer, the xczu48dr at 250 MHz. A symbol is 8,919 cycles; a slot, 14 symbols, is
0.5 ms. It names the metrics before anything is built: the loss against the true channel, the fixed point's
own loss, throughput, latency and resources.

## C2: the workload

Channels ray-traced with [NVIDIA Sionna RT](../rt_sounder/index.md) at 3.5 GHz: two of Sionna's scenes, a
base station with a 4-element array, 8 users at street level. A **street canyon** (RMS delay spreads of 5
to 56 ns) and **central Munich** (39 to 234 ns, echoes to 2.5 us). Traced once and committed as channel
files, so everything else needs only numpy. A scenario is seeded from `(seed, environment, SNR, slots)`:
the golden, the pysim and later the RTL run on the same one.

## C3: the golden, and the algorithm changes

The measure is the one a receiver feels: the **SNDR loss**, how much effective SNR an MMSE equalizer
combining the 4 antennas loses by trusting the estimate instead of the true channel. Commercial
estimators keep it under 0.25 dB.

![SNDR loss against SNR for linear interpolation, Gaussian kernel regression, the profile-aware Wiener filter and the genie bound](sndr_loss.png)

The first answer's Gaussian kernel regression, even with its best width picked for each case, loses 0.4 to
0.7 dB in the canyon and 1.2 to 2.3 dB in Munich: real, symmetric weights ignore the channel's delay
profile. So the estimator changed: a **profile-aware Wiener filter**. The host estimates each user's
power-delay profile from that user's earlier pilots and solves the LMMSE filter over the 65 nearest pilots.
The hardware is unchanged in kind -- one FIR with a table the host loads -- but the taps are complex. Away
from the edges a row depends only on whether the subcarrier is odd or even, so the table is 130 rows, not
3,276. It loses 0.13 to 0.18 dB in the canyon and 0.21 to 0.30 dB in Munich at 0 to 20 dB SNR. Above
that the loss grows as estimation noise caps the SNDR.

The fixed-point golden computes the same bit for bit in the hardware's arithmetic: LS by adds and
subtracts, the products and the sum at full precision, one rounding at the end. It costs 0.001 dB.

## C4: the timed pysim

Two free-running kernels, each in its own harness and then together, bit-exact with the golden: `rx` takes
the FFTs' symbols as they arrive and sends LS on the pilots to `fir`, passing the data symbols on to the
equalizer; `fir` applies the slot's table at P complex multiply-accumulates a cycle.

The timing is **a plan**: each stage's phases are seeded from its body's structure (a word a cycle on the
links, `ceil(4 x 65 / P)` cycles a subcarrier in the FIR), labelled so, and replaced by calibration once
the bodies exist. A sweep over P:

| P | cycles a subcarrier | latency after the DMRS | |
|---|---|---|---|
| 4 | 65 | grows every slot | holds back the FFTs: samples lost |
| 6 | 44 | grows every slot | falls behind |
| **8** | **33** | **0.43 ms, every slot** | **meets the one-slot target: about 24-32 DSPs** |
| 16 | 17 | 0.22 ms | |

![Four Munich slots at P = 8: the symbols in, the data out, the pilots, the table, the estimate and the status](timeline.svg)

The run shows what the latency costs. The equalizer cannot start a slot until its estimate is out, so it
holds every data symbol that comes first: at P = 8 a whole slot, about 5.9 Mbit. The DSPs saved are paid
in memory. The [interactive timeline](timeline.html) zooms into any slot.

## Running it

```bash
python -m pytest tests/examples/test_chest_kr_workload.py tests/examples/test_chest_kr_golden.py tests/examples/test_chest_kr_pysim.py -m "not sionna"
python -m examples.chest_kr.curves       # the SNDR curves (a few minutes)
python -m examples.chest_kr.timeline     # the P sweep and the timeline
python -m examples.chest_kr.rt_channels  # retrace the channels (needs pip install -e ".[sionna]")
```

## Where next

- [The brief](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md): every decision,
  and the questions left to the user.
- [A channel sounder in a ray-traced street](../rt_sounder/index.md): the ray-traced RF environment.
- [Build with an agent](../../gettingstarted/agents.md): the path a design takes with an agent.
