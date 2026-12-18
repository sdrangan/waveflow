---
title: The RTL
parent: Get started
grand_parent: Waveflow
nav_order: 7
summary: "Step 7 of the Get started conversation: to the hardware, on a machine with Vitis HLS and Vivado 2025.1. One agent wrote a plan; a second, on the lab machine, followed it in about 40 minutes: HLS bodies for the two kernels (everything else generated), synthesis at 250 MHz (44 DSPs, 52 BRAM_18K for the estimator, every loop at one iteration a cycle; 24 DSPs after a later pass made two products cheaper), and RTL simulation equal to pysim word for word on three scenarios. The RTL found two faults the C simulation had passed, one of them a stage that held its pilots a symbol late."
---

# The RTL

This step needs **Vitis HLS and Vivado 2025.1**. Without them, read on for what happened.

## The prompts

The vendor tools were on a lab machine, not where the conversation was. So the agent in the conversation
wrote a plan, and a second agent on the lab machine carried it out.

> **You:** Or, I could start the lab machine to run an RTL synthesis and measure. [...] Would that be good?

> **You:** OK. I will start a session on the lab machine. Can you draft a plan and check everything in that
> I can point it to?

The agent wrote [`plans/chest_kr_rtl.md`](https://github.com/sdrangan/waveflow/blob/main/plans/chest_kr_rtl.md):
the goal, what exists, the closest example to copy, eight steps and what "done" means. Then, on the lab
machine:

> **You:** git pull, then follow plans/chest_kr_rtl.md: take examples/chest_kr to RTL.

## What came back, about 40 minutes later

- **Two HLS bodies, written by hand**, one per kernel: `rx` takes each symbol a word a cycle; the filter
  stores the slot's table and pilots in banked memories, then runs one loop of 3,276 × 33 iterations, 8
  multiply-accumulates in each. Both are the golden's arithmetic, call for call. **Everything else is
  generated**: the message formats' C++, the packing of samples into words, the top level, the testbench.
- **Synthesis** at 250 MHz on the xczu48dr (Vitis HLS 2025.1), every loop at one iteration a cycle, the
  clock estimated at 2.91 ns against 4:

  | block | DSP | BRAM_18K | FF | LUT |
  |---|---|---|---|---|
  | `rx` (least squares) | 12 | 2 | 763 | 710 |
  | `fir`, P = 8 | 32 | 50 | 3,544 | 6,470 |
  | **the estimator** | **44** (1.0%) | **52** (2.4%) | **4,344** | **7,286** (1.7%) |

  The plan's estimate of 24 to 32 DSPs was low (a complex multiply-accumulate took 4), and it had missed a
  buffer: the filter reads a pilot every 33 cycles while they arrive every 2, so it must hold the slot's
  pilots, 18 BRAM_18K beside the table's 32.

  **Later: 24 DSPs.** A [baseline without Waveflow](../evaluation/agent_skills/without_waveflow.md) did the
  same job with fewer DSPs, for two reasons in the arithmetic: a product by a pilot's sign (±1 ± j) is
  adds, not multiplies, and a complex product needs only 3 multiplies. A second plan,
  [C6b](https://github.com/sdrangan/waveflow/blob/main/plans/chest_kr_rtl.md#c6b-leaner-arithmetic), made the
  golden do both, with a helper the toolkit lacked (`cmult_sign`), and the bodies followed:

  | block | DSP | BRAM_18K | FF | LUT |
  |---|---|---|---|---|
  | `rx` (least squares) | 0 | 2 | 406 | 1,323 |
  | `fir`, P = 8 | 24 | 48 | 2,654 | 6,242 |
  | **the estimator** | **24** (0.6%) | **50** (2.3%) | **3,383** | **7,668** (1.8%) |

  The estimates are the same bits, the RTL still equals pysim word for word, and the latency did not move.
- **RTL simulation equal to pysim word for word** on all three scenarios: two canyon slots, a slot with the
  wrong user's table, and four Munich slots back to back. Each slot's status arrives at an exact cycle.

The code: [`src/`](https://github.com/sdrangan/waveflow/tree/main/examples/chest_kr/src) (the two bodies)
and [`chest_build.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest_build.py)
(the build: synthesis, RTL, the comparison, the calibration).

## The faults only the RTL found

Both bodies passed the C simulation. The RTL found two faults:

- **A stage that held its pilots a symbol late.** The first `rx` ran one loop over the slot's 14 symbols.
  Its pipeline held each symbol's last words until the next symbol's first word pushed them out, so the
  last pilot left 5,644 cycles late, and the estimate with it. One loop per symbol drains as it ends.
  The timed model had this right: it was the hardware that was wrong.
- **An unknown value times zero.** The filter's spare tap, past the 65th, read a pilot word that is never
  written. Its weight is zero, but in RTL simulation an unknown times zero stays unknown, so the operand
  is now zeroed too.

## What to notice

- **The model caught the hardware, not the other way round.** The late pilots were found because the RTL's
  timing was compared with a model that already had it right.
- **A plan is a good handoff.** The agent with the context wrote down what to do; the agent with the tools
  did it, without the conversation. The plan ended by telling it, if Waveflow lacked something, to
  name the extension and stop for review rather than work around it.
- **Only two files are hand-written.** The rest of the hardware, and its test, come from the Python.

**Next:** [calibration](calibrate.md).
