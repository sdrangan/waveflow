# Brief: a DMRS channel estimator for 5G NR uplink

Step C1 of `plans/docs_and_first_answer.md` Part C, for the worked case C0. The first answer
(`docs/overview/try.md`) left questions open; this page answers each one, says why, and lists what the
user still decides. Status: **accepted** (2026-12-17) with the defaults below. C3 changed two things, with the user: the
metric is the SNDR loss, not channel NMSE, and the estimator carried forward is a **profile-aware Wiener
filter**, the first answer's Gaussian kernel regression kept as a baseline (the curves,
`figures/sndr_loss.png`, show why). The golden (C3) and the timed model (C4) are built against it.

## The question

An OFDM channel estimator for 5G NR uplink DMRS pilots: least-squares estimates on the pilots, then
Gaussian kernel (Nadaraya-Watson) regression to every subcarrier, then a one-tap equalizer.

## The parameters

| Parameter | Value | Why / what changes it |
|---|---|---|
| Bandwidth, spacing | 100 MHz, 30 kHz (numerology 1) | the common FR1 TDD carrier |
| Subcarriers | 3,276 (273 PRB) | follows from the two above |
| FFT, sample rate | N = 4096, fs = 122.88 Msps | the next power of two; `SsrFft` takes powers of 4 |
| Cyclic prefix | normal: 288 samples (352 on the first symbol of each half-subframe) | NR |
| Symbol time | 35.7 us: 8,919 cycles at 250 MHz (36.2 us, 9,049 cycles, with the long CP) | sets every deadline |
| Slot | 14 symbols, 0.5 ms | |
| DMRS | type 1, one port, one front-loaded symbol (symbol 2), no additional positions | the simplest; additional positions add interpolation in time |
| Pilots | every other subcarrier: 1,638 per DMRS symbol | type 1, one CDM group |
| Receive antennas, layers | 4, 1 | each antenna estimated on its own |
| Data | QPSK and 16-QAM on the 13 other symbols | for the equalizer's SNDR |
| Part, clock | xczu48dr, 250 MHz | the packaged calibration platform |

## The estimator

The hardware is one FIR for every estimator: `H(k) = sum_t w(k,t) H_p(idx(k,t))` over the `T` pilots
nearest `k`, with complex weights from a table the host loads. The algorithm is the table.

- **LS on the pilots:** `H_p = Y_p conj(X_p)` (pilots of unit modulus).
- **The profile-aware Wiener filter (carried forward), T = 65 pilots.** The host estimates each user's
  power-delay profile from that user's earlier DMRS: the pilots' inverse FFT (10.2 ns delay bins),
  averaged over the 4 antennas, the noise floor removed. From the profile it computes the frequency
  correlation `r(dk) = sum_l p_l exp(-j 2 pi dk df tau_l)` and the windowed LMMSE weights
  `w(k) = r_kP (R_PP + sigma_n^2 I)^-1` over the window `P`. Its SNDR loss is 0.13-0.18 dB in the
  street canyon from 0 to 20 dB SNR and 0.21-0.30 dB in Munich (`curves.py`); shorter filters (17, 33)
  cost Munich 0.1-0.2 dB more, its echoes reaching 2.5 us.
- **The baseline: Gaussian kernel regression** (the first answer):
  `H(k) = sum_p w(k,p) H_p`, `w(k,p) = K(k-p) / sum_q K(k-q)`, `K(d) = exp(-d^2 / 2 sigma^2)`,
  truncated to the pilots within `W` of `k`.
  with a menu of widths, sigma in {1, 3, 6} subcarriers and W = ceil(3 sigma), the best one picked by
  an oracle. Real, non-negative weights spread the kernel symmetrically, which ignores the channel's
  delay profile: even its best width loses 0.4-0.7 dB in the street canyon and 1.2-2.3 dB in Munich.
  Linear interpolation loses 2.4-3.8 dB.

## What is precomputed, and who supplies it

