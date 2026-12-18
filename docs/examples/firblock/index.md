---
title: Block FIR with state
parent: Reference examples
nav_order: 5
has_children: true
example_dir: examples/fir_block
summary: "State across firings, the pattern: a block FIR that carries two things from one firing to the next with different lifetimes -- the coefficients, loaded once by LOAD_TAPS, and the tail of the previous block -- both declared with add_state and a reset path. In fixed point with a derived accumulator, as a four-module composite, with two hand-written HLS bodies (serial and lane-unrolled) for one specification, a stateless golden with falsification tests, the RTL gate under XSI, and a resource model fitted from a 24-point sweep."
---
# Block FIR with state

## Learning objectives

1. **Give a module memory between firings with `add_state`**: state loaded once and held (the taps),
   state carried to the next firing (the tail), each with a declared reset path, and check that it
   survives at RTL ([cross-firing state](state.md), [RTL simulation](rtlsim.md);
   `test_carry_is_the_previous_block_tail`, `test_rtl_matches_golden_across_reload_and_carry`).
2. **Prove a stateful gate can fail**: a stateless golden over the whole signal, and one falsification
   test per kind of state that breaks it on purpose ([testbench](testbench.md);
   `test_broken_carry_fails_the_gate`, `test_broken_tap_reload_fails_the_gate`).
3. **Write two HLS bodies for one specification** -- one output an iteration, or a lane an iteration --
   selected by a compile-time parameter and held to one golden ([the two kernels](kernels.md);
   `test_both_realizations_share_one_golden`, `test_realization_selects_the_task_body_and_its_throughput`).
4. **Keep every stage's token path uniform across opcodes**, so a command with no output still issues a
   zero-length transfer and completes ([module overview](firblock.md);
   `test_load_taps_writes_nothing_but_still_completes`).

## What it shows

A block FIR, `y[i] = sum_k h[k] x[i-k]`, filtered one block a command. `LOAD_TAPS` loads the
coefficients; each `FILTER` needs the previous block's last `T-1` samples. Both are storage the module
owns, declared with [`add_state`](../../guide/memory/hwstate.md), in one fixed-point format with the
accumulator derived from the [format algebra](../../guide/schema/python/fixpoint.md). Four modules in a
composite ([block diagram](diagram.html)); the compute stage has a serial and an unrolled body.

## The files

| file | what to copy from it |
|---|---|
| `examples/fir_block/fir_block.py` | `add_state` for the taps and the tail, the derived accumulator format, the four-module composite, `unroll_lane` choosing the body |
| `examples/fir_block/fir_compute_serial_task.h` | the serial body: a delay line seeded from the tail, one output an iteration |
| `examples/fir_block/fir_compute_unroll_task.h` | the lane-unrolled body: a whole lane of outputs an iteration |
| `examples/fir_block/fir_cmd_rx_task.h` | the command split into a descriptor per opcode |
| `examples/fir_block/fir_block_sim.py` | the scenario writer and the stateless golden |
| `examples/fir_block/fir_block_build.py`, `fir_block_system_build.py` | the build DAG: pysim, codegen, csynth, the RTL run |
| `examples/fir_block/fir_block_resource.py`, `fir_block_sweep.py`, `fir_block_corpus.py` | the resource model, the sweep and its committed results |

## The trap

**The seed of the delay line.** Each iteration shifts before it accumulates, so the seed is the state at
the top of the first iteration, one index off the invariant at multiply time (`dline[j] = carry[NTAP-2-j]`,
not `carry[NTAP-1-j]`). The wrong seed synthesizes and passes the first block, which starts from zeros;
only the second block's first samples are wrong ([the two kernels](kernels.md#the-seeding-rule)).
`test_carry_is_the_previous_block_tail` in pysim and `test_rtl_matches_golden_across_reload_and_carry` at
RTL catch it.

**A firing with no output.** `LOAD_TAPS` writes nothing. If the write side skips it, the completion
never lands and the pipeline wedges, which from outside looks like a run that ended.
`test_load_taps_writes_nothing_but_still_completes` catches it.

## Checked by

- pysim: `tests/examples/test_fir_block.py` -- the global convolution across reloads and carries, both
  realizations against one golden, sample widths, and the two falsification tests.
- RTL: `tests/examples/test_fir_block_xsi.py` (`-m xsi`) -- csynth, the RTL under XSI against the golden
  and word for word against pysim (`test_rtl_recordings_match_pysim`).
- Resources: `tests/examples/test_fir_block_resource_fit.py` -- the DSP prior reproduces every measured
  point with nothing fitted; the LUT and FF fit held out (9.8% and 7.1% mean leave-one-out error), from a
  24-point sweep on the zynq7020 at 100 MHz ([the sweep](resource_fit.md)).

## The pages

| page | answers |
|---|---|
| [Module overview](firblock.md) | the filter, the four stages, one leaf with two opcodes, the uniform token path |
| [Cross-firing state](state.md) | the two flavours, `add_state`, where the `static` lands, the reset path |
| [Fixed point](fixedpoint.md) | one format, the derived accumulator, `fixed_sum` for the window |
| [Python](python.md) | the command and descriptor split, samples against words, the composite |
| [Testbench (Python)](testbench.md) | the stateless golden and the falsification tests |
| [The two kernels](kernels.md) | the serial and unrolled bodies, the delay line, the seeding rule |
| [DUT codegen](codegen_dut.md) | the composite top, how `unroll_lane` selects a body, storage from `add_state` |
| [RTL simulation](rtlsim.md) | the generated harness, both realizations at RTL against one golden |
| [Resource models](resource_model.md) | the DSP prior, the BRAM prior, the LUT and FF fit, composing the estimate |
| [The sweep and its results](resource_fit.md) | 24 syntheses, where each model held |

## Run it

```bash
python -m examples.fir_block.fir_block_build --through pysim
pytest tests/examples/test_fir_block.py
python -m examples.fir_block.fir_block_system_build            # csynth and the RTL (Vitis, Vivado)
pytest -m xsi tests/examples/test_fir_block_xsi.py
python -m examples.fir_block.fir_block_sweep --dry-run         # the resource sweep's grid, no Vitis
```
