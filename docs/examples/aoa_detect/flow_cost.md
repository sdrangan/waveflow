---
title: The flow's cost and accuracy
parent: Emitter detection and AoA
nav_order: 9
summary: "What each step of the flow does, what it provides and what it costs, per device and in total -- csynth, RTL synthesis and implementation, timing calibration, pysim, RTL simulation -- and how accurate pysim is: block by block, the whole design against RTL, the ranking of designs, and where it was wrong. Then every design of the 16- and 32-antenna spaces as one point, its resource level against its delay and its missed detections, as pysim simulated it."
---

# The flow's cost and accuracy

**Status: in progress.** The per-device times of csynth, implementation and calibration are being
recorded by the lab (`plans/aoa_devices_rtl.md`, Part F, *Record what each calibration costs*); the
table below gives what is measured so far and marks the rest. All tool numbers are Vitis HLS / Vivado /
xsim 2025.1 on the `xczu48dr` at 4 ns.

## The steps, what they provide

| Step | What it does | What it provides | Who needs it |
|---|---|---|---|
| **csynth** (Vitis HLS) | turns a block's C++ body into RTL | the RTL; its initiation interval, clock estimate and resource estimate | both arms, once per block configuration |
| **RTL synthesis and implementation** (Vivado) | synthesizes and places a block (or the design) out of context | the real LUT, FF, BRAM, URAM and DSP counts and timing closure (WNS) | both arms; per block configuration for the cost axis, per design to close the final one |
| **Timing calibration** (xsim and a fit) | runs a block alone at RTL on calibration workloads and fits its cycle model | the block's timing record, what pysim times that block by | the pysim arm only, once per block configuration and point |
| **pysim** | simulates a whole design over a trace in Python, each block by its calibrated model | every metric of the design (decisions, decision times, misses, late reads) on any trace length | the pysim arm, per design and trace |
| **RTL simulation** (xsim) | simulates the whole design's RTL over a trace | the same metrics, exact; the gate of the composition | both arms; the RTL arm per design explored, the pysim arm to confirm its choice |

The first three are paid **per block configuration**: a block's variants (a width, a pool size, a
catch-up flag) each need their csynth, implementation and calibration once, whatever the number of
designs that use them. pysim and RTL simulation are paid **per design and trace**.

## What each step costs

### Per device

| Device | Configurations | csynth | Implementation | Calibration | Source |
|---|---|---|---|---|---|
| Capture and power detector | 4 (1 or 4 banks, catch-up on or off) | about 1 min each (5 csynths and 17 csims in 3 min) | to come | its 22 RTL gates from empty build roots, csynth and xsim included: 8 min 41 s | `plans/aoa_capture_rtl.md` |
| Vector unit (with its reader) | 2 widths | to come | to come | 8 RTL gates; to come | Part B |
| Controller with its pools | 1 here | to come | to come | 3 RTL gates; to come | Part C |
| `SystolicEngine` | 8 × 8, 16 × 16 | **1 min 5 s**, **9 min 24 s** | to come | `aoa_pair`, about 1 min of xsim each; its cost-model calibration not run | Part D |
| BRAM window (full-rate leaf) | 2 widths | -- (a Verilog leaf) | **2 min 23 s to 2 min 32 s** a point | 12 calibration runs; to come | the platform's records |
| Crossbar with a window's adaptor | 2 widths | -- (vendor IP) | **about 3 min** a point | its settings from one traced run | `plans/bram_fullrate_port.md` |
| Stream blocks (dispatcher, arbiter, demux) | 96 points | **15 to 27 s** a point (median 16) | -- | their decision cycles, a short xsim a point | the platform's records |

The calibration times are the ones still missing for most devices: xsim's own wall time was not kept in
the records (`cost_seconds` 0). Part F of `plans/aoa_devices_rtl.md` records them.

### In total, and per design

| | Time | Per |
|---|---|---|
| All the block configurations this study needed, csynth to calibration | about 30 to 60 min on the lab machine, by the parts' gate runs (to be summed from Part F) | once |
| **pysim**, one design, 500 blocks (4.2 ms of signal) | **4.5 to 4.7 s** (median), one core | per design |
| pysim, the 408 designs of the 16-antenna space | 35 min of CPU, about 9 min on 4 cores | per sweep |
| **RTL simulation**, the whole design, 200 blocks | **44 to 70 s** of xsim plus about **16 s** to elaborate, on cached csynths | per design |
| RTL simulation of a design from empty build roots | its devices' csynths, the crossbar IP and the compile first: minutes to tens of minutes | per new design |

