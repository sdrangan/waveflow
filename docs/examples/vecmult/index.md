---
title: Vector multiply resource modeling
parent: Reference examples
nav_order: 21
has_children: true
example_dir: examples/vecmult
summary: "Measuring and modelling what a design costs. A free-running vector multiplier swept across its two parameters, with the measurements handed to a VitisResourceModel that predicts LUT, FF, DSP and BRAM anywhere in the space. The arithmetic is trivial on purpose — the subject is how little you have to say to get a trustworthy model: describe what the design contains, and the library picks the features, prices the device geometry and fits whatever is left."
---
# Vector multiply resource modeling

A template, not a library block: a free-running vector multiply (`z = x * y`, element-wise, 16-bit
samples) swept over its two parameters, and a `VitisResourceModel` fitted from the sweep that prices LUT,
FF, DSP and BRAM anywhere in the space. The arithmetic is trivial on purpose; what an agent copies is how
to describe what a block contains so its cost is known before synthesis, and how to sweep and fit the
rest.

## Learning objectives

1. **Describe a block's structure** (`resource_structure`: multipliers, partitioned memories, a LUT/FF
   basis read off the kernel body) and install the model on the module (`get_rm`, `add_rm`), so DSP and
   BRAM are exact before any synthesis ([the resource model](vitis_resmod.md);
   `test_dsp_prior_is_exact_on_every_point`, `test_bram_prior_is_exact_on_every_point`).
2. **Sweep a design with `sweep_cli`** (`ParamGrid`, `SweepRunner`, a `Stage`), each point's csynth
   report attributed and filed as a record ([the sweep](sweep.md);
   `test_the_committed_grid_agrees_with_the_record_store`).
3. **Fit LUT and FF and check them on points held out**, and know where the basis breaks
   ([how well it fits](resmodfit.md); `test_crossbar_basis_predicts_lut_and_ff_held_out`,
   `test_naive_linear_basis_is_not_good_enough`).
4. **Compose an estimate over a hierarchy** (`add_rm`, `compose`) and read its confidence, the weakest
   link's ([how well it fits](resmodfit.md#asking-it-for-a-point); `test_composed_confidence_is_not_exact`).

## What it computes

One firing takes a command and both operands on one stream, and answers on another:

```text
s_in:   [ cmd(tx_id, n) | x_0 .. x_{n-1} | y_0 .. y_{n-1} ]
z_out:  [ z_0 .. z_{n-1} | resp(tx_id) ]
```

| parameter | what it sets |
|---|---|
| `dwid` | the stream word width: `LW = dwid / 16` lanes, `LW` multipliers |
| `vlen` | the compile-time bound on the buffer: its BRAM |
| `n` | the runtime length in the command: no area, but a ragged final beat (the `LW^2` term) |

`x` and `y` share one port, so the kernel buffers `x` while `y` streams past, and reads the buffer `LW`
samples a cycle for II=1. That forces a cyclic `ARRAY_PARTITION` into `LW` banks: the interface, not the
arithmetic, is what makes the buffer and its cost. The [block diagram](diagram.html) is the module.

## Driving it

```bash
python -m examples.vecmult.vecmult_build --list-steps
#   vecmult_source -> pysim -> codegen_dut -> csim -> csynth -> resources
```

`csynth` consumes the `csim` verdict: a C++ body that disagrees with the Python golden never reaches
synthesis, so never contributes a measurement. There is no RTL step: the counters are settled at
csynth, so the example checks function (csim) and cost (csynth), not cycles.

## Measured

csynth estimates, `xc7z020clg484-1` at 100 MHz, 16-bit samples, the 16 points of `GRID`
(`examples/vecmult/vecmult_corpus.py`; the records in `examples/vecmult/calib/platforms/zynq7020_vecmult`
do not name the tool version):

