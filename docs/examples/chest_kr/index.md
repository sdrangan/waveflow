---
title: From a question to RTL
parent: Examples
nav_order: 15.5
example_dir: examples/chest_kr
summary: "The Try-it page's question -- an OFDM channel estimator for 5G NR uplink DMRS pilots -- carried from the first answer to a timed simulation, a step at a time, as a wireless researcher would with an agent: a one-page brief that pins the parameters (100 MHz at 30 kHz, 3,276 subcarriers, 4 antennas, the xczu48dr at 250 MHz); a seeded workload on channels ray-traced with NVIDIA Sionna RT (a street canyon and central Munich); the golden in floating point and then bit-exact fixed point, judged by the SNDR loss of an MMSE equalizer, where the first answer's Gaussian kernel regression gave way to a profile-aware Wiener filter whose 65-tap table the host computes from each user's delay profile (0.13-0.30 dB of loss against 0.4-2.3 dB); and a timed pysim of the two stages, bit-exact with the golden, whose sweep over the FIR's size meets the one-slot latency with 8 complex MACs a cycle and shows the price: the equalizer must buffer a slot of data. Then the RTL: HLS bodies for the two stages, csynth (24 DSPs and 50 BRAM_18K at P = 8 on Vitis 2025.1, after a baseline without Waveflow showed two products could be cheaper: 44 DSPs before), the estimator at RTL word for word equal to pysim on three scenarios, each stage calibrated alone in its shell, and pysim within 3 cycles of the RTL over a slot -- which, for a fixed-rate design like this, one RTL run would have shown alone."
---

# From a question to RTL

**Block diagram:** [the design, interactive](diagram.html) -- drawn from its Python; double-click a block to look inside.

> **This design does not need Waveflow.** One user's channel estimator is fixed-rate: an untimed golden and
> a short RTL run would say what it costs and whether it keeps up. It is the [Get started](../../gettingstarted/)
> example because the steps are quick to follow; what Waveflow is for is in the [Overview](../../overview/).

[The first answer](../../gettingstarted/initdesign.md) asks an assistant how to build a channel estimator for 5G NR uplink DMRS
pilots, and gets back a first answer: least squares on the pilots, Gaussian kernel regression between
them, a host that precomputes the weights, and the questions that decide the rest. This example takes that
answer the next five steps, in the order a researcher would with an agent, each ending with what was
decided:

| step | what | in `examples/chest_kr/` |
|---|---|---|
| C1 | **the brief**: the parameters, the metrics and their targets, what the host computes | `brief.md`, `chest_sketch.yaml` |
| C2 | **the workload**: seeded scenarios on ray-traced channels | `workload.py`, `rt_channels.py`, `data/` |
| C3 | **the golden**: floating point, then bit-exact fixed point, and the curves the algorithm is chosen on | `golden.py`, `curves.py` |
| C4 | **the timed pysim**: the stages as kernels, timed, and a timeline of a run | `chest.py`, `timeline.py` |
| C6 | **to RTL**: the HLS bodies, csynth, RTL against pysim, each stage calibrated | `src/`, `chest_build.py`, `calib/` |

The brief records each decision and when it was made; read it first. A design-space study would come
between C4 and C6; this design needs none.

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
the bodies exist (C6). A sweep over P:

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

## C6: to RTL

Two hand-written HLS bodies, everything else generated (`chest_build.py`, a build DAG):
`src/dmrs_ls_task.h` takes each symbol a word a cycle, multiplies the DMRS symbol's pilots by their
conjugate sign (`cmult_sign`: negations and adds, no multiplier) and passes the data symbols on;
`src/wiener_fir_task.h` stores the slot's table and pilots in banked memories, then runs one loop of
3,276 x 33 iterations at II = 1, `P / 4` taps for the 4 antennas a cycle (`cmult3`: three multiplies a
product), the sum exact and one rounding at the end. Both are the golden's arithmetic, call for call.

**Resources.** csynth with Vitis HLS 2025.1 on the xczu48dr at 4 ns (250 MHz), every loop at II = 1, the
clock estimated at 2.91 ns:

| block | DSP | BRAM_18K | FF | LUT | interval (cycles a slot) |
|---|---|---|---|---|---|
| `rx` (LS) | 0 | 2 | 406 | 1,323 | 46,074; in a receiver it waits on the FFTs |
| `fir`, P = 4 | 12 | 48 | 2,041 | 5,165 | 216,293: too slow |
| **`fir`, P = 8** | **24** | **48** | **2,654** | **6,242** | **111,461** |
| `fir`, P = 16 | 48 | 48 | 3,963 | 7,528 | 59,046 |
| **the estimator, P = 8** | **24** (0.6%) | **50** (2.3%) | **3,383** | **7,668** (1.8%) | 111,461 of 124,996 |

