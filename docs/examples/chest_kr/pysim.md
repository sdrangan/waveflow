---
title: pysim
parent: A channel estimator for 5G NR uplink
nav_order: 6
summary: "The two stages as free-running kernels, each in its harness against the golden, then ChestEst; every output's bursts counted. Their timed phases seeded from the bodies' structure, then calibrated at RTL. A run of four Munich slots as a timeline, and the sweep over P: 8 complex MACs a cycle meet the one-slot latency (0.43 ms); 4 and 6 fall behind, 4 holding back the FFTs. The price of the latency: the equalizer holds a slot of data, 5.9 Mbit."
---

# pysim

## The modules

Two free-running kernels in [`chest.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest.py),
one firing a slot each, their arithmetic the golden's (`ls_fixed`, `fir_fixed`):

- **`DmrsLs`** (`rx`): reads `SlotCmd` and the signs, sends `Tag`, then cuts each symbol through as it
  comes -- the DMRS symbol's pilots LS'd to `fir`, a pilot every other word; the data symbols to `m_d`.
- **`WienerFir`** (`fir`): reads `Tag`, the table and the pilots, sends `Resp`, the estimate a word every
  `ceil(4 x 65 / P)` cycles, and the `Status`; `BAD_TABLE` stops it. P is `macs_per_cycle`, a build field
  (the HLS body is templated on it).

Each has its own `workload(kind)` and `golden(kind)`, so each runs alone in its harness
(`waveflow.hw.harness.harness`) against the golden before the two are joined.

## The system

**`ChestEst`** joins them by two internal streams (`tag`, depth 4; `p`, depth 4) and exposes the six
boundary ports. In its harness, stand-ins drive `s_in`, `s_sign` and `s_table` and collect `m_d`, `m_out`
and `m_status`.
[`test_chest_kr_pysim.py`](https://github.com/sdrangan/waveflow/blob/main/tests/examples/test_chest_kr_pysim.py)
checks, on `test`, `stream` and `bad_table`, the composite and each stage alone against the golden, and
counts every output's bursts (for `test`: 26 data symbols, 4 bursts on `m_out` -- a `Resp` and an
estimate a slot -- and 2 statuses), so a deadlock or a dropped word cannot pass.

## Timing

Each stage's timing is a set of **timed phases**
([timed phases](../../guide/timing_model/timed_phases.md)): spans between an endpoint's first or last
word and another's. The link rates come from the model itself; the phases carry what the body adds. They
were first **seeded** from the bodies' structure, labelled as assumed (`chest.SEEDS`):

| phase | span | seed |
|---|---|---|
| `rx.tag` | the command and the signs in, to the tag out | 2 |
| `rx.data`, `rx.pilots` | a symbol's first word in, to its first word out | 2 |
| `fir.resp` | the last pilot in, to the `Resp` | 2 |
| `fir.fir` | the last pilot (and the table) in, to the estimate's first word | `ceil(260 / P) + 16` |
| `fir.fir` fill | the estimate, first word to last | `3,275 x ceil(260 / P)` |
| `fir.status` | the estimate's last word, to the `Status` | 2 |

Since the RTL exists, P = 8 is timed by the records each stage's calibration filed
([Calibration](calibration.md)); another P has no record and falls back to the seeds, a plan again
(`test_a_size_with_no_record_falls_back_to_the_seeds`).

## A run

Four Munich slots back to back at P = 8 (the `stream` scenario), recorded with `sim.record_activity` and
no change to the model:

![Four Munich slots at P = 8: the symbols in, the data out, the pilots, the table, the estimate and the status](timeline.svg)

The [interactive timeline](timeline.html) zooms into any slot; hover a transfer for its words and times.
Each slot's estimate leaves 0.43 ms after its DMRS symbol, while the next slot's symbols are already
arriving: the equalizer holds every data symbol of the slot until then.

## Sweeps

The sweep over P, on the `stream` scenario (`python -m examples.chest_kr.timeline`, `figures/latency.csv`):

| P | cycles a subcarrier | latency after the DMRS | data symbols the equalizer holds | |
|---|---|---|---|---|
| 4 | 65 | grows every slot (1.72 ms by the fourth) | 28 | holds back the FFTs: samples lost |
| 6 | 44 | grows every slot (0.85 ms) | 22 | falls behind |
| **8** | **33** | **0.43 ms, every slot** | **14** | **meets the one-slot target** |
| 16 | 17 | 0.22 ms | 8 | |

The latency is paid in memory. At P = 8 the equalizer holds a slot and the next slot's first symbol: 14
symbols x 3,276 subcarriers x 4 antennas x 32 bits = **5.9 Mbit**, about 20 of the xczu48dr's 80
UltraRAMs. P = 16 halves the latency and the buffer (8 symbols, 3.4 Mbit) for twice the DSPs. P = 8 was
kept (decided 2026-12-17). P = 8's latency here is calibrated; the other sizes' are the seeds' plan.