pysim is about 30 to 45 times faster than xsim on the same blocks, and needs no per-design csynth.
That ratio alone is not the pysim arm's advantage: what matters is that pysim can afford the **long
trace** the tail metrics need on **every** design ([the short runs](dse.md#short-rtl-runs-against-pysim-on-the-long-trace)).

## How accurate pysim is

**Block by block** (each block's model against its own RTL; `timing.md`):

| Block | pysim against RTL |
|---|---|
| The ring's read over the crossbar, one reader | 1,228 against 1,233 cycles |
| Two and four readers sharing one window | within 0.21% |
| Two readers behind the shared adaptor front | 4 to 5 cycles early a read |
| Capture: notifications and the end of a block | every notification equal; each end within a cycle |
| Vector unit | every one of 484 results on pysim's cycle |
| Controller and pools | every message equal, each within 3 cycles |
| `SystolicEngine`, back to back | pysim's engine 7 to 8% early |

**The whole design** (Part E: the front end, the controller and pools, two vector units and two systolic
stand-ins on the crossbar; 200 blocks at the block rate):

| | Median | p90 | p99 | Max |
|---|---|---|---|---|
| RTL decision time | 1,012 | 1,596 | 2,769 | 3,090 |
| pysim decision time | 1,010 | 1,594 | 2,775 | 3,083 |
| \|RTL − pysim\| | 3 | 15 | 32 | 51 |

The same 306 results in both. The differences come from one source: the order in which the shared front
serves readers that arrive together, bounded by a burst per waiting reader.

**The ranking** (five designs that differ where the mechanisms are): pysim orders them as RTL does, by
p99 and by missed detections, **Spearman 1.0** on both. Its one level error is the four-bank design under
the heaviest load, its front about 4% light; it is still last in both.

**Where pysim was wrong.** Not in its calibrated blocks: in what was **not yet** calibrated, or not yet
modelled.

- **The shared front** was not in pysim until the RTL found it; with per-bank ports, pysim ranked four
  banks too well. Found at RTL, then modelled, then confirmed to a few cycles.
- **The systolic unit's computation** was analytic: 598 cycles a search, where the engine as built takes
  5,160 (input-bound). With the measured number, the recommended design loses 68% of the emitters, not
  0% ([results](results.md#the-systolic-engine-as-built)).

So pysim is as accurate as its blocks: where every block is calibrated, it is within a few cycles of the
RTL and orders designs as the RTL does; where a block is an estimate, it is as wrong as the estimate.
That is why each device is calibrated before a design is chosen, and one RTL run confirms the choice.

## Every design as one point

Each point is one design, simulated in pysim on the timing workload: its **resource level** (the largest
fraction of any resource type on the part) against its 99th-percentile decision time, and against the
detections it missed. The designs on the 2-D Pareto front are outlined and joined. The points are spread
by up to ±0.6 percentage points sideways so designs of one cost do not hide each other; the front is on
the true costs. The data is `examples/aoa_detect/dse/cache/` (`python -m examples.aoa_detect.dse.plots`).

### 16 antennas (408 designs; model v2)

![16 antennas: resource level against the 99th-percentile decision time](images/dse16_p99.png)

![16 antennas: resource level against the detections missed](images/dse16_loss.png)

- **Catch-up splits the cloud**: without it (orange) the latency is lowest, with it (blue) the misses
  are. The delay front is all catch-up off; the misses front reaches zero at 40% with catch-up on.
- **Four 128-bit banks behind one front** (aqua) are never on either front, at any resource level.
- The cost has a few steps: the ring's URAM at $R$ = 4, 8, 16 (20%, 40%, 80%) and the DSPs of one, two
  or four 16 × 16 arrays (25%, 50%, 97%).

### 32 antennas (512 designs; model v2)

![32 antennas: resource level against the 99th-percentile decision time](images/dse32_p99.png)

![32 antennas: resource level against the detections missed](images/dse32_loss.png)

- With a 1,024-bit sample word the ring's shape is a choice: one 1,024-bit bank (blue), two 512-bit
  banks (orange), or four or eight narrower ones (aqua); circles have a port per bank, triangles share
  one front.
- The fronts are the wide buses; the narrow banks (aqua) sit high, their block's read longer than a
  block period.
- At 32 antennas the load is heavy (the larger array detects more emitters): the best design misses
  about 4% of the golden's detections, at 97% of the part; at half the part, about 10%.

These are pysim's numbers. Its errors against the truth oracle and the RTL are above and on
[the benchmark](dse.md).
