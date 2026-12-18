---
title: CG on the vector unit, history
parent: CG as a vector program
nav_order: 11
---

# History

The other pages describe the example as it is, at Vitis 2025.1. This page keeps what came before, for a
reader who meets an older number.

## Vitis 2024.1

The example was first measured with Vitis HLS / Vivado xsim 2024.1. There the execute task's decode loop
ran at II 13 against 2025.1's 14, and the CG program took **3,359** cycles a steady job against
2025.1's 3,447; `CgVectorUnit` took the same 3,581 under both versions. The unit's timing has since been
fitted again at 2025.1 and filed on the 2025.1 platform.

## The first job's start

pysim once started a run's first job only when its whole program had arrived, so the first job of a
long program started up to a program's length late. The execute task now starts a job at its program's
first word, as the RTL decodes instructions while they stream in; the first job now lands within 4
cycles of the RTL on the `L` 4 builds ([Calibration](calibration.md)).

## The calibration by phase

A fit by phase and configuration was tried and not kept; the [unit's timing
guide](../../guide/dsp/vecunit/timing.md#the-calibrated-models) has it.
