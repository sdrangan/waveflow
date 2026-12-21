---
title: NCO and CORDIC
parent: DSP Blocks
nav_order: 6
audience: python
api: [SinCos, Nco, NcoConfig, SinCosConfig, NcoCmd, NcoJob]
snippets: run
summary: "SinCos and Nco (waveflow.dsp.nco): cos/sin of a stream of angles; a numerically controlled oscillator that makes a tone or mixes complex samples by a frequency offset (frequency translation, down-conversion, frequency-offset correction), S samples a cycle, by CORDIC or a quarter-wave table. A library block: bit-exact model, pysim, HLS, RTL gates, and timing and resource records at 39 configurations on the xczu48dr platform (Vitis 2025.1). How to set the frequency, choose a configuration from its accuracy and cost, and drive it in a harness."
---

# NCO and CORDIC

`waveflow.dsp.nco` is a library block: use it rather than writing your own sin / cos, oscillator or
mixer. It has a bit-exact model, a pysim kernel, its HLS body, RTL gates (`tests/dsp/nco/test_xsi.py`)
and timing and resource records on the packaged platform (`xczu48dr`, 4 ns, Vitis HLS / Vivado 2025.1).
The design is in `plans/nco_cordic.md`; the worked example is [`examples/nco`](../../examples/nco/index.md).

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

## Setting the frequency

A phase is a `wp`-bit unsigned word in turns (`wp` = 32 by default: `2**32` is one turn). The sample
rate is `S` times the clock, so at 250 MHz with `S = 4` it is 1 GS/s. A tone at `f` steps
`dphase = round(f / fs * 2**32)` a sample, and a negative frequency is its two's complement,
`-dphase % 2**32`. The resolution is `fs / 2**32`, about 0.23 Hz at 1 GS/s.

The mixer multiplies by `exp(+j·2π·phase)`: it moves a signal **up** by the command's frequency. To
bring a signal at `+f` down to DC, command `-f`. A command's samples start at `phase0`, or, with
`flags = CONTINUE_PHASE`, where the last command left off, so a tone split over several commands has no
phase jump.

Here a mixer at `S = 4` (table and multiply) brings a tone at +31.25 MHz to DC, in its harness. pysim
is checked word for word against the model, and the result is a constant at the input's amplitude:

```python
import numpy as np

from waveflow.dsp.nco import model as m
from waveflow.dsp.nco.hw import Nco, NcoJob, nco_expected, nco_stimulus
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp

S, FS = 4, 4 * 250e6                       # 4 samples a cycle at 250 MHz: 1 GS/s
f = 31.25e6
dphase = round(f / FS * 2**32)
mixer = Nco(name="mix", sim=Simulation(), s=S, impl="lut", datapath="multiply")

# The input: a tone at +f, at half scale, in the mixer's data format (Q1.15).
x, _ = m.tone(0, dphase, 256, mixer.cfg)
x = cx.make_complex(cx.re_of(x) // 2, cx.im_of(x) // 2, mixer.cfg.data_fmt)
jobs = [NcoJob(tx_id=1, n=256, dphase=-dphase % 2**32, data=x)]     # -f: down to DC

sysm = harness(mixer, workload=nco_stimulus(mixer, jobs))
sysm.run()
got, want = sysm.stand_ins["m_out"].words, nco_expected(mixer, jobs)["m_out"]
assert len(got) == len(want) and all(np.array_equal(a, b) for a, b in zip(got, want))

y, _ = m.rotate(x, 0, -dphase % 2**32, mixer.cfg)
z = fp.to_float(cx.re_of(y), mixer.cfg.out_fmt) + 1j * fp.to_float(cx.im_of(y), mixer.cfg.out_fmt)
print(f"|z| {abs(z).min():.4f} to {abs(z).max():.4f}, phase spread {np.ptp(np.angle(z)):.5f} rad")
```

```text
|z| 0.5000 to 0.5000, phase spread 0.00006 rad
```

