---
title: Try it
parent: Get started
grand_parent: Waveflow
nav_order: 1
summary: "A first conversation with an AI assistant that uses Waveflow: ask how you would build something in hardware, in your own words, and get in about a minute the design, what it depends on, the questions that decide it and the next steps; then ask to see it drawn. A worked example on an OFDM channel estimator for 5G NR DMRS pilots with Gaussian kernel regression, with the interactive block diagram. Only this first step is ready; designing, building and exploring with an agent are being worked on."
---

# Try it: from a question to a block diagram

You do not need to know hardware to start. Open a chat with Claude ([claude.ai](https://claude.ai), with
code execution on, or Claude Code) and ask, in your own words, how you would build something:

```text
Install Waveflow with `pip install git+https://github.com/sdrangan/waveflow`, then tell me how I would
build an OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel regression.
```

Asking for the install yourself lets the assistant run it without stopping to ask you first. Replace the
last sentence with your own question; vague is fine.

> **What is ready.** This first step -- a question answered with a design -- works on the questions we
> have tried, and is measured in [First answers](../evaluation/agent_skills/first_answers.md). The steps
> after it (designing, building and exploring a design with an agent) are being worked on, one at a
> time; [Build with an agent](./agents.md) is how they work today.
>
> **This example does not need Waveflow.** A channel estimator for one user is fixed-rate: an untimed
> golden and a short RTL run would do. It is here to show the steps on a case that is quick to follow;
> what Waveflow is for is in the [Overview](../overview/).

## The first answer, in about a minute

The assistant reads Waveflow's guide, its worked examples and its skills, then answers. This is an
excerpt of a real answer (Claude Code, 2026-12-17, 75 seconds); yours will differ.

> **The problem in one line.** Least-squares estimates on the DMRS resource elements,
> `Ĥ_p = Y_p · conj(X_p)`, then a Gaussian kernel (Nadaraya–Watson) interpolation to every subcarrier:
> `Ĥ(k) = Σ_p w(k,p) Ĥ_p` with `w = K(k−p) / Σ_p K(k−p)`, `K(d) = exp(−d²/2σ²)`.
>
> **Assumed (all my numbers, tell me yours).** 100 MHz, 30 kHz spacing, 3,276 subcarriers, FFT size
> 4096, DMRS type 1, one front-loaded DMRS symbol, 4 receive antennas.
>
> **What is precomputed, and who supplies it.** The weights depend only on the pilot layout, σ and the
> allocation edges, never on the data. Away from the edges they repeat with the pilot spacing, so the
> interpolator is a 2-phase polyphase FIR with real taps, plus a few special rows at each edge. The host
> computes them, including the exp and the normalizing division, and loads them per configuration. No
> exponential or division reaches the hardware.
>
> **Kernels.** `SsrFft` L=4096 (library); `dmrs_ls` and `kr_interp`, leaf kernels of yours; the
> equalizer after them follows the `block_eq` example. The weights come from the host through a queue,
> each job naming its configuration, as in `mm_fir`.
>
> **Rate check.** A symbol is 8,929 cycles at 250 MHz; one FFT takes 1,024, so one FFT keeps up with 8
> antennas; the interpolator takes 819 cycles per antenna per DMRS symbol.
>
> | When | The map | Why |
> |---|---|---|
> | σ fixed, or changes no faster than per slot | the host reloads the taps | 0.5 ms is plenty for software |
> | σ adapts per user within a slot | several weight sets in BRAM, an index in each command | a reload would be too slow |
> | additional DMRS positions or high Doppler | a second regression across time, DMRS rows buffered in BRAM | separable 2-D regression |
> | more than ~10 antenna × layer streams | one interpolator shared through an arbiter, or a pool | one interpolator is busy all the time |
>
> **Questions that decide the regime.** The bandwidth, spacing and antennas × layers; the DMRS
> configuration; whether σ is fixed or estimated per user.
>
> **Next:** I can draw this, work it out at your numbers, or start building with the bit-exact golden.

What to notice: it names the problem, says which numbers it assumed, keeps the expensive parts (the
exponential, the division) out of the hardware by having the host precompute them, and tells you which
of your parameters would change the design.

## "Can you draw it?"

Ask to see it, and the assistant writes the design as a short sketch and draws it with
`waveflow diagram`: an interactive page where a double click opens a block and a hover shows what it is.
**[Open the interactive diagram](./try/chest_diagram.html)** (double-click `dut`, then `chest`). Inside
the device:

![The channel estimator's device: Rfdc, cyclic-prefix removal, the FFT, the DMRS least-squares kernel, the kernel-regression interpolator fed by host-loaded taps, the equalizer and a queue to the host](./try/chest_device.png)

The sketch it was drawn from is [`chest_sketch.yaml`](./try/chest_sketch.yaml): a dozen lines you can
edit and redraw.

## Where it goes next

The first answer is a candidate design. Which option is cheapest at your numbers, and whether it keeps
up when the traffic is realistic, is what Waveflow is for: a fast simulation of the whole design,
calibrated against the hardware, so many candidates can be compared ([How it works](../overview/how_it_works.md),
[Results and status](../overview/status.md)). Taking a design from this answer to a simulated and explored one
with an agent is the part being worked on now. [From a question to RTL](../examples/chest_kr/index.md)
takes this page's question the rest of the way -- a brief, ray-traced channels, a golden, a timed
simulation, then the HLS, the RTL and the calibration -- as the worked case the agent's skills follow.
