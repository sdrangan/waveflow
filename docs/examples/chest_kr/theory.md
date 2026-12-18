---
title: Theory
parent: A channel estimator for 5G NR uplink
nav_order: 1
summary: "The estimator's math: least squares on the DMRS pilots, then one FIR over the 65 nearest pilots whose complex weights the host computes. The profile-aware Wiener filter (the windowed LMMSE filter from each user's estimated power-delay profile) carried forward; Gaussian kernel regression, the first answer, kept as the baseline. The brief's parameters (100 MHz at 30 kHz, 3,276 subcarriers, one DMRS symbol, 4 antennas, the xczu48dr at 250 MHz), the SNDR loss metric and its 0.25 dB target, the 130-row table the host computes, and what is out of scope."
---

# Theory

## The algorithm

**Least squares on the pilots.** The DMRS symbol carries a known QPSK pilot `X_p` on every other
subcarrier, 1,638 of them. On each antenna, `H_p = Y_p conj(X_p)` (the pilots have unit modulus).

**One FIR for every interpolator.** The estimate on subcarrier `k` is a weighted sum of the `T` pilots
nearest it:

`H(k) = sum_t w(k,t) H_p(idx(k,t))`

with complex weights from a table the host loads. The hardware is the same for every estimator; the
algorithm is the table.

**The profile-aware Wiener filter** (carried forward, `T = 65`). The host estimates each user's
power-delay profile from that user's earlier DMRS: the pilots' inverse FFT (10.2 ns delay bins),
averaged over the 4 antennas, the noise floor removed. From the profile it computes the frequency
correlation

`r(dk) = sum_l p_l exp(-j 2 pi dk df tau_l)`

and the windowed LMMSE weights `w(k) = r_kP (R_PP + sigma_n^2 I)^-1` over the window `P` of the 65
nearest pilots. The weights are complex: they follow the profile's delays, where a real kernel cannot.

**The baseline: Gaussian kernel regression** (the first answer). `w(k,p) = K(k-p) / sum_q K(k-q)`,
`K(d) = exp(-d^2 / 2 sigma^2)`, truncated to the pilots within `W = ceil(3 sigma)` of `k`, with sigma in
{1, 3, 6} subcarriers, the best picked by an oracle. Real, non-negative weights spread the kernel
symmetrically, which ignores the channel's delay profile. Linear interpolation is the other baseline, and
the genie LMMSE (all 1,638 pilots, the true profile) the bound.

**The equalizer that judges them.** An MMSE equalizer combines the 4 antennas,
`x_hat = sum_r conj(h_r) y_r / (sigma_n^2 + sum_r |h_r|^2)`; its effective SNR is
`SNDR = rho^2 / (1 - rho^2)`, `rho^2 = |E[conj(x_hat) x]|^2 / (E|x|^2 E|x_hat|^2)` over the data
resource elements. The **SNDR loss** is the SNDR with the true channel minus the SNDR with the estimate.

## The brief

[`brief.md`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/brief.md) fixes the
numbers the first answer left open, and records each decision and its date.

| parameter | value | why |
|---|---|---|
| bandwidth, spacing | 100 MHz, 30 kHz (numerology 1) | the common FR1 TDD carrier |
| subcarriers | 3,276 (273 PRB) | follows from the two above |
| FFT, sample rate | N = 4096, 122.88 Msps | the next power of two |
| symbol time | 35.7 us: 8,919 cycles at 250 MHz (9,049 with the long cyclic prefix) | sets every deadline |
| slot | 14 symbols, 0.5 ms: 124,996 cycles | |
| DMRS | type 1, one port, one front-loaded symbol (symbol 2) | the simplest; more positions add interpolation in time |
| pilots | every other subcarrier: 1,638 | type 1, one CDM group |
| receive antennas, layers | 4, 1 | each antenna estimated on its own |
| data | QPSK and 16-QAM on the 13 other symbols | for the equalizer's SNDR |
| part, clock | xczu48dr, 250 MHz | the packaged calibration platform |

**The metrics and their targets.**

| metric | target |
|---|---|
| SNDR loss against SNR | under 0.25 dB, as commercial estimators |
| fixed point's own loss | under 0.01 dB of SNDR at 30 dB SNR |
| throughput | keeps up with 4 antennas, every slot, continuously |
| latency | the slot's estimate out within one slot (0.5 ms) of the DMRS symbol's last sample (decided 2026-12-17) |
| resources | a share of the xczu48dr |

**What the host computes.** The weights depend on the pilot layout, the allocation's edges, the noise
variance and the user's delay profile, never on the slot's data. The frequency correlation is
stationary, so away from the edges a row depends only on `k mod 2`: a 2-phase polyphase FIR of 65
complex taps, plus the rows where the window is held inside the allocation -- **130 rows** in all, 8,450
complex weights. The host estimates the profile, solves the 130 systems (65 x 65) and loads the table
per user when its profile or SNR changes. No exponential, FFT or matrix solve reaches the hardware.

## Assumptions

- Doppler is zero: one DMRS symbol a slot means no interpolation in time.
- The host estimates a user's profile once, from one earlier slot of the same static channel; tracking a
  moving user is out of scope.
- Out of scope too: additional DMRS positions, several layers (MIMO), DMRS type 2, and an equalizer beyond
  MMSE combining one tap per resource element. The equalizer is the next block, not modelled: the
  estimator passes it the data symbols.
- The FFTs deliver a symbol's 3,276 subcarriers a word a cycle in the last 3,276 cycles of its symbol time.
