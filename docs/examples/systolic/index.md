---
title: A systolic matrix multiply, measured
parent: Reference examples
nav_order: 12
has_children: true
example_dir: examples/systolic
summary: "The systolic engine (SystolicEngine) and the engine behind memory (SystolicEngineMem), each in its own harness: a driver and sinks, or a driver, a sink and one memory, generated from the module. Each workload runs in pysim and at RTL from the same scenario files, every output checked against the bit-exact model; the RTL's timing is read at the ports, with no waveform, and the resources from csynth's XML. What it shows: the engine at its input bound -- 171 cycles per 8×8×32 product with 64-bit words, 94 with 128-bit, 81 an output batched -- how the binding stage was found, and the wrapper bound by its read port, 3,033 cycles for 32×32×64."
---
# A systolic matrix multiply, measured

`SystolicEngine` (complex fixed-point matrices fed on streams) and `SystolicEngineMem` (the engine in an
outer loop over matrices in memory), each in its own harness, measured at RTL on the `xczu48dr` at
250 MHz with Vitis HLS / xsim 2025.1. [The systolic matrix multiply](../../guide/dsp/systolic/index.md) in
the guide describes the modules.

## Learning objectives

1. **Drive `SystolicEngine` and `SystolicEngineMem` in their harnesses** from one scenario file, in pysim
   and at RTL, every output checked against the bit-exact model ([the harnesses](test.md);
   `test_engine_pysim_matches_the_model`, `test_wrapper_pysim_writes_c_exactly`,
   `test_xsi_engine_exact_and_interval`).
2. **Predict a product's bound** -- compute, input or output words -- and find the stage that binds from
   the sinks' arrival cycles and a trace ([timing](timing.md#the-engine-against-its-bounds);
   `test_timing_page_quotes_the_measurements`).
