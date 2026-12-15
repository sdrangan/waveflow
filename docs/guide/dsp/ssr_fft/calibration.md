---
title: Measuring an SSR FFT configuration
parent: The SSR FFT
grand_parent: DSP Blocks
nav_order: 6
audience: python
api: [SsrFft, SsrFftCalibStep, calibrate, chain_depths, task_latency]
summary: "SsrFft's timing on a calibration platform: one record per configuration (L, direction, inverse, reorder, lanes, commutator), keyed by its build parameters, holding the traced hop of every task and csynth's estimate and resources. The task latencies (pysim tasks and flat) and the word chain's depths (pysim words) both come from those hops. The packaged xczu48dr platform's configurations; how to measure another one (a command, a function, a build step); what is refused."
---

# Measuring a configuration

`SsrFft`'s interval needs no measurement: it is `L/R + g` by construction. Its latency is a few cycles
off the analytic sum, because csynth chooses each stage's pipeline depth (3 to 5 cycles,
[Timing](timing.md)). So the exact numbers are **measured once per configuration** and filed on a
calibration platform: the platform says "measured with Vitis 2025.1 on xczu48dr at 250 MHz". A design that
uses the FFT looks the numbers up and does not measure the FFT again.

## The record

A configuration is the FFT's build parameters: `L`, the formats, `reorder`, `lanes`, `inverse`, `direction`
and `commutator`. `pysim` changes no hardware, so it is not part of the key. Each configuration has one
module record on the platform, `modules/ssr_fft-<key>/timing/records.jsonl` (`waveflow/dsp/ssr_fft/calib.py`).
Its payload holds:

| field | what |
|---|---|
| `hops` | from a traced run of two frames back to back: each internal channel's first write less the one before it, and the two boundary hops (`s_in`'s first beat to the first channel; the last channel to `m_out`'s first beat) |
| `task_latency` | each task's pysim latency, from its hop: `hop - 1`, or `hop - 2` for the input task; with `reorder="sob"` the reader's less the writer's block fill (`L/R - 1`), which the pysim writer already charges |
| `csynth` | the top's estimated clock and resources (`bram_18k`, `uram`, `dsp`, `ff`, `lut`), and per task the same with every loop's II and depth |

Two pysims read the same hops:

- **`platform_dir=`** gives `pysim="tasks"` and `"flat"` the measured task latencies
  (`calib.task_latency`). Without it they keep the analytic ones.
- **`pysim="words"`** takes each task's depth in the word chain from the hops (`calib.chain_depths`:
  `hop = group + p + 1`). It reads `platform_dir`, or the packaged platform when that is `None`. It is the
  default (`pysim="auto"`) wherever the chain models the build and this record exists; elsewhere the
  default is `"tasks"`.

`calib.csynth(fft, platform_dir)` returns the csynth fields.

## What the packaged platform holds

`xczu48dr_250mhz_vitis2025_1` (Vitis HLS / xsim 2025.1, 250 MHz). Fifteen configurations, all with the
buffered commutators; the ping-pong reorder and the `RadixWord` boundary unless the row says otherwise:

| `L` | direction | build | estimated clock (ns) | BRAM_18K | DSP | FF | LUT |
|---|---|---|---|---|---|---|---|
| 16 | forward | | 2.810 | 5 | 12 | 3,016 | 5,414 |
| 64 | forward | | 2.855 | 6 | 24 | 5,601 | 9,837 |
| 64 | forward | `lanes=True` | 2.855 | 6 | 24 | 5,892 | 10,021 |
| 64 | forward | `reorder="sob"` | 2.855 | 11 | 24 | 5,567 | 9,730 |
| 64 | forward | `commutator="delay"` | 2.855 | 6 | 24 | 8,306 | 10,396 |
| 256 | forward | | 2.901 | 34 | 36 | 10,633 | 14,225 |
| 256 | forward | `lanes=True` | 2.901 | 34 | 36 | 10,940 | 14,409 |
| 256 | forward | `reorder="sob"` | 2.901 | 40 | 36 | 10,503 | 14,074 |
| 256 | forward | `commutator="delay"` | 2.901 | 14 | 36 | 13,335 | 15,005 |
| 1024 | forward | | 2.901 | 54 | 48 | 26,203 | 22,519 |
| 1024 | forward | `lanes=True` | 2.901 | 54 | 48 | 26,526 | 22,703 |
| 1024 | forward | `reorder="sob"` | 2.901 | 60 | 48 | 25,689 | 22,216 |
| 4096 | forward | | 2.916 | 154 | 60 | 76,740 | 43,444 |
| 1024 | inverse | | 2.901 | 54 | 48 | 26,197 | 22,519 |
| 64 | runtime | | 2.855 | 6 | 24 | 6,463 | 10,972 |

No URAM in any. With these records pysim is on the RTL's cycle on every frame of every recorded run
(`tests/dsp/ssr_fft/test_calib.py`, `test_chain.py`).

## Measuring your own

A configuration the platform has not measured is refused when the FFT is built (`LookupError` for
`platform_dir`, `ValueError` for `pysim="words"` asked for by name), and the message names the command that
measures it. Left at its default, `pysim` falls back to `"tasks"` for it.
There are three ways to measure it, each a csynth (skipped if the RTL is current) and a traced XSI run of
two frames:

```text
python -m examples.ssr_fft.ssr_fft_calibrate --length 2048 [--inverse] [--direction runtime]
    [--reorder sob] [--lanes] [--platform DIR]
```

```python
from waveflow.dsp.ssr_fft.calibrate import calibrate

calibrate(root, 2048, inverse=False, direction="fixed", platform_dir=my_platform)   # root: a short directory
```

```python
from waveflow.dsp.ssr_fft.calibrate import SsrFftCalibStep

dag.add(SsrFftCalibStep(length=2048, work=Path("C:/wf/fft2048"), platform_dir=my_platform))
```

The build step is fresh while the platform holds a record for the configuration; force it to measure again.
Build in a short directory: on Windows, csynth fails silently past the path limit.

## What is not measured

- **`commutator="delay"`** is measured at `L = 64` and `256` (forward, ping-pong reorder): the delay lines
  trade block RAM for registers (14 BRAM_18K against 34 at `L = 256`, 2,702 more FF). Another
  configuration is one command (`--commutator delay`).
- **The stream-of-blocks reorder and the lanes boundary** are measured at `L = 64, 256, 1024` (forward);
  another length, or the inverse, is one command (`--reorder sob`, `--lanes`, `--inverse`).
- **Formats other than the 16-bit default** have no record on the packaged platform.