`NcoJob` is one command as intended (its data, and for a test a shorter `sent` for a burst that ends
early); `nco_stimulus` and `nco_expected` turn a list of them into the harness's input bursts and the
golden. In a design, the commands come from whatever schedules the frequency (a host's queue, a
controller kernel) and the data from the stream being mixed.

## Choosing a configuration

**Accuracy** (the model on every one of the `2**18` angles, Q1.15 output; a step is one LSB,
`2**-15`):

| core | max error | rms |
|---|---|---|
| CORDIC, `n_iter` 8 / 10 / 12 / 14 / 16 / 18 | 256 / 64 / 16.4 / 4.5 / 1.52 / 0.78 steps | 0.50 at 16 |
| table, `lut_addr` 10 (two guard bits) | 0.72 steps | 0.30 |

The CORDIC's error is about `2**(16 - n_iter)` steps plus rounding: `n_iter = 16` suits a 16-bit output.
A tone's spurious-free dynamic range is set by the angle bits read, about `6.02·wa` dBc whichever core
(`wa` 12 / 14 / 18: 72 / 84 / 108 dBc), because the phase is truncated to `wa` bits with no dither.
Both mixer datapaths are within 2 steps of floating point.

**Cost** (csynth, Vitis HLS 2025.1, xczu48dr at 4 ns; all at II 1, so `S` samples every cycle):

| configuration | LUT | FF | DSP | BRAM_18K | clock (ns) |
|---|---|---|---|---|---|
| `SinCos`, table, `S` 1 | 529 | 337 | 3 | 1 | 2.740 |
| mixer, table + multiply, `S` 1 | 1269 | 1089 | 6 | 1 | 3.392 |
| mixer, CORDIC, `n_iter` 14, `S` 4 | 14811 | 5914 | 8 | 0 | 2.742 |
| source, table, `S` 4 | 2217 | 1672 | 12 | 4 | 2.740 |

The table with the multiply datapath is the cheapest in logic, by a factor of about 4 against CORDIC,
and spends DSPs and a BRAM a lane on it. CORDIC uses no BRAM, and DSPs only for its gain compensation
(`gain_comp = 0` removes them, and leaves the gain `K ≈ 1.65` on the result). Its cost grows with
`n_iter` and `S`. Price any other configuration with `Nco.get_rm` (or `estimate_system`), as
*Resources* says below.

**Latency** is the sample loop's depth, 7 to 15 cycles over the measured configurations (*Timing*).

## Beside the RF converters

The RFSoC's data converters have a mixer of their own in hard logic, set by register
([RF data converters](../rf/rfdc/index.md)). Use that one for a fixed tuning. Use `Nco` when the
frequency changes per command, when its phase must continue from one burst to the next, when the
mixing happens on samples already in the fabric (a channel split off, a correction estimated from the
signal), or for a tone generated in the fabric for a DAC.

## The model and the build

`waveflow.dsp.nco.model` is the bit-exact model (`sincos`, `tone`, `rotate`, `phase_acc`) on the
fixed-point toolkit. `waveflow.dsp.nco.hls` writes the HLS side: `NcoBodyStep` copies the bodies
(`wf_nco.h`, `nco_sincos_task.h`, `nco_task.h`) and `NcoCfgStep` writes a block's configuration
struct (its types, ROMs and constants). `waveflow.dsp.nco.rtl` puts them together: `NcoCodegenStep`
generates everything before csynth, and `build_dag` adds the system steps of the block's harness:

```bash
python -m waveflow.dsp.nco.rtl <root> --block nco --s 4 --impl cordic --datapath cordic
```

The RTL gates are five configurations (`tests/gates/nco/gates.py`), built by
`python -m waveflow.scripts.xsi_prereqs --only nco` and run with `pytest tests/dsp/nco -m xsi`: the
RTL's recordings equal pysim's, word for word, and each gate's last cycle is pinned.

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
