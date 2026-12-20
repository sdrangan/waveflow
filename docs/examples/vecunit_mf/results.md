---
title: The matched filter's results
parent: A matched filter as a vector program
nav_order: 10
---

# Results

Every number the example quotes, with where it comes from. Measured numbers are on the xczu48dr at
250 MHz (4 ns), with Vitis HLS 2025.1 and Vivado xsim 2025.1, from `examples/vecunit_mf/measured.json`
(written by `python -m examples.vecunit_mf.mf_measure`).

## Exactness

| | value | source |
|---|---|---|
| the interpreter against the golden | bit-exact: 3, 4, 7, 8 antennas; 5, 32, 37 samples; both pass orders | `test_matched_filter_is_bit_exact` |
| saturation | full-scale inputs saturate `Y`, still exact | `test_saturation_is_exercised` |
| pysim against the interpreter | bit-exact, `test` and `steady`, 64- and 128-bit words | `test_pysim_unit_equals_the_interpreter` |
| RTL against pysim | bit-exact, 64- and 128-bit words; every run of the sweep | `test_xsi_matched_filter_unit` (128-bit: recorded, gated until 2026-12-20) |

## Cycles

| build (`steady`, 8 antennas unless named) | RTL, a frame | input floor | binds | source |
|---|---|---|---|---|
| `VLMAX 64`, `L 4`, 64-bit | 1,464 (1.27×) | 1,152 | execute | xsim |
| `VLMAX 64`, `L 4`, 64-bit, 4 or 1 antennas | 1,148 | 640, 256 | execute | xsim |
| `VLMAX 64`, `L 4`, 128-bit, 8 or 1 antennas | 1,464, 1,148 | 576, 128 | execute | xsim |
| `VLMAX 16`, `L 4`, 64-bit | 888 (3.08×) | 288 | execute | xsim |
| `VLMAX 256`, `L 4`, 64-bit | 5,167 (1.12×) | 4,608 | load | xsim |
| `VLMAX 64`, `L 8`, 64-bit | 1,327 (1.15×) | 1,152 | load | xsim |
| instructions a chunk | `5 + 3·ceil(nrx / L)`: 11 at 8 antennas on 4 lanes | | | `test_instruction_count_and_assembly` |

## Resources

| build | LUT | FF | DSP | BRAM_18K | source |
|---|---|---|---|---|---|
| `VLMAX 64`, `L 4`, 64-bit | 71,809 | 45,053 | 53 | 40 | csynth |
| `VLMAX 64`, `L 4`, 128-bit | 71,718 | 45,000 | 53 | 40 | csynth |
| `VLMAX 16`, `L 4`, 64-bit | 71,765 | 46,132 | 53 | 24 | csynth |
| `VLMAX 256`, `L 4`, 64-bit | 71,991 | 45,557 | 53 | 40 | csynth |
| `VLMAX 64`, `L 8`, 64-bit | 116,238 | 76,412 | 101 | 77 | csynth |

Estimated clock 3.12 to 3.14 ns on every build, against 4 ns.

## pysim against RTL

| build | RTL | pysim | difference | source |
|---|---|---|---|---|
| `VLMAX 64`, `L 4` | 1,464 | 1,509 | +3.1% | `measured.json`; `python -m examples.vecunit_mf.mf_timeline` |
| `VLMAX 16`, `L 4` | 888 | 938 | +5.6% | `measured.json` |
| `VLMAX 64`, `L 8` | 1,327 | 1,187 | −10.6% | `measured.json` |
| `VLMAX 256`, `L 4` | 5,167 | 4,608 | −10.8% | `measured.json` |

Simulation speed -- a frame run as the golden, the interpreter, pysim and the RTL, 256 to 16,384
samples -- is measured in [Simulation speed: the matched filter](../../evaluation/sim_speed/vecunit_mf.md).

## What is open

- **The timing does not transfer between builds.** pysim is 3 to 6% long where the execute task binds
  and about 11% short where the loader does ([Calibration](calibration.md)). A timing that takes each
  build's loop schedule from csynth, and a loader that charges a single-column block a value a cycle,
  would close it.
- **No gate holds the cycles.** The RTL gates check exactness; the cycle counts are recorded in
  `measured.json` by `mf_measure`, not asserted by a test.
- **Only csynth's estimates**: the builds have not been placed and routed.
- **No RTL timeline.** The [timeline](timeline.html) is pysim's; the RTL's trace is read by
  `report.trace_report` into numbers, not drawn beside it.
