---
title: The brief
parent: Get started
grand_parent: Waveflow
nav_order: 3
summary: "Step 3 of the Get started conversation: 'go with your defaults, what's next?' turns the first answer into a one-page brief that fixes every number it left open (100 MHz at 30 kHz, 3,276 subcarriers, 4 antennas, the xczu48dr at 250 MHz), names the metrics and their targets before anything is built, and lists what is still yours to decide. From here on the work is files and long runs, so this page also sets up a coding agent on a folder of your own (waveflow init)."
---

# The brief

## The prompt

> **You:** Looks good. I don't have firm numbers; go with your defaults. What's next?

You do not have to name the step. Waveflow's skills tell the agent that after a first answer comes a
**brief**: one page that pins the design down before anything is built.

## What came back

A markdown page beside the sketch,
[`brief.md`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md), in four parts:

- **The parameters**, every number the first answer assumed, now fixed, each with why and what would change
  it: 100 MHz at 30 kHz spacing (3,276 subcarriers, a 4,096-point FFT at 122.88 Msps), one front-loaded
  DMRS symbol of type 1 (1,638 pilots), 4 receive antennas and one layer, the xczu48dr at 250 MHz. A
  symbol is 8,919 cycles; a slot, 14 symbols, is 0.5 ms.
- **The metrics and their targets**, chosen before any code: the estimator's loss against the true channel,
  the fixed point's own loss, throughput (keep up with 4 antennas, every slot) and latency.
- **What the host computes**: the interpolator's weights, loaded per configuration.
- **For you to decide**: the questions that stay open, numbered, so later steps can answer them one by one
  and strike them through. Here, at first: additional DMRS positions; more antennas or layers; a fixed
  kernel width or one adapted per user; the latency target. Later steps added two more.

## What to notice

- **The metrics come first.** Deciding what "good" means before writing code is what lets every later step
  be judged; in [the golden](golden.md) the metric you choose changes the algorithm.
- **Every decision gets a date.** The brief is the record a reviewer, or you in a month, reads first. By the
  end of this example, three of its six questions are answered there, each with the step and the date.
- **The agent did not decide for you.** It proposed defaults, and asked.

## Moving to a coding agent

The first two steps worked in a chat. From here on the work is files that persist, simulations that run
for minutes and, at the end, the vendor tools, so use a coding agent on a folder of your own: Claude Code,
or VS Code chat in Agent mode. You need Python 3.10 or newer.

1. **Install Waveflow** in a virtual environment (it changes often, so take the latest):

   ```bash
   pip install git+https://github.com/sdrangan/waveflow
   ```

2. **Set up your project folder**:

   ```bash
   cd /path/to/my_project
   waveflow init
   ```

   This gives any agent in that folder Waveflow's **skills**, its **MCP server** (search over the guide and
   the examples, and a process per kind of design) and an `AGENTS.md` telling it how to look Waveflow up.
   Details: [Installing the MCP server](../guide/ai_tooling/mcp_setup.md).

3. **Open the folder in your agent** and carry on the conversation: paste the first answer, or ask the
   question again.

Waveflow is recent, so the agent does not know it from training: the setup tells it to look every name up.
When Waveflow lacks something the right design needs, the agent is told to say so and propose the
extension, not to work around it.

**Next:** [the workload](workload.md).
