---
title: Calibration
parent: A channel estimator for 5G NR uplink
nav_order: 8
summary: "Each stage calibrated alone at RTL, in its calibration shell on internal FIFOs as it sits in the estimator (Vitis HLS / xsim 2025.1), its fitted spans replacing the seeds: rx's pilot latency 1 cycle, fir's estimate 45 cycles after the last pilot and 108,075 cycles long. Composed, pysim gives 108,120 cycles from the last pilot to the estimate's last word against 108,122 at RTL: 3 cycles early end to end, every slot, each cycle a register slice or FIFO a pysim link does not carry. The timelines side by side."
---

# Calibration

## What was calibrated

Each stage alone, in its calibration shell: the stage on internal FIFOs, as it sits in the estimator,
driven at RTL by the `calib` scenario (three slots, the last a `BAD_TABLE`) with its inputs timed to
spread the spans (`chest_build.py`, `rx_calib_phases` and `fir_calib_phases`; Vitis HLS / xsim 2025.1).
Each timed phase's spans were fitted and filed under the stage's identity in
[`examples/chest_kr/calib/modules/`](https://github.com/sdrangan/waveflow/tree/main/examples/chest_kr/calib/modules);
the stage's phases load them in place of the seeds.

| span | seed | fitted |
|---|---|---|
| `rx`: a pilot's word in to its LS out | 2 | 1 (4 with `cmult`) |
| `rx`: a data word in to out | 2 | 0 |
| `fir`: the last pilot in to the estimate's first word (33 MAC cycles and the pipeline) | 49 | 45 |
| `fir`: the estimate, first word to last | 108,075 | 108,075 |
| `fir`: the last pilot to the `Resp`; the estimate's last word to the `Status` | 2, 2 | 1, 1 |

The fill was the seed's formula exactly, `3,275 x 33`: the FIR's loop runs at II = 1 as written.
`test_the_fitted_values_are_the_ones_the_page_quotes` checks the records give these values.

## pysim against RTL

From the last pilot to the estimate's last word: **108,124 cycles with the seeds, 108,120 calibrated,
108,122 at RTL**. End to end, from the DMRS symbol's last word, the calibrated pysim is 3 cycles early,
every slot (`test_pysim_is_three_cycles_early_of_the_rtl`). Each cycle is RTL a pysim link does not carry:
the register slices on `rx`'s input and `fir`'s output, and the pilot link's FIFO.

![One slot, each pysim lane above its RTL twin: the symbols, the data, the pilots out of rx and into fir, the estimate, the status](timeline_rtl.svg)

The [interactive timeline](timeline_rtl.html) has both runs, every word where it moved at RTL. The RTL
lanes are read off the traced run's waveform (`chest_build --through trace_activity`), matched to pysim's
by instance path; `python -m examples.chest_kr.timeline` draws both.

For this fixed-rate design the RTL confirms the plan's formula -- a subcarrier every 33 cycles after a
short lead -- and one RTL run would have answered the question alone. Calibration earns its keep where
the timing depends on the traffic ([Overview](../../overview/)).
