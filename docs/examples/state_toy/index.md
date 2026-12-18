---
title: State that survives at RTL
parent: Reference examples
nav_order: 5.5
example_dir: examples/state_toy
summary: "The smallest design that needs state across firings, checked at RTL: StateAccum, a FreeRunMod with an HwState accumulator declared by add_state, keeps a per-lane running total of 4 x 32-bit vectors. Fed five all-ones vectors it must emit 1, 2, 3, 4, 5; a static that reset sweeps would emit 1, 1, 1, 1, 1 and still csynth. pysim, the system flow (csynth, XSI, compare) and the hand-written hook body state_accum_accumulate_impl.cpp; Vitis HLS / xsim 2025.1, xc7z020 at 100 MHz."
---

# State that survives at RTL

## Learning objectives

1. **Declare state that outlives a firing** with `HwState` and `add_state`, and pass it to a
   `@synthesizable` hook, so the generated task body holds it as a `static` array
   ([HwState](../../guide/memory/hwstate.md); `test_pysim_accumulates_across_firings`).
2. **Write the hook's HLS body by hand** against its Python twin: the state arrives as a pointer, and
   writes through it land in the caller's `static` (`state_accum_accumulate_impl.cpp`;
   `test_rtl_recording_matches_pysim`).
3. **Choose a gate whose failure is loud**: all-ones input, so persisting state gives `1..5` and lost
   state gives `1,1,1,1,1`, not an off-by-one (`test_rtl_state_persists_across_firings`).

## What it shows

The [block diagram](diagram.html) is drawn from `StateAccumSystem`.

State across firings of a free-running kernel, declared rather than captured: `StateAccum` reads one
`Vec4` a firing, adds it into `total` (an `HwState` of `AccArray`, `cpp_storage="raw"`, so it lowers to
`ap_uint<32> total[4]`) and writes the total. Only an RTL run can say the `static` survives between
firings of the `hls::task`; csynth accepts either outcome.

## The files

| file | what to copy from it |
|---|---|
| `examples/state_toy/state_toy.py` | `StateAccum`: `HwState(AccArray())`, `add_state`, a `@synthesizable` hook taking `HwState`; `StateAccumTB` and `StateAccumSystem` (`GraphSystem`); `expected_words` |
| `examples/state_toy/state_accum_accumulate_impl.cpp` | the hand-written hook body: `total` as `ap_uint<32> total[4]`, unrolled lane loop, `#pragma HLS INLINE` |
| `examples/state_toy/state_toy_system_build.py` | the system flow: `add_system_steps` from csynth to compare, and `check_xsi` (the 1..5 golden) |
| `examples/state_toy/state_accum.tcl` | the csynth script (`xc7z020clg484-1`) |

## The trap

An initialized `static` that `ap_rst` sweeps, or state that never persists, csynths exactly like the
right design: the trap is invisible until RTL. No explicit initializer is emitted (statics are zero
at start), which keeps the declaration out of `config_rtl -reset`'s initialized-static category. The
test that catches a regression is `test_rtl_state_persists_across_firings`, which requires the totals
to climb 1 to 5.

## Checked by

| test | level |
|---|---|
| `test_pysim_accumulates_across_firings`, `test_scenario_is_all_ones`, `test_the_system_runs_the_same_golden` | pysim |
| `test_rtl_state_persists_across_firings`, `test_rtl_recording_matches_pysim` (`-m xsi`) | csynth and XSI, Vitis HLS / xsim 2025.1, xc7z020 at 100 MHz |

All in `tests/examples/test_state_toy.py`. The larger design with state across firings is the
[block FIR](../firblock/index.md).

## Run it

```bash
python -m pytest tests/examples/test_state_toy.py -m "not xsi"             # pysim
python -m examples.state_toy.state_toy                                     # generate the DUT: task body, top, csynth TCL
python -m examples.state_toy.state_toy_system_build --synth check          # csynth, XSI, compare
python -m pytest tests/examples/test_state_toy.py -m xsi
```