**The arithmetic, after a baseline.** The first csynth took 44 DSPs: `rx` multiplied by the pilots' signs
through `cmult` with the sign an `ap_fixed<2,2>` (12 DSPs that adders would do), and the FIR's products used
`cmult`, four multiplies each. [A baseline without Waveflow](../../evaluation/agent_skills/without_waveflow.md)
did both more cheaply. The golden now takes LS as a product by a sign (`cmult_sign`, added to the toolkit
for this: its LS words narrow from `<20,7>` to `<18,5>`) and the FIR's products as `cmult3`, and the bodies
follow call for call. **The DSPs fell from 44 to 24**, the estimates are the same bits on every scenario,
and the latency did not move. The adders cost `rx` about 600 LUTs. One trap along the way: `cmult3(Hp, w)`
put a pre-add per antenna in a DSP of its own, which HLS chained with the multiply in one cycle (3.39 ns
estimated, over budget). `cmult3(w, Hp)` sums the weight instead, the same for all four antennas, once,
outside the DSPs (2.91 ns). The fixed-point skill now says both.

C4 assumed 24 to 32 DSPs, 3 or 4 a complex MAC: with `cmult3` it is 3. Its memory estimate missed a buffer.
The table takes 32 BRAM_18K (16 memories of 1,058 x 18 bits, just over 1,024 deep). The slot's pilots take
16 more (1,638 x 144 bits): the FIR reads a pilot every 33 cycles and they arrive every 2, so it must hold
them all.

**RTL against pysim.** At RTL the estimator's outputs equal pysim's word for word on three scenarios
(two canyon slots, three with another user's table last, four Munich slots). Each stage was then
calibrated alone, in its calibration shell on internal FIFOs as it sits in the estimator, and the fitted
values replaced the seeds:

| span | seed | fitted |
|---|---|---|
| `rx`: a pilot's word in to its LS out | 2 | 1 (4 with `cmult`) |
| `rx`: a data word in to out | 2 | 0 |
| `fir`: the last pilot in to the estimate's first word (33 MAC cycles and the pipeline) | 49 | 45 |
| `fir`: the estimate, first word to last | 108,075 | 108,075 |
| `fir`: the last pilot to the Resp; the estimate's last word to the status | 2, 2 | 1, 1 |

From the last pilot to the estimate's last word: 108,124 cycles with the seeds, 108,120 calibrated, and
108,122 at RTL. End to end the calibrated pysim is 3 cycles early, every slot. Each cycle is RTL that a
pysim link does not carry: the register slices on `rx`'s input and `fir`'s output, and the pilot link's FIFO.

![One slot, each pysim lane above its RTL twin: the symbols, the data, the pilots out of rx and into fir, the estimate, the status](timeline_rtl.svg)

The [interactive timeline](timeline_rtl.html) has both runs, every word where it moved at RTL. The RTL
also found two faults in the bodies that the C simulation passed. In the FIR, the spare tap past the 65th
read a pilot word never written: its weight is zero, but at RTL an unknown times zero stays unknown, so the
operand is now zeroed too. And the first `rx` ran one loop over the slot's 14 symbols. Its pipeline
held each symbol's last words until the next symbol's first word pushed them out, so the DMRS symbol's
last pilot left a symbol time late (5,644 cycles), and the estimate with it. A loop per symbol drains as
it ends ([loop optimization](../../guide/vectorization/hls/loop_optimization.md), *Test, then read*). The model had the timing right.

For this fixed-rate design the RTL confirms the plan's formula, a subcarrier every 33 cycles after a short
lead, and one RTL run would have answered the question alone. The calibration earns its keep where the
timing depends on the traffic ([Overview](../../overview/)).

## Running it

```bash
python -m pytest tests/examples/test_chest_kr_workload.py tests/examples/test_chest_kr_golden.py tests/examples/test_chest_kr_pysim.py -m "not sionna"
python -m examples.chest_kr.curves       # the SNDR curves (a few minutes)
python -m examples.chest_kr.timeline     # the P sweep and the timelines
python -m examples.chest_kr.rt_channels  # retrace the channels (needs pip install -e ".[sionna]")
# C6, with Vitis HLS / Vivado 2025.1:
python -m examples.chest_kr.chest_build --through compare             # csynth, RTL, word for word against pysim
python -m examples.chest_kr.chest_build --through fir_calib_phases    # a stage calibrated alone (rx_calib_phases too)
python -m examples.chest_kr.chest_build --through trace_activity      # the traced run the RTL timeline reads
python -m pytest tests/examples/test_chest_kr_xsi.py -m xsi
```

## Where next

- [The brief](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md): every decision,
  and the questions left to the user.
- [A channel sounder in a ray-traced street](../rt_sounder/index.md): the ray-traced RF environment.
- [Get started](../../gettingstarted/): this design as a conversation, prompt by prompt.
