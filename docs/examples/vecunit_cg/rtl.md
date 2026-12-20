---
title: CG on the vector unit at RTL
parent: CG as a vector program
nav_order: 7
---

# RTL

Every number on this page is measured with Vitis HLS and Vivado xsim 2025.1 on the xczu48dr at 4 ns.

## The HLS bodies

None is the example's own. The unit's generated HLS (`waveflow/vecunit/hls.py` on
`waveflow/build/vecunit_core.h`) is specialised by the configuration into a header,
`wf_vecunit_<hash>.h`: the formats, the register file's groups and banks, the queues. CG's build is
one such header; the matched filter's is another, from the same sources.

## Synthesis

csynth's estimate of the whole unit, `steady` build (`examples/vecunit_cg/measured.json`):

| build | LUT | FF | DSP | BRAM_18K | estimated clock |
|---|---|---|---|---|---|
| `L` 4, 64-bit | 82,960 | 61,310 | 53 | 40 | 3.102 ns |

Every build meets 4 ns; the other widths and lane counts are on [Timing at RTL](timing.md#resources).

## RTL against pysim

The build DAG's `compare` step runs the unit's harness in XSI and compares every output burst with
pysim's, word for word: `test_xsi_cg_unit` (`tests/vecunit/test_unit_xsi.py`, `-m xsi`) on the `test`
workload (the 128-bit build was gated by `test_xsi_cg_unit_128` until 2026-12-20; it is recorded below).
Every run in `measured.json` -- fifteen runs over
four builds -- is recorded exact. pysim's job intervals are within 0.0 to 0.4% of the RTL's on every
steady workload and build ([Calibration](calibration.md)).

## Against the dedicated kernel

The retired `CgVectorUnit` runs the same arithmetic as dedicated hardware: the loop, the three passes a
column group and the two guarded divides in its HLS body. On the same formats (`W12g8`), part, clock
and tool, the `steady` workload:

| | cycles a job | LUT | FF | DSP |
|---|---|---|---|---|
| `CgVectorUnit` (rx, load, core, store) | 3,581 | 21,464 | 11,914 | 52 |
| vector unit, CG program | **3,447** (0.96×) | 82,960 | 61,310 | 53 |

The program is 4% faster because it runs each kind of work across the eight column groups as one
pipelined run, and the eight divides of a kind side by side, where the dedicated core's loop order
serializes them. The price is resources: the fused execute loop, four pipelined dividers (one a lane),
and the run decode. The `CgVectorUnit` row is the bench of `tests/linalg/legacy/test_cg_vector_unit.py`,
its four tasks' csynth estimates summed (`measured.json`, `cg_vector_unit`).

## What only RTL found

**Decoding is the largest share of a job.** csynth's schedule puts the decode loop at II 14 a pass and
the loop that delivers a pass's reductions at II 3: about 17 cycles a pass, 44% of a steady job. pysim
charges it once calibrated, but only the RTL's schedule says where it comes from
([Timing at RTL](timing.md#where-the-execute-tasks-time-goes)).