The weights depend on the pilot layout, the allocation edges, the noise variance and the user's delay
profile, never on the slot's data. The frequency correlation is stationary, so away from the edges a row
depends only on `k mod 2`: a **2-phase polyphase FIR with 65 complex taps**, plus the rows where the
window is held inside the allocation, **130 rows** in all (8,450 complex weights). **The host** estimates
the profile and solves the 130 systems (65 x 65), and loads the table **per user** when its profile or
SNR changes, through a queue; each job names its table. No exponential, FFT or matrix solve reaches the
hardware. The Gaussian baseline's tables are the same hardware's (2 rows each of 4, 10 and 19 taps, plus
5, 17 and 35 edge rows), zero imaginary parts.

## The workload

- **Channels, ray-traced with NVIDIA Sionna RT** (`rt_channels.py`): two of Sionna's scenes at 3.5 GHz,
  a base station with a 4-element array above the roofs near the middle, 8 users dropped at street level
  under open sky. **Street canyon** (a small cell; RMS delay spread 5-56 ns across the users) and
  **central Munich** (a macro cell; 39-234 ns). Reflections to depth 4 and edge diffraction; the
  receiver synchronized to each user's first path and its power controlled. Traced once and committed
  in Waveflow's channel-file format (`waveflow.rfenv.PathSet`), so everything else needs only numpy.
- **Channels, synthetic**, to sweep what the traces do not cover: 24 paths with an exponential
  power-delay profile at a set RMS delay spread (30, 100, 300 ns), independent Rayleigh per antenna.
- Doppler is zero in both: one DMRS symbol a slot means no interpolation in time.
- **SNR** per resource element: -5 to 30 dB in 5 dB steps.
- **Traffic:** a continuous uplink, every slot carrying a full allocation: the worst case for throughput.
- **Seeded:** every scenario is reproducible from `(seed, delay spread, SNR, n_slots)`.

## The metrics

The measure is operational: the **SNDR loss**. An MMSE equalizer combines the 4 antennas,
`x_hat = sum_r conj(h_r) y_r / (sigma_n^2 + sum_r |h_r|^2)`; its effective SNR is
`SNDR = rho^2 / (1 - rho^2)`, `rho^2 = |E[conj(x_hat) x]|^2 / (E|x|^2 E|x_hat|^2)` over the data
resource elements. The loss is the SNDR with the true channel minus the SNDR with the estimate.

| Metric | Target | Measured in |
|---|---|---|
| SNDR loss against SNR | under 0.25 dB, as commercial estimators; linear interpolation, the Gaussian baseline and the genie LMMSE (all 1,638 pilots, the true profile) reported beside it | C3, fixed point: met in the street canyon from 0 to 20 dB (0.13-0.18; 0.28 at -5 dB); Munich 0.21-0.30 from 0 to 20 dB. Above 20 dB the loss grows (0.46 / 0.61 dB at 30 dB): estimation noise caps the SNDR, a pilot's LS estimate carrying the full noise of one resource element. The genie: 0.03-0.09 dB |
| Fixed-point loss | under 0.01 dB of SNDR at 30 dB SNR | C3: met (0.001 dB) |
| Throughput | keeps up with 4 antennas, every slot, continuously | C4 |
| Latency | the slot's channel estimate out less than one symbol (35.7 us) after the DMRS symbol's last sample | C4. It sets the size: 3,276 x 4 x 65 complex MACs in 8,919 cycles is about 96 complex MACs a cycle (about 380 DSPs, 9 % of the part); within a slot, about 7 (about 30 DSPs) |
| Resources | a share of the xczu48dr, from the library's records and C4's estimates | C4 |

## Out of scope

- additional DMRS positions and interpolation in time (high Doppler);
- several layers (MIMO) and DMRS type 2;
- tracking a user's profile as it moves (C3 estimates it once, from one earlier slot of the same
  static channel);
- the equalizer beyond MMSE combining across the antennas, one tap per resource element.

## For the user to decide

1. Is a single front-loaded DMRS symbol right, or do you need additional positions (time interpolation)?
2. 4 antennas and one layer: or more?
3. ~~Fixed sigma per configuration, or adaptive per user?~~ Answered by C3: neither; a profile-aware
   Wiener table per user, computed by the host.
4. The latency target: one symbol after the DMRS, or a slot? With T = 65 it is the difference between
   about 380 DSPs and about 30.
5. T = 65, or shorter? 33 taps halve the MACs and cost Munich about 0.1 dB.