| `vlen` | `dwid` 32 (LW 2) | 64 (LW 4) | 128 (LW 8) | 256 (LW 16) |
|---|---|---|---|---|
| 512 | 964 / 415 / 2 / 2 | 1,370 / 593 / 4 / 4 | 2,622 / 1,390 / 8 / 8 | 7,084 / 3,755 / 16 / 0 |
| 1024 | 964 / 417 / 2 / 2 | 1,370 / 595 / 4 / 4 | 2,622 / 1,393 / 8 / 8 | 6,956 / 3,618 / 16 / 16 |
| 4096 | 964 / 421 / 2 / 4 | 1,370 / 599 / 4 / 4 | 2,622 / 1,399 / 8 / 8 | 6,956 / 3,622 / 16 / 16 |
| 16384 | 964 / 425 / 2 / 16 | 1,370 / 603 / 4 / 16 | 2,622 / 1,405 / 8 / 16 | 6,956 / 3,626 / 16 / 16 |

Each cell is LUT / FF / DSP / BRAM_18K. At `vlen = 512`, `LW = 16` the banks are too shallow for a block
and land in LUTRAM (BRAM 0).

<!-- records:begin -->
**Records:** [`examples/vecmult/calib/platforms/zynq7020_vecmult/`](https://github.com/sdrangan/waveflow/tree/main/examples/vecmult/calib/platforms/zynq7020_vecmult).
<!-- records:end -->

## Estimating a configuration not measured

`elaborate(VecMult, {...})`, then `top.add_rm(platform)` and `compose(top)`:

- **DSP**: `LW`, one multiply a lane. Exact, with nothing measured.
- **BRAM**: `LW` banks of `ceil(vlen / LW)` entries, each rounded up to the device's blocks, or LUTRAM
  when shallower than a block. Exact, with nothing measured.
- **LUT, FF**: fitted on the basis `LW`, `LW^2`, `LW^2 log2 LW`. LUT exact on all 16 points held out;
  FF 1.7% worst in-regime, 3.5% at the LUTRAM corner.
- The fit holds on this device and inside the grid's `LW` range; another part is refused
  (`test_get_rm_refuses_a_platform_on_a_different_device`).

## Using it

Copy `examples/vecmult/` and change:

- the arithmetic: the `MULT` loop in `vec_mult_task.h` and `golden()` in `vecmult.py`;
- `resource_structure()` in `vecmult.py`: the multipliers, memories and basis your body contains;
- the grid in `vecmult_sweep.py`, chosen to separate the regimes your block has;
- then run the sweep, publish the records (`waveflow_calib publish ...`) and refit.

## The pages

| page | answers |
|---|---|
| [The module](vecmult.md) | the standalone `FreeRunMod`, its ports, the command/response protocol |
| [The kernel](kernel.md) | the hand-written task: why it buffers, why it partitions, the ragged final beat |
| [Testbench](testbench.md) | the pysim golden and the csim twin check, from one set of vectors |
| [DUT codegen](codegen_dut.md) | one leaf lowered to an `ap_ctrl_none` top; the files in `include/` |
| [Testbench codegen](codegen_tb.md) | what is generated for the csim rung and what is not |
| [The resource model](vitis_resmod.md) | what `VitisResourceModel` does, the terms it asks for, what it predicts with nothing measured |
| [The sweep](sweep.md) | the sweep script, 16 points through the DAG, the committed corpus |
| [How well it fits](resmodfit.md) | the model against held-out points, and why it is built this way |

## Run it

```bash
python -m examples.vecmult.vecmult_build --through pysim        # no toolchain, seconds
python -m examples.vecmult.vecmult_build --through resources    # needs Vitis, ~40 s
python -m examples.vecmult.vecmult_sweep                        # the 16-point grid, ~15 min
pytest tests/examples/test_vecmult.py                           # the model gates, no toolchain
```

See also [Resource models](../../guide/resource_model/) and [Sweeping a design](../../guide/build/sweep.md).