3. **Price a configuration never built** with the filed resource model (`get_rm`, `estimate_system`):
   DSP and BRAM exact, LUT and FF within a few percent ([resources](resource.md#the-resource-model);
   `test_dsp_and_bram_are_counted_exactly`, `test_the_held_out_score_is_recomputed_and_meets_the_targets`).

## What it computes

`C = A B` (and accumulations) on complex fixed-point matrices, an `R x C` array of multiply-accumulate
elements over panels of `K`; the engine sums up to `Pmax` panels on chip. The guide's centre
configuration is the one measured:

| parameter | value here | meaning |
|---|---|---|
| `Mmax`, `Kmax`, `Nmax` | 8, 8, 32 | the largest block of `A` (`Mmax x Kmax`) and `B` (`Kmax x Nmax`) a command holds |
| `Pmax` | 4 | panels summed on chip |
| `R`, `C` | 4, 8 | the array's rows and columns: `R C` elements, 4 DSPs each (form 4) |
| `L` | 4 | the collector's lanes |
| `word_bits` | 64 or 128 | two or four elements a word |
| formats | 12-bit complex `A`, `B`, `C` with 3, 4, 5 integer bits | |

## Driving it

```
StreamDriver (s_in)  ->  SystolicEngine     ->  StreamSink (s_out), StreamSink (m_status)

StreamDriver (s_job) ->  SystolicEngineMem  ->  StreamSink (s_done)
                               |  m_axi read, m_axi write
                             memory (one arena: A, B and C)
```

The harness is `harness(module)` (`waveflow.hw.harness`); `examples/systolic/engine_harness.py` and
`engine_mem_harness.py` build them and their workloads. The task bodies are the framework's
(`waveflow/build/systolic_engine_*_task.h`); the tops come from `composite_top_spec`. The RTL's timing is
read at the ports, from the sinks' arrival cycles, with no waveform.

## Measured

Vitis HLS / xsim 2025.1, `xczu48dr-ffvg1517-2-e`, 4 ns; resources are csynth estimates.

| module | word | a product | DSP | LUT | FF | BRAM_18K | est. clock |
|---|---|---|---|---|---|---|---|
| `SystolicEngine` | 64-bit | 171 cycles (`8x8x32`, input-bound) | 154 | 31,718 | 36,354 | 32 | 2.92 ns |
| `SystolicEngine` | 128-bit | 94 cycles (core and input tied) | 154 | 31,629 | 36,481 | 36 | 2.92 ns |
| `SystolicEngineMem` | 64-bit | 5,813 cycles (`32x32x64`) | 157 | 37,594 | 41,763 | 36 | 3.35 ns |
| `SystolicEngineMem` | 128-bit | 3,033 cycles (`32x32x64`, read-port-bound) | 157 | 37,852 | 43,776 | 44 | 3.35 ns |

Fifteen more configurations (`R`, `C`, `L`, `Pmax`, `Mmax`, `Nmax` varied, 8 to 128 elements) are on
[Resources](resource.md#across-configurations). The calibrated pysim ends 5% to 11% before the RTL's last
output ([timing](timing.md#pysim-against-the-rtl)).

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models) (`systolic_engine_*`); [`examples/systolic/measured.json`](https://github.com/sdrangan/waveflow/blob/main/examples/systolic/measured.json).
<!-- records:end -->

## Estimating a configuration not measured

The resource model is fitted per task on 21 csynth points and filed on the platform
(`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/systolic_engine_*`);
`SystolicEngine.get_rm` and `SystolicEngineMem.get_rm` price any configuration for `estimate_system`:

- **DSP**: counted per task (`waveflow.linalg.cost`): 4 an element, plus the index products. Exact.
- **BRAM_18K**: counted from the buffers and FIFOs (`engine_bram18`). Exact.
- **LUT, FF**: fitted per task; 3.7% and 3.3% mean error on two held-out points (7.3% and 6.7% worst).

The cycles of a product: the largest of three bounds -- compute `T P` (tiles times the step `P = max(k, R C/L, L)`),
input `k (m + n)/LW` words, output `m n/LW` words, `LW` elements a word
([the bounds](../../guide/dsp/systolic/systolic_theory.md#three-bounds-on-a-product)).

## Using it

```python
from waveflow.linalg.systolic_engine import SystolicEngine
from waveflow.linalg.systolic_engine_mem import SystolicEngineMem

eng = SystolicEngine(name="systolic_engine", sim=sim, Mmax=8, Kmax=8, Nmax=32, Pmax=4,
                     R=4, C=8, L=4, word_bits=128, a=reg(12, 3), b=reg(12, 4), c=reg(12, 5))   # reg: a Format, as in the guide
```

How to build commands and formats: [the engine](../../guide/dsp/systolic/systolic_engine.md).

## The pages

| page | answers |
|---|---|
| [The harnesses](test.md) | the two harnesses, the workloads, how the RTL is timed, the gates |
| [Timing](timing.md) | the engine against its bounds, how the binding stage was found, the wrapper and its read port, the calibrated phase, pysim against the RTL |
| [Resources](resource.md) | what each costs at 64- and 128-bit words, across configurations, the resource model |

## Run it

```bash
python -m examples.systolic.engine_harness --root C:/wfsc/eh --workload steady --word-bits 128
python -m examples.systolic.engine_mem_harness --root C:/wfsc/em --workload big --word-bits 128
pytest tests/examples/test_systolic.py                  # pysim against the model, both word widths
python -m tests.examples.systolic_xsi                   # the RTL gates' csynth, once (needs Vitis)
pytest tests/examples/test_systolic.py -m xsi           # the RTL gates on it (needs Vivado)
python -m examples.systolic.systolic_measure --root C:/wfsc/sm    # every run -> measured.json
python -m examples.systolic.engine_harness --root C:/wfsc/cal --word-bits 128 --calibrate --through calib_phases
python -m examples.systolic.systolic_sweep --root C:/wfsc/sw      # csynth 15 configurations -> resources.json
```

`--through golden` stops after pysim; the default, `compare`, adds csynth and XSI. Build from a short
root on Windows: past 260 characters a csynth path fails silently.
