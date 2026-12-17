# Brief: a DMRS channel estimator with Gaussian kernel regression

Step C1 of `plans/docs_and_first_answer.md` Part C, for the worked case C0. The first answer
(`docs/overview/try.md`) left questions open; this page answers each one, says why, and lists what the
user still decides. Status: **accepted** (2026-12-17) with the defaults below; C3 answered question 3 and set the
NMSE target from its curves. The golden (C3) and the timed model (C4) are built against it.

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
| Data | QPSK and 16-QAM on the 13 other symbols | for the equalizer's EVM |
| Part, clock | xczu48dr, 250 MHz | the packaged calibration platform |

## The estimator

- **LS on the pilots:** `H_p = Y_p conj(X_p)` (pilots of unit modulus).
- **Interpolation:** `H(k) = sum_p w(k,p) H_p`, `w(k,p) = K(k-p) / sum_q K(k-q)`, `K(d) = exp(-d^2 / 2 sigma^2)`,
  truncated to the pilots within `W` of `k`.
- **A menu of widths, sigma in {1, 3, 6} subcarriers**, the window W = ceil(3 sigma) (chosen in C3 from the
  curves, `figures/nmse.png`): no single width works everywhere. A short delay spread or a low SNR wants
  the wide kernel (it averages noise); a long spread at a high SNR wants the narrow one (the wide one's
  bias floors it near -11 dB in Munich).
- **The host picks the width** per user and slot, from its own SNR and delay-spread estimates (an oracle
  in C3: the best of the menu). The hardware holds the three weight tables and a command names one.

## What is precomputed, and who supplies it

The weights depend only on the pilot layout, sigma, W and the allocation edges, never on the data. Away
from the edges they repeat with the pilot spacing: a **2-phase polyphase FIR with real taps** (a pilot's own
subcarrier, and the subcarrier between two pilots), plus a few special rows at each edge where the window
is cut and the normalization changes. **The host** computes them, the exponential and the division
included, and loads them **per configuration** (the three widths' tables: 2 rows each of 4, 10 and 19 taps, plus 5, 17
and 35 edge rows) through a queue, each job naming its
configuration. No exponential and no division reaches the hardware.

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

| Metric | Target | Measured in |
|---|---|---|
| Channel NMSE against SNR | better than linear interpolation at every SNR, by 5 dB or more at 0 dB; the genie LMMSE reported as the bound | C3, float: met (9 dB better at 0 dB in the canyon, 6.5 dB in Munich; the genie is 13-17 dB better still) |
| Fixed-point loss | under 0.1 dB of NMSE at 30 dB SNR | C3, fixed point: met (0.001 dB) |
| Equalized EVM | reported, against perfect channel knowledge | C3 |
| Throughput | keeps up with 4 antennas, every symbol, continuously | C4 |
| Latency | the slot's channel estimate out less than one symbol (35.7 us) after the DMRS symbol's last sample | C4 |
| Resources | a share of the xczu48dr, from the library's records and C4's estimates | C4 |

## Out of scope

- additional DMRS positions and interpolation in time (high Doppler);
- several layers (MIMO) and DMRS type 2;
- how the host estimates which width to pick (C3 uses an oracle);
- the equalizer beyond one tap per resource element (no MMSE combining across antennas).

## For the user to decide

1. Is a single front-loaded DMRS symbol right, or do you need additional positions (time interpolation)?
2. 4 antennas and one layer: or more?
3. ~~Fixed sigma per configuration, or adaptive per user?~~ Answered by C3: a menu of three widths, picked
   per user and slot by the host. How the host picks (its SNR and delay-spread estimates) is left to the
   host's software.
4. The latency target: one symbol after the DMRS, or a slot?
