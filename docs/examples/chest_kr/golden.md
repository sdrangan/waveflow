---
title: Golden
parent: A channel estimator for 5G NR uplink
nav_order: 3
summary: "The golden in floating point, then bit-exact fixed point. On the ray-traced channels the first answer's Gaussian kernel regression loses 0.4-0.7 dB of SNDR in the street canyon and 1.2-2.3 dB in Munich, so the estimator changed to a profile-aware Wiener filter: 0.13-0.18 and 0.21-0.30 dB from 0 to 20 dB SNR, the same hardware with complex taps. The fixed-point formats (Y <16,3>, the pilot sign <2,2>, LS by sign <18,5>, a weight <18,1>, the estimate <16,3>), every product and the sum exact, one rounding: 0.001 dB."
---

# Golden

[`golden.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/golden.py) is three
layers, each checked against the one before: the host's table, the floating-point reference, and the
fixed-point golden the hardware matches bit for bit.

## Floating point

`estimate_wiener` (the carried-forward estimator), `estimate_float` (Gaussian kernel regression),
`estimate_linear` and `estimate_lmmse` (the genie) each take least squares on the pilots, then their
table, in floating point. `sndr_loss_db` equalizes with the true channel and with the estimate and takes
the difference.

## The metric

The first answer would have been judged on channel NMSE. The researcher asked for the measure a receiver
feels, the **SNDR loss** of an MMSE equalizer ([Theory](theory.md)): commercial estimators keep it under
0.25 dB. On the ray-traced channels it changed the algorithm.

![SNDR loss against SNR for linear interpolation, Gaussian kernel regression, the profile-aware Wiener filter and the genie bound](sndr_loss.png)

| estimator | SNDR loss on the traced channels |
|---|---|
| linear interpolation | 2.4-3.8 dB |
| Gaussian kernel regression, best width by oracle | 0.4-0.7 dB street canyon, 1.2-2.3 dB Munich |
| **profile-aware Wiener, T = 65** | **0.13-0.18 dB street canyon** (0.28 at -5 dB), **0.21-0.30 dB Munich** |
| genie LMMSE (all pilots, the true profile) | 0.03-0.09 dB |

Real, symmetric weights cannot follow a channel whose delay profile is long and lopsided, so the
estimator became the **profile-aware Wiener filter**. The hardware is unchanged in kind -- one FIR with a
table the host loads -- but the taps are complex, and the table grew to 130 rows of 65. Above 20 dB the
loss grows (0.46 / 0.61 dB at 30 dB): a pilot's LS estimate carries the full noise of one resource
element, and that caps the SNDR. Shorter filters (17, 33 taps) cost Munich 0.1-0.2 dB more; its echoes
reach 2.5 us.

The curves are written by [`curves.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/curves.py)
(`python -m examples.chest_kr.curves`, a few minutes) into `figures/sndr_loss.png` and `.csv`.

## Fixed point

The fixed-point golden (`ls_fixed`, `fir_fixed`, `estimate_fixed`) computes the same in the hardware's
arithmetic, on stored integers through `waveflow.utils.fixputils` and `complexutils`. The formats were
decided before the code:

| value | format | why |
|---|---|---|
| `Y` on a pilot | complex `<16,3>` | the FFT's output: a unit-power resource element uses a quarter of `[-4, 4)`, the rest is headroom for fading peaks |
| `Xq`, the pilot's sign | complex `<2,2>` | `+-1 +-j`: the pilot times sqrt(2), its `1/sqrt(2)` folded into the weights, so LS is adds and subtracts |
| `Hp = Y conj(Xq)` | complex `<18,5>` | a product by a sign (`cmult_sign`): each part `+-yr +- yi`, exact; two bits of growth, since `-(-4) - (-4) = 8` |
| `w`, a weight | complex `<18,1>` | `w / sqrt(2)`: every component under 0.75 / sqrt(2) on the traced channels |
| `w Hp`, a tap | complex `<37,7>` | the product at full precision (`cmult3`: three multiplies, `cmult`'s bits) |
| the sum of 65 taps | complex `<44,14>` | exact: 7 bits of growth |
| `H`, the estimate | complex `<16,3>` | the one rounding: round half up, saturate |

Its loss against floating point: **0.001 dB** of SNDR at 30 dB SNR (target 0.01).
[`test_chest_kr_golden.py`](https://github.com/sdrangan/waveflow/blob/main/tests/examples/test_chest_kr_golden.py)
checks the weights fit their format with no saturation, that the sum is exact and rounded once, that a
corner saturates rather than wraps, the fixed-point loss, and that each estimator meets or misses its
target as the table says.
