---
title: NCO and CORDIC
parent: DSP Blocks
nav_order: 6
audience: python
api: [SinCos, Nco, NcoConfig, SinCosConfig]
summary: "SinCos and Nco (waveflow.dsp.nco): angles to cos/sin, and a numerically controlled oscillator that makes a tone or rotates complex samples, S samples a cycle, by CORDIC or a quarter-wave table. Bit-exact model, pysim and code generation are built; csynth, RTL gates, timing and resource models are not yet (plans/nco_cordic.md)."
---

# NCO and CORDIC

**In progress.** The bit-exact model, the pysim kernels, the HLS bodies and their code generation are
built and tested without Vitis; Vitis C simulation, csynth, the RTL gates and the timing and resource
models are still to come. The design and its stages are in `plans/nco_cordic.md`.

## The blocks

- **`SinCos`** (`waveflow.dsp.nco.hw`): a free-running element stage, no messages. `S` unsigned angles
  (`wa` bits, in turns) a word in on `s_in`, `S` complex `(cos, sin)` samples a word out on `m_out`.
- **`Nco`**: command-response. A command (`NcoCmd`: `tx_id`, `n`, `phase0`, `dphase`, a
  continue-phase flag) is answered on `m_out` by an `NcoResp` and `n` samples, and on `m_status` by an
  `NcoStatus`. With `source=1` it makes the tone `exp(j·2π·phase)`; with `source=0` it is a mixer,
  rotating the samples on `s_data` (commands and data on two streams, as they come from different
  sources). A data burst that ends early (`TLAST_EARLY`) or an `n` not a positive multiple of `S`
  (`BAD_N`) is fatal.

`S` samples a cycle sets every port's width. `impl` is `"cordic"` or `"lut"` (a quarter-wave sine
table with a first-order correction); the mixer's `datapath` is `"cordic"` (rotate the samples,
optionally compensating the CORDIC gain) or `"multiply"` (make the tone, then a complex multiply).
The rotating kernels end in a `shift` and one quantization into their output format.

## The model and the build

`waveflow.dsp.nco.model` is the bit-exact model (`sincos`, `tone`, `rotate`, `phase_acc`) on the
fixed-point toolkit. `waveflow.dsp.nco.hls` writes the HLS side: `NcoBodyStep` copies the bodies
(`wf_nco.h`, `nco_sincos_task.h`, `nco_task.h`) and `NcoCfgStep` writes a block's configuration
struct (its types, ROMs and constants). `waveflow.dsp.nco.rtl` puts them together: `NcoCodegenStep`
generates everything before csynth, and `build_dag` adds the system steps of the block's harness:

```bash
python -m waveflow.dsp.nco.rtl <root> --block nco --s 4 --impl cordic --datapath cordic
```

## Resources

`waveflow.dsp.nco.calib` prices a configuration from csynth runs on the packaged platform
(Vitis HLS 2025.1, xczu48dr-ffvg1517-2-e at 4 ns), filed with their reports as a ledger. A measured
configuration is answered `EXACT`. Inside the measured range, the answer is `INTERPOLATED`: the
LUT/FF fit, corrected by the nearest measured point of the same structure. Otherwise it is
`EXTRAPOLATED`, with the command that measures the point. DSP and BRAM are counted, not fitted.
`SinCos.get_rm` and `Nco.get_rm` return the model, so `estimate_system` uses it.

```bash
python -m waveflow.dsp.nco.calib estimate nco s=4 datapath=cordic data_w=16 out_w=16 n_iter=12
```

## Timing

Each block's pysim loads a timing record measured at RTL for its configuration (Vivado xsim 2025.1,
xczu48dr-ffvg1517-2-e at 4 ns, the 39 configurations of `python -m waveflow.dsp.nco.timing list`).
Every span is exact on every configuration, the held-out lengths included. With `depth` the sample
loop's depth in csynth's report (all at II 1):

| block | first output | the rest |
|---|---|---|
| `SinCos` | `latency` = depth (7 to 11) after the angle | fill 0, fixed: the input paces it |
| `Nco`, mixer | the later of `latency` = depth + 1 after the data and `start` = depth + 4 to 7 after the command | fill `nwords − 1`, status 1 after |
| `Nco`, source | `start` = depth + 4 to 6 after the command | fill `nwords − 1`, status 1 after |

A configuration with no record runs on its seed, a placeholder from the structure. Build it and read
csynth's depth for a better guess, or time it: `python -m waveflow.dsp.nco.timing run <sweep dir>
<label>` on a machine with Vitis. Why `SinCos`'s fill is fixed and the mixer has two bounds is
[Pipelined bodies](../timing_model/streaming.md), *An element stage* and *Two things the first
output waits for*.
