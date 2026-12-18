---
title: The filter bank's calibration
parent: One FFT shared by every channel
nav_order: 8
---

# Calibration

pysim's cycles are worth trusting only if they are the RTL's. **No stage's timing is read off the bank.**
Each of the example's own stages is calibrated alone, at RTL, in its calibration shell; the arbiter and
the demuxes are timed by the packaged platform's records, and the FFT by its library's. Then the bank,
assembled from those, is checked against its own RTL. Vitis HLS / xsim 2025.1, xczu48dr at 250 MHz.

## What was calibrated

Each stage declares a [timed phase](../../guide/timing_model/timed_phases.md) for every step its HLS body
spends cycles on beyond a word a cycle, each span from one endpoint event to another. Where the body waits
on several things, each is a *lead*: a span of its own that ends at the same event, and the phase waits for
whichever ends last.

| stage | phases | leads |
|---|---|---|
| `front_c` | `job`, `blk`, `frame` | `blk`: the block's last word, the credit, the last frame's write |
| `pre` | `head`, `copy` | `head`: the arbiter's index, the frame, the last frame's write; `copy`: the direction, the frame |
| `post` | `mul`, `fb`, `resp`, `ans`, `st`, `crd` | `mul`: the tag, the FFT's output, the feedback, the credit; `resp`, `ans`, `crd` likewise |

Each is fitted in its **calibration shell** (`waveflow.hw.shell`): the stage behind internal FIFOs, as it
sits in the bank, on the `calib` scenario ([Workload](workload.md)). Every channel's front is calibrated,
because `ch` is a template argument of its body, so each is its own module with its own record. The
records are in `examples/os_filterbank/calib/`, filed under each stage's identity.

```bash
python -m examples.os_filterbank.os_filterbank_build --through front0_calib_phases   # front 0, alone
python -m examples.os_filterbank.os_filterbank_build --through pre_calib_phases
python -m examples.os_filterbank.os_filterbank_build --through post_calib_phases
```

## pysim against RTL

Each channel's last status, the bank in pysim with every stage on its record and the stream blocks on the
platform, against the RTL's:

| scenario | pysim, channels 0 / 1 / 2 | RTL | pysim − RTL |
|---|---|---|---|
| `test` | 822 / 1071 / 889 | 827 / 1081 / 893 | -0.60% / -0.93% / -0.45% |
| `long` | 2314 / 2337 / 2382 | 2315 / 2337 / 2381 | -0.04% / 0.00% / +0.04% |

The gate holds it to 3% on `test` and 1% on `long`
(`test_pysim_timing_is_within_tolerance_of_the_rtl`). The stream blocks matter: with them untimed, pysim
is within 2.9% / 1.4%, outside `long`'s bound.

The method that found what pysim was missing -- a per-frame timeline in both backends and the gap
attributed hop by hop along the RTL's critical path -- is
[Timing fidelity: os_filterbank](../../evaluation/timing_fidelity/os_filterbank.md):
`python -m examples.os_filterbank.fidelity`.
