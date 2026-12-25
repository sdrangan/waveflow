---
title: Theory
parent: Interference covariance by Newtonized OMP
nav_order: 1
summary: "The model (a 4 x 4 array, interference as a few directions and powers over unit noise), the Gaussian likelihood, and why adding one direction is the one-sided GLRT x - 1 - ln x with x = a^H M a / a^H W a and a closed-form power. The algorithm: grid detection with a threshold from the Gamma(L) tail, Newton steps on the direction cosines with closed-form derivatives of the steering vector, cyclic refinement, stop at K_max or the threshold. The parameters and why; the work of each step; what makes it vary."
---
# Theory

## The model

The array is a 4 x 4 grid of elements at half-wavelength spacing, element `(m, n)` at column `m` and row `n`.
A direction is a pair of direction cosines `u = cos(el) sin(az)`, `v = sin(el)`, and its steering vector is

    a(u, v)[4n + m] = exp(j pi (m u + n v)).

The interference in a subband is modelled as `K` directions with per-element powers `p_k` over noise of unit
power per element:

    Q(theta) = I + sum_k p_k a(u_k, v_k) a(u_k, v_k)^H,     theta = {(u_k, v_k, p_k)}.

The data are `L` snapshots `y` of the 16 elements -- the subcarriers and symbols of the subband -- summarized by
their sample covariance `R = (1/L) sum y y^H`. For zero-mean complex Gaussian snapshots the log-likelihood is

    l(theta) = -L [ log det Q(theta) + tr(Q(theta)^-1 R) ].

## One more direction

Let `Q0` be the model so far, `W = Q0^-1` and `M = W R W`. Adding `p a a^H` changes the log-likelihood (by the
matrix determinant lemma and the Sherman-Morrison formula) by

    L [ x p' - log(1 + p') ],   p' = p a^H W a,   x = (a^H M a) / (a^H W a).

Maximized over `p >= 0` it is `p' = x - 1`, that is

    p = (a^H M a - a^H W a) / (a^H W a)^2,      gain J(a) = L (x - 1 - ln x)   (x > 1; else 0).

`J` is the one-sided generalized likelihood-ratio test of the interval detector of arXiv:2607.02982, here over
direction rather than frequency: `x` is the power at `a` after whitening by the model, relative to what noise
alone would give, so under noise alone and the true `Q0`, `L x` is a sum of `L` unit exponentials.

## The algorithm

A Newtonized OMP (Mamandipoor, Ramasamy and Madhow, *Newtonized orthogonal matching pursuit: frequency
estimation over the continuum*, IEEE Trans. Signal Processing, 2016), on the covariance rather than the
samples -- non-coherent:

1. **Detect.** Evaluate `J` on a coarse grid of `(u, v)`. If the largest is under the threshold, stop.
2. **Refine.** From the best grid point, Newton steps on `(u, v)` maximizing `x`; a step that is not uphill
   (the Hessian not negative definite) is replaced by a short gradient step. Stop at a step below a tolerance
   or a maximum count.
3. **Feedback.** Re-refine every earlier direction, and re-fit its power, against the model of all the others
   (cyclic refinement), for a number of rounds.
4. **Repeat** until `K_max` directions or the threshold stops detection.

**The threshold.** For a fixed direction, `x` under noise alone is distributed as `Gamma(L, 1) / L`. The
threshold on `x` is that distribution's upper tail at `P_FA / D`, the false-alarm budget per job
union-bounded over the `D` grid points, and `J`'s threshold follows.

**The derivatives.** `x = n / d` with `n = a^H M a`, `d = a^H W a`. The steering vector's derivatives are
elementwise products by the element indices -- `da/du = j pi m * a`, `da/dv = j pi n * a`, and the second
derivatives likewise -- so a Newton step needs `M a`, `M da/du`, `M da/dv`, `W a`, `W da/du`, `W da/dv`
(six 16 x 16 matrix-vector products), then the 2 x 2 gradient and Hessian of the ratio.

**The steering vector in hardware.** `a(u, v)` is two CORDIC rotations, `exp(j pi u)` and `exp(j pi v)`, their
powers up to 3, and their 4 x 4 outer product: 16 complex multiplies. The derivatives need no more rotations.

## The parameters

| parameter | value | why |
|---|---|---|
| `K_max` | 3 | every job on Denver, 98.6% on Munich, has the rank of `Q - I` at 3 or under ([workload](workload.md)) |
| grid | 16 x 8 in `(u, v)` | about four points a beamwidth of the 4 x 4 array in `u`, eight over the elevations in `v` |
| `u` range | -0.9 to 0.9 | the sector's +-60 degrees and a margin |
| `v` range | -0.42 to 0.06 | elevations of about -25 to +3 degrees, the scenes' |
| `P_FA` | 0.01 a job | one spurious direction in a hundred empty subbands |
| Newton steps | at most 6, tolerance 1e-4 in `(u, v)` | converges in 2 to 4 from a grid point |
| refinement | 1 round of 2 steps a direction, after each new direction | most of the feedback's gain ([metric](metric.md)) |

`examples/cov_nomp/bench/golden.py` holds them in `Params`, the estimator in `Nomp`.

## The work

The golden counts its work per job in complex multiply-accumulates (`Work`), written for clarity, not cost:

| step | complex MACs |
|---|---|
| grid detection (128 points, two quadratic forms each) | 69,632 |
| a model update (`W` by Woodbury, `M = W R W` dense) | 16^2 k + 2 x 16^3 |
| a Newton step (six matrix-vector products and the dot products) | 1,728 |
| a power re-fit | 544 |

A job costs 70 thousand complex MACs when it finds nothing, 156 thousand with one direction, 284 thousand
with two and 370 thousand with three (Denver, `python -m examples.cov_nomp.bench.golden`). What varies is how many
directions it finds, how many Newton steps each takes, and how many refinements follow. Three savings are left
for a design to find: the first grid search as a 2-D FFT of `R`'s lag sums (the array is uniform), model
updates of rank one instead of dense products, and warm starts from the neighbouring subband or the previous
slot, which share interferers.

## Assumptions

- The noise is known: unit power per element, after calibration.
- The interference is synchronized: neighbouring cells' UEs arrive within the cyclic prefix, so each subcarrier
  and symbol is a clean snapshot ([workload](workload.md)).
- The interferers lie within the sector's view; near endfire the 4 x 4 array aliases.
- Directions are points. A multipath interferer whose paths decorrelate across the subband is a few points at
  best; what a few points cannot represent is the bias the metric's best K-path fit measures.
