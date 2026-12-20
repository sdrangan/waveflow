---
title: A matched filter as a vector program
parent: Examples
nav_order: 6.5
has_children: true
example_dir: examples/vecunit_mf
summary: "A multi-antenna matched filter, Y[i, j] = conj(X[i]) · R[i, j], written as a program for Waveflow's programmable vector unit (VecUnit) instead of as a kernel: antennas on lanes, samples as elements strip-mined in chunks of VLMAX, the reference broadcast from member 0 and conjugated in the multiply. The same RTL template as CG at another build configuration, bit-exact with a NumPy golden in the interpreter, in pysim and at RTL. What it measures is the price of programmability on a streaming kernel: at VLMAX 64 a frame takes 1,464 cycles against 1,152 input words (1.27x its input floor; 53 DSP, 40 BRAM_18K; Vitis 2025.1, xczu48dr, 4 ns), the execute task binding; a sweep over VLMAX, lanes and word width shows short chunks pay the execute task's fixed costs (3.08x at VLMAX 16) and long ones reach the loader (1.12x at VLMAX 256). pysim, timed by the unit's calibration on the CG build, is 3 to 6% long where the execute task binds and 11% short where the loader does: a model that does not transfer between builds, measured."
---

# A matched filter as a vector program

A receiver with several antennas correlates what each antenna heard with a known reference, sample by
sample in the frequency domain:

$$
Y[i, j] = \overline{X[i]} \cdot R[i, j], \qquad i \text{ over the samples of a frame}, \; j < n_{rx} \text{ over the antennas}.
$$

Here it is not a kernel but a **program**: three short instruction streams for
[Waveflow's vector unit](../../guide/dsp/vecunit/index.md), the same RTL template that runs
[CG](../vecunit_cg/index.md), built with longer vectors.

**Why it is worth reading.** A programmable unit trades cycles for not writing hardware. This example
measures that trade on the case least kind to it, a stream with almost no arithmetic per word. For a
**user**, it answers how close a program gets to the input's own rate (1.27 times at the default
build) and which build parameter moves it. For an **agent**, it is the reference for mapping a
streaming kernel onto the unit -- lanes, elements, strip-mining, the broadcast and conjugate operand
forms -- for finding which of the unit's three tasks binds a frame from the program alone, and for
checking a calibrated timing model on a build it was not fitted on.

The matched filter's timing **does not depend on the data**: a frame takes the same cycles whatever the
samples. It depends on the frame's shape -- the antennas and the chunk length -- and on the build, and
those are what its workloads and its sweep vary.

## What you will learn

1. **Write a streaming kernel as a vector program**: antennas on lanes, samples as elements, a frame
   strip-mined in chunks of `VLMAX`, one reference reused across every lane by the broadcast and
   conjugate forms -- bit-exact with the golden ([architecture](architecture.md#the-program);
   `test_matched_filter_is_bit_exact`, `test_pysim_unit_equals_the_interpreter`).
2. **Find which task binds a frame from its program**: the input floor, the loader, the store and the
   execute task's bound, checked against the RTL ([RTL](rtl.md#which-task-binds); `test_job_bounds`,
   `test_xsi_matched_filter_unit`).
3. **Choose a build from a sweep at RTL**: `VLMAX` sets whether the execute task's fixed costs or the
   loader bind, lanes and word width what they cost ([timing at RTL](timing.md);
   `python -m examples.vecunit_mf.mf_measure`).
4. **Check a calibrated model on a build it was not fitted on**: pysim, timed by the CG build's
   calibration, is 3 to 6% long where the execute task binds and 11% short where the loader does
   ([calibration](calibration.md)).

## Results

| metric | value | part, clock | tool |
|---|---|---|---|
| exactness | bit-exact with the golden: interpreter, pysim, RTL (64- and 128-bit words) | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| a frame of 256 samples at 8 antennas, `VLMAX 64`, `L 4` | 1,464 cycles, 1.27× the 1,152-word input floor; the execute task binds | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| the same, `VLMAX 16` / `VLMAX 256` / `L 8` | 3.08× / 1.12× / 1.15× the floor | xczu48dr, 250 MHz | xsim, Vitis 2025.1 |
| resources, `VLMAX 64`, `L 4` | 53 DSP, 40 BRAM_18K, 45,053 FF, 71,809 LUT; estimated clock 3.12 ns | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 |
| pysim against RTL, a frame | 1,509 against 1,464 cycles (+3.1%); +3.1 to +5.6% where the execute task binds, −10.6 to −10.8% where the loader does | xczu48dr, 250 MHz | pysim, xsim 2025.1 |

Every number with its source is on [Results](results.md).

## The design

The unit's three tasks -- load, execute, store -- run concurrently, joined by queues of blocks; the
host sends each a program and the loader the data. The [block diagram](diagram.html) is drawn from
`MfVecUnit`; the [timeline](timeline.html) is a pysim run of four frames, a lane per stream and queue.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | the matched filter, how it maps onto lanes and elements, the parameters |
| [Workload](workload.md) | the frames each workload runs and what each exercises |
| [Golden](golden.md) | the golden on stored integers, the formats, saturation |
| [Architecture](architecture.md) | the unit's three tasks, the three programs, the build |
| [Interfaces](interfaces.md) | the unit's streams, one frame as one job |
| [pysim](pysim.md) | the unit in its harness against the interpreter, a run's timeline |
| [RTL](rtl.md) | the generated HLS, synthesis, RTL against pysim, the input floor and which task binds |
| [Timing at RTL](timing.md) | the sweep over antennas, `VLMAX`, lanes and word width |
| [Calibration](calibration.md) | where the unit's timing comes from, and how far it carries to this build |
| [Results](results.md) | every number with its part, clock and tool version; what is open |

## Run it

```bash
pytest tests/examples/test_vecunit_mf.py                                  # the program and pysim, bit for bit
python -m examples.vecunit_mf.harness --root /tmp/vu_mf --through golden  # pysim in its harness
python -m examples.vecunit_mf.mf_timeline                                 # the pysim timeline
```

With Vitis HLS and Vivado 2025.1:

```bash
python -m examples.vecunit_mf.harness --root /tmp/vu_mf --through compare --workload steady
python -m waveflow.vecunit.report /tmp/vu_mf                              # cycles, bounds, resources
python -m tests.vecunit.xsi_units mf                                      # the gates' csynth (hours)
pytest -m xsi tests/vecunit/test_unit_xsi.py                              # the RTL gates
python -m examples.vecunit_mf.mf_measure --root /tmp/vu_mf_m              # the sweep: 12 runs, 5 builds
```

## Where next

- [CG as a vector program](../vecunit_cg/index.md): the same unit on an iterative solver, short vectors
  and compute-bound.
- [The vector unit](../../guide/dsp/vecunit/index.md): its ISA, architecture and timing.
- [Simulation speed: the matched filter](../../evaluation/sim_speed/vecunit_mf.md): a frame run four
  ways, from the golden to the RTL.
