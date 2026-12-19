---
title: CG as a vector program
parent: Examples
nav_order: 6
has_children: true
example_dir: examples/vecunit_cg
summary: "Conjugate gradient on A X = B (multi-RHS, complex fixed point) as a program for the programmable vector unit (VecUnit): the CG knowledge lives in a program builder, the unit stays application-free, and the solve is bit-exact with waveflow.linalg.cg's model in the interpreter, in pysim and at RTL. A harness plays the systolic array (S = A·P on each P the unit emits). Grouping the column groups' work kind by kind makes long fused runs: a steady 8×32 solve of three iterations takes 3,447 cycles against the dedicated CgVectorUnit's 3,581, at about four times its LUTs (82,960 against 21,464; Vitis 2025.1, xczu48dr, 4 ns). Every job is execute-bound; pysim's calibrated timing is within 0.0 to 0.4% of the RTL on every steady workload and build."
---

# CG as a vector program

Conjugate gradient solves `A X = B` for a Hermitian positive definite `A`, the inner loop of MIMO
detection and of many least-squares receivers. Its vector half -- the dot products, the two guarded
divides, the three updates -- is usually built as a dedicated kernel. This example runs it instead as
a **program** on [the vector unit](../../guide/dsp/vecunit/index.md), a unit that knows nothing about
CG: the formats, the register allocation and the order of the work all live in
`examples/vecunit_cg/`, and the same hardware runs a [matched filter](../vecunit_mf/index.md) with
another program.

**Why it is worth reading.** For a **user**, it answers the question a programmable unit always raises:
what does generality cost against a kernel built for one job? Here the program is 4% *faster* than the
dedicated CG kernel and four times its LUTs, measured on the same part and tool. For an **agent**, it is
the reference for turning an algorithm into the vector unit's three programs: mapping registers onto
groups and banks, ordering independent work so the unit fuses it, closing a loop with another block in
a static testbench, and checking the result bit for bit at every level.

The unit's timing **does not depend on the data values**: a job's cycles are set by its shape (`k`,
`n`, iterations) and its program. The workloads vary those.

## What you will learn

1. **Express an algorithm as load, execute and store programs** for a decoupled access/execute unit,
   with every application constant outside the hardware, bit-exact with the algorithm's model
   ([architecture](architecture.md#the-program); `test_cg_program_equals_cg_solve`).
2. **Order independent work so the unit fuses it**: the column groups' passes kind by kind, 11 runs and
   5 scalar runs a job instead of 46 and 40, the same bits
   ([architecture](architecture.md#the-order); `test_the_program_counts`,
   `test_element_major_passes_and_the_full_last_iteration`).
3. **Close a loop with a block that is not there** in a static testbench: the `S` matrices the systolic
   array would return, taken from a closed-loop run of the interpreter
   ([workload](workload.md#where-the-data-comes-from); `test_pysim_unit_equals_the_interpreter`).
4. **Compare a program with a dedicated kernel** in cycles and resources at one tool version, and find
   where the program's time goes ([results](results.md); [timing at RTL](timing.md)).

## Results

| metric | value | part, clock | tool |
|---|---|---|---|
| bit-exactness against `waveflow.linalg.cg` | every `P` and `X`, interpreter, pysim and RTL | | numpy, pysim, xsim 2025.1 |
| cycles an `8 × 32` solve of three iterations | 3,447 (the dedicated `CgVectorUnit`: 3,581) | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| resources, the unit at `L` 4 | 82,960 LUT, 61,310 FF, 53 DSP, 40 BRAM_18K (`CgVectorUnit`: 21,464 LUT, 11,914 FF, 52 DSP) | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 |
| what binds | the execute task on every workload; decoding passes 44% of a job | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| pysim against RTL | job intervals within 0.0 to 0.4% on every steady workload and build | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |

Every number with its source is on [Results](results.md).

## The design

`CgVecUnit` is a `VecUnit` configured for CG: three tasks, each running its own program stream --
the loader lands `B` and each `S` in input queues, the execute task runs CG's steps 2-9 on a register
file, the store sends each `P` and the final `X`. The harness plays the systolic array that would
compute `S = A P` between them. The [block diagram](diagram.html) is drawn from `CgVecUnit`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | CG's steps, the split between the systolic array and the vector unit, the parameters |
| [Workload](workload.md) | the workloads, what each makes bind, how the `S` matrices are produced |
| [Golden](golden.md) | `waveflow.linalg.cg` as the golden, the formats, the guards |
| [Architecture](architecture.md) | the configuration, the three programs, the order that fuses |
| [Interfaces](interfaces.md) | the program streams, the data ports, the queues, `VecResp` and `VecStatus` |
| [pysim](pysim.md) | the unit in its harness, pysim against the interpreter, its timing |
| [RTL](rtl.md) | the build, synthesis, the RTL gates, the comparison with `CgVectorUnit` |
| [Timing at RTL](timing.md) | the jobs against their bounds, where the execute task's time goes, lanes and widths |
| [Calibration](calibration.md) | the unit's timing fitted at RTL, held out on CG jobs |
| [Results](results.md) | every number with its part, clock and tool version; what is open |
| [History](history.md) | earlier tool versions and the first job's start |

## Run it

```bash
pytest tests/examples/test_vecunit_cg.py                                                    # the program against cg.cg_solve, bit for bit
python -m examples.vecunit_cg.harness --root /tmp/vu_cg --through golden                   # pysim only
```

With Vitis HLS and Vivado 2025.1:

```bash
python -m examples.vecunit_cg.harness --root /tmp/vu_cg --through compare --workload steady # + csynth, XSI
python -m waveflow.vecunit.report /tmp/vu_cg
python -m tests.vecunit.xsi_units cg cg_128                                                 # the gates' csynth (hours)
pytest -m xsi tests/vecunit/test_unit_xsi.py                                                # the RTL gates
python -m examples.vecunit_cg.cg_measure --root /tmp/vu_cg_m                                # the catalogue behind timing.md
```

## Where next

- [Matched filter as a vector program](../vecunit_mf/index.md): the same unit, another program.
- [The vector unit](../../guide/dsp/vecunit/index.md): its ISA, hardware and timing.
- [Simulation speed: CG on the vector unit](../../evaluation/sim_speed/vecunit_cg.md): the same solves
  untimed, interpreted, in pysim and at RTL, by size.
