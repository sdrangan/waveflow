---
title: The matched filter's theory
parent: A matched filter as a vector program
nav_order: 1
---

# Theory

## The algorithm

A multi-antenna matched filter in the frequency domain: each antenna's samples multiplied by the
conjugate of a known reference,

$$
Y[i, j] = \overline{X[i]} \cdot R[i, j], \qquad
\mathrm{Re}\,Y = x_r r_r + x_i r_i, \quad \mathrm{Im}\,Y = x_r r_i - x_i r_r ,
$$

for `i` over the `nsamp` samples of a frame and `j < nrx` over the antennas. `X` is one column, shared by
every antenna; `R` and `Y` are `nsamp × nrx`. Four multiplies and two adds a value: almost no
arithmetic per word moved, so the rate is set by how fast the data comes in.

## The mapping onto the unit

| matched filter | the unit |
|---|---|
| antenna `j` | a group member, one lane an antenna; `nrx > L` takes `ceil(nrx / L)` column groups, and `L` need not divide `nrx` |
| sample `i` | an element; a chunk of `VL ≤ VLMAX` samples at a time, strip-mined |
| `R` (samples × `nrx`) | an input block per chunk, `k` = the chunk, `n` = `nrx` |
| `X` (samples) | a single-column input block (`k × 1`), read into member 0 |
| `Y` | an output block per chunk, the layout of `R` |

The one reference value a sample is broadcast from member 0 to every lane and conjugated inside the
multiply, so `X` is read once a chunk whatever the antenna count.

## The parameters

| parameter | value | why |
|---|---|---|
| antennas `nrx` | 8 (`nrx_max`); workloads also run 1 to 7 | two column groups on four lanes |
| lanes `L` | 4 | the unit's default; 8 is in the sweep |
| `VLMAX` | 64 | long enough that the instruction words are a few percent of a chunk; 16 and 256 are in the sweep |
| frame | `4 · VLMAX` = 256 samples in the `steady` workload | four chunks, so the tasks overlap |
| formats | `X` `<16,2>` rounding, `R` `<16,3>` rounding, `Y` `<16,3>` truncating, all saturating | the unit carries both rounding modes |
| data word | 64 bits (two 32-bit complex values); 128 in the sweep | |
| part, clock | xczu48dr, 250 MHz (4 ns) | the platform the unit is calibrated on |

The metric is the frame's cycles against its **input floor**: the frame's input words at one word a
cycle, the fewest cycles any design on the same port could take.

## Assumptions

- A frame arrives as one job: `X` then `R` for each chunk, on one data port.
- The unit is a stream processor here: no frame waits for another, and the host sends the next job's
  programs and data at once.
