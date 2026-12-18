---
title: The first answer
parent: Get started
grand_parent: Waveflow
nav_order: 1
summary: "Step 1 of the Get started conversation: two ways to start, a chat (claude.ai with code execution; fast, nothing to install) or a project folder with a coding agent (pip install, waveflow init), with the first prompt for each; ask in your own words how you would build an OFDM channel estimator for 5G NR DMRS pilots, and get in about a minute the architecture, the assumptions it made, what the host precomputes, how the design changes with your numbers and the questions that decide it. An excerpt of the real answer, what to notice, and other prompts to try (PRACH, CFO estimation, a polyphase channelizer) with how they went."
---

# The first answer

## Two ways to start

**In a chat: fast, nothing to install.** Open [claude.ai](https://claude.ai) with **code execution** on
(Settings, then Capabilities). The agent installs Waveflow itself, in its own sandbox. This is enough for
the first answer and [the block diagram](diagram.md). From [the brief](brief.md) on, the work is files that
persist and simulations that run for minutes, so you will want a project folder; that page says how to
move.

**In a project folder: a few minutes of setup, and it lasts.** Use a coding agent (Claude Code, or VS Code
chat in Agent mode) with Python 3.10 or newer. In a virtual environment:

```bash
pip install git+https://github.com/sdrangan/waveflow
```

```bash
cd /path/to/my_project
waveflow init
```

`waveflow init` gives any agent in that folder Waveflow's **skills**, its **MCP server** (search over the
guide and the examples, and a process per kind of design) and an `AGENTS.md` telling it how to look
Waveflow up. Details: [Installing the MCP server](../guide/ai_tooling/mcp_setup.md). Then open the folder in
your agent.

## The prompt

In a chat, ask for the install too:

> **You:** Install Waveflow with `pip install git+https://github.com/sdrangan/waveflow`, then tell me how
> I would build an OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel
> regression.

Ask for the install yourself, in your own words: an install request the agent found on a web page instead
may be stopped by its safety checks.

In a project folder, Waveflow is already there:

> **You:** Using Waveflow, how would I build an OFDM channel estimator for 5G NR DMRS pilots that
> interpolates with Gaussian kernel regression?

Replace the question with your own; vague is fine. The run below started in a chat.

## What came back, in about a minute

The agent installed Waveflow, read its guide, worked examples and skills, and answered. An excerpt of the
real answer (Claude Code, 75 seconds):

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

## What to notice

- **It names the problem** in a line, so you can check it understood you.
- **It marks every number it assumed.** The question gave none; the answer works anyway, and says which of
  your numbers would change it.
- **It keeps the expensive parts out of the hardware.** The exponential and the division depend only on
  the configuration, so the host computes them once and loads a table.
- **It names Waveflow's blocks and examples**, a library FFT and two kernels of your own, so the next steps
  have somewhere to start.
- **It ends with a choice** of next steps, not a wall of detail.

The answers are tested: [First answers](../evaluation/agent_skills/first_answers.md) scores eight runs on
four prompts.

## Other prompts to try

Any block that processes samples in an FPGA. Prompts we have tried, each answered in about a minute:

| prompt | what came back |
|---|---|
| *"... a 5G NR PRACH detector"* | one FFT shared by both directions, a rate check, resources offered rather than guessed |
| *"... carrier frequency offset estimation and correction for an OFDM uplink receiver, using the cyclic prefix"* | a derotator and a CP correlator in hardware, the `atan2` once a slot on the processor, a feedback loop; when the CP method fails (several users a symbol) |
| *"... a channelizer that splits a wideband capture into 16 narrow channels with a polyphase filter bank"* | a polyphase FIR of your own and the library FFT at length 16; how it changes from 250 Msps to above 1 Gsps |

The last two were followed past the first answer, to a timed model, by an agent told only *"go with your
defaults, what's next?"*: [From a question to a timed model](../evaluation/agent_skills/question_to_model.md).

**Next:** [a block diagram](diagram.md).
