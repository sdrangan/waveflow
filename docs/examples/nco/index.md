---
title: An NCO mixer, correcting a frequency offset
parent: Reference examples
nav_order: 11.5
example_dir: examples/nco
summary: "The library NCO (Nco, waveflow.dsp.nco) as a mixer in its harness: a QPSK stream with a 31.25 MHz carrier offset brought back to baseband at 1 GS/s (S = 4 samples a cycle), the frequency set per command and the phase carried across commands. pysim equals the bit-exact model word for word; the result is within 1.45 LSB of the clean signal. Measured at five configurations (Vitis HLS / Vivado 2025.1, xczu48dr at 4 ns): resources, timing records, pysim against RTL; and how to price and time a configuration not measured."
---

# An NCO mixer, correcting a frequency offset

`Nco`, the library's numerically controlled oscillator, as a mixer in its harness: a QPSK stream that
arrives with a carrier offset is brought back to baseband. [NCO and CORDIC](../../guide/dsp/nco.md) in
the guide describes the block; this page is how to drive it and what it costs.

## Learning objectives

1. **Command `Nco` at a frequency** -- the phase step from a frequency, the sign that moves a signal
   down, the phase carried across commands with `CONTINUE_PHASE` -- and check pysim word for word
   against the bit-exact model (`test_pysim_is_the_model_word_for_word`,
   `test_the_phase_carries_across_commands`, `test_the_offset_is_removed`).
2. **Treat its errors as fatal**: a data burst shorter than its command answers `TLAST_EARLY` and
   stops the block, counted in the test (`test_a_short_data_burst_is_fatal`).
3. **Price and time a configuration** from the platform's records, and know how close the model is on
   configurations it was not fitted on (*Measured*; `test_the_timing_record_is_loaded`).

## What it computes

The received signal is QPSK at half scale, 4 samples a symbol, 256 samples, with a carrier offset of
+31.25 MHz at 1 GS/s. The mixer multiplies it by `exp(j·2π·phase)`, its phase stepping by
`dphase = round(f / fs · 2**32)` a sample, so a command at `−31.25 MHz` removes the offset. The 256
samples come in two commands of 128; the second continues the first's phase, so the correction has no
jump between them.

| parameter | value | why |
|---|---|---|
| `s` | 4 | 4 samples a cycle: 1 GS/s at the 250 MHz fabric clock, the RFSoC 4x2's ADC rate into the fabric |
| `impl`, `datapath` | `"lut"`, `"multiply"` | a quarter-wave table and a complex multiply: the cheapest in logic |
| `wp`, `wa` | 32, 18 | the phase word (0.23 Hz steps at 1 GS/s) and the angle bits read (about 108 dBc SFDR) |
| `data_w`, `out_w` | 16, 16 | Q1.15 in and out |

The configuration is the RTL gate `mix_multiply_lut_s4`'s, so its RTL, timing record and csynth report
exist (*Measured*).

## Driving it

The harness is the block's own: `harness(nco, workload=...)` puts a driver on `s_cmd` and `s_data` and
a sink on `m_out` and `m_status` ([the block diagram](diagram.html)). An `NcoJob` is one command as
intended, with its data; `nco_stimulus` turns a list of them into the input bursts and `nco_expected`
into the golden:

```python
from waveflow.dsp.nco.hw import Nco, NcoJob, nco_expected, nco_stimulus
from waveflow.hw.harness import harness

nco = Nco(name="nco", sim=sim, s=4, impl="lut", datapath="multiply")
jobs = [NcoJob(tx_id=1, n=128, dphase=dphase(-F_OFF), data=x[:128]),
        NcoJob(tx_id=2, n=128, dphase=dphase(-F_OFF), cont=True, data=x[128:])]   # phase carried
sysm = harness(nco, workload=nco_stimulus(nco, jobs))
sysm.run()
got, want = sysm.stand_ins["m_out"].words, nco_expected(nco, jobs)["m_out"]
assert len(got) == len(want) and all(np.array_equal(a, b) for a, b in zip(got, want))
```

The code is `examples/nco/nco_mixer.py` (`dphase`, the signal, the conversion to and from Q1.15). Its
run:

