---
title: A block diagram
parent: Get started
grand_parent: Waveflow
nav_order: 2
summary: "Step 2 of the Get started conversation: ask to see the first answer drawn. The agent writes the design as a dozen-line YAML sketch and draws it with waveflow diagram as an interactive page (double-click a block to open it, hover for what it is). Asking for analysis: the rate check, and resources from Waveflow's measured records with the agent's own estimates marked as such. Later, the same command draws the built design from its Python and compares it with the sketch."
---

# A block diagram

## The prompt

> **You:** Can you draw it?

## What came back

The agent wrote the design as a short **sketch**, a dozen lines of YAML naming the blocks, what each is
(a library block, a kernel of yours, an adaptor) and how they connect, and drew it with `waveflow diagram`
as an interactive page. It is live below: double-click `dut`, then `chest`, to open the device; hover a block for what it is.

<iframe src="./try/chest_diagram.html" title="The channel estimator's block diagram, interactive" width="100%" height="520" loading="lazy" style="border: 1px solid #d0d7de; border-radius: 6px;"></iframe>

[Open it full screen](./try/chest_diagram.html). Inside the device, the FFT, the least-squares kernel,
the interpolator fed by host-loaded taps, the equalizer and a queue to the host:

![The channel estimator's device: Rfdc, cyclic-prefix removal, the FFT, the DMRS least-squares kernel, the kernel-regression interpolator fed by host-loaded taps, the equalizer and a queue to the host](./try/chest_device.png)

The sketch is [`chest_sketch.yaml`](./try/chest_sketch.yaml). Edit it and ask for it redrawn, or redraw it
yourself:

```bash
waveflow diagram chest_sketch.yaml -o chest_diagram.html
```

## Asking for analysis

The diagram is a picture of the answer. To ask what it costs or whether it keeps up, ask; for example
(a suggested prompt, not one from this run):

> **You:** Does one FFT keep up with 4 antennas, and what will this take on the chip?

The rate check is arithmetic on the numbers in the first answer (a symbol every 8,929 cycles, an FFT
frame every 1,024), and the agent shows it. Resources come in two kinds, and a good answer says which is
which:

- **measured**: Waveflow's library blocks carry records from synthesis on a named platform (the
  `xczu48dr` at 250 MHz with Vitis 2025.1). The FFT's DSPs and BRAM are looked up, not guessed, and a
  diagram drawn with prices shows them in each block's hover card;
- **estimated**: your own kernels have no record until they are built. The agent's DSP count for the
  interpolator is a guess from its multiplies, and should say so.

For this design the agent's estimate, at [the timed model](pysim.md), was 24 to 32 DSPs for the filter;
[the RTL](rtl.md) measured 32 for the filter and 44 for the whole estimator, then 24 for both once the
filter's products took 3 multiplies and least squares none. Waveflow's skills tell the agent to leave
resources out until asked, and then to mark its own numbers.

## Later: the built design

Once the design exists in Python, the same command draws it from the code instead of a sketch, and can
compare the two: what the build added, dropped or renamed. The estimator as built, drawn from its Python
(double-click `chest_est`):

<iframe src="../examples/chest_kr/diagram.html" title="The estimator as built, drawn from its Python" width="100%" height="420" loading="lazy" style="border: 1px solid #d0d7de; border-radius: 6px;"></iframe>

[Open it full screen](../examples/chest_kr/diagram.html).

**Next:** [the brief](brief.md).