```text
pysim == model, word for word: True; statuses [(1, <NcoCode.OK: 0>), (2, <NcoCode.OK: 0>)]
after correction: max error 1.45 LSB, rms 0.73 LSB
status cycles (pysim, the block's timing record): [52, 103]
```

The error is against the clean signal in floating point: the input's rounding to Q1.15 and the mixer's
one quantization, within 2 LSBs as the guide's accuracy table says for the table core.

## Measured

Vitis HLS / Vivado xsim 2025.1, `xczu48dr-ffvg1517-2-e` at 4 ns (250 MHz). The five configurations of
the block's RTL gates and each csynth's estimate, filed in the resource model's ledger, so the model
answers `EXACT` for each:

| configuration | LUT | FF | DSP | BRAM_18K | clock (ns) |
|---|---|---|---|---|---|
| `SinCos`, CORDIC, `S` 1 | 3,575 | 1,208 | 0 | 0 | 2.856 |
| `SinCos`, table, `S` 4 | 1,525 | 928 | 12 | 4 | 2.740 |
| mixer, CORDIC, `S` 1 | 4,554 | 2,004 | 2 | 0 | 2.742 |
| **mixer, table + multiply, `S` 4** (this example) | 3,341 | 2,615 | 24 | 4 | 3.392 |
| source, CORDIC, `S` 4 | 14,329 | 3,897 | 0 | 0 | 2.742 |

Before they were filed, the model fitted on the other 34 points predicted each within 3 % on LUT and
FF, and exactly on DSP and BRAM (the furthest: this example's, 3,241 LUT and 2,551 FF). Every
configuration runs at II 1.

Each one's timing is a record fitted at RTL, exact on every span. The last word on the RTL gates' `test`
workload, pysim with the record against the RTL:

| configuration | timing record (cycles) | pysim | RTL |
|---|---|---|---|
| `SinCos`, CORDIC, `S` 1 | latency 10 | 34 | 35 |
| `SinCos`, table, `S` 4 | latency 8 | 26 | 27 |
| mixer, CORDIC, `S` 1 | the later of data + 13 and command + 18; fill `n − 1`; status 1 | 132 | 133 |
| **mixer, table + multiply, `S` 4** | the later of data + 13 and command + 16; fill `n − 1`; status 1 | 122 | 123 |
| source, CORDIC, `S` 4 | command + 14; fill `n − 1`; status 1 | 96 | 98 |

pysim is a cycle early on each mixer command, and 2 cycles early over the source's five. The `test` workload's
last mixer command ends its data early (`TLAST_EARLY`, 3 of 8 samples): its fill is the samples sent, as
the RTL's loop exits at the TLAST.

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules) (`nco-*`); [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_resources/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_resources); [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_timing/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/models/nco_timing).
<!-- records:end -->

## Estimating a configuration not measured

- **Resources**: `Nco.get_rm(platform)` (or `estimate_system`) answers `EXACT` from the ledger,
  `INTERPOLATED` inside it (about 1 % LUT and 2 % FF mean on held-out values, 10 % at worst), `EXTRAPOLATED`
  outside, with the command that measures the point: `python -m waveflow.dsp.nco.calib estimate nco
  s=4 impl=lut datapath=multiply`.
- **Timing**: the latency is the sample loop's depth in csynth's report (the mixer's is depth + 1, its
  command lead depth + 4 to 7). A configuration with no record runs on a placeholder seed; time it
  with `python -m waveflow.dsp.nco.timing run <sweep dir> <label>` on a machine with Vitis.

## Using it

```python
from waveflow.dsp.nco.hw import Nco

mixer = Nco(name="mix", sim=sim, s=4, impl="lut", datapath="multiply")    # source=1: a tone
```

Copy `examples/nco/nco_mixer.py` for the frequency, the formats and the harness; in a design, the
commands come from whatever sets the frequency and the data from the stream being mixed.

## Run it

```bash
python -m examples.nco.nco_mixer                         # pysim: word for word, the correction, the cycles
pytest tests/examples/test_nco.py                        # the example's tests
python -m waveflow.scripts.xsi_prereqs --only nco        # build the block's RTL gates (needs Vitis)
pytest tests/dsp/nco/test_xsi.py -m xsi                  # the gates (needs Vivado)
```
