---
title: CG on the vector unit, theory
parent: CG as a vector program
nav_order: 1
---

# Theory

## The algorithm

Conjugate gradient solves `A X = B` for a Hermitian positive definite `A` (`k × k`) and `n`
right-hand sides (`B`, `k × n`). Every column is its own CG problem, with its own `alpha` and `beta`.
From `X = 0`, `R = B`, `P = R`, `rz = Σ|R|²`, each iteration is (`q_V` quantizes to the register
format of `V`; `w` widens a dividend by `g_div` fraction bits; `/` is a divide with a zero guard):

| step | | done by |
|---|---|---|
| 1 | `S = q_S(A P)` | the systolic array (here: the harness) |
| 2 | `ps = q_ps(Σ_k Re(conj(P) S))`, per column | the vector unit |
| 3 | `alpha = q_alpha(w(rz) / ps)`, 0 if `ps == 0` | the vector unit |
| 4 | `X = q_X(X + P alpha)` | the vector unit |
| 5 | `R = q_R(R − S alpha)` | the vector unit |
| 6 | `rz' = q_rz(Σ_k |R|²)` | the vector unit |
| 7 | `beta = q_beta(w(rz') / rz)`, 0 if `rz == 0` | the vector unit |
| 8 | `rz = rz'` | the program (a renaming) |
| 9 | `P = q_P(R + P beta)` | the vector unit |

Every product and sum before a `q_` is exact, so any summation order gives the same bits: the
hardware may reduce in any order and stay bit-exact with the model (`waveflow/linalg/cg.py`).

**The split.** Step 1 is a matrix product, the [systolic engine](../systolic/index.md)'s job; steps 2-9
are vector work on `k`-long columns. The vector unit takes `B` and each `S`, and gives back each `P`
(for the next `S`) and the final `X`.

## The parameters

| parameter | value | why |
|---|---|---|
| `Kmax × Nmax` | 8 × 32 | the largest job: an `8 × 8` system, 32 right-hand sides |
| lanes `L` | 4 (2 and 8 measured) | columns a register group holds; `n / L` column groups |
| iterations `nit` | 3 (1 to 8 tested) | CG on an `8 × 8` system converges in few iterations |
| formats | the `W12g8` set: 12-bit vectors, `alpha`, `beta`; 20-bit `ps` and `rz` | the CG core's calibration build ([Golden](golden.md#the-formats)) |
| data words | 64 bits (128 measured) | the unit's input and output ports |
| part, clock | xczu48dr, 250 MHz (4 ns) | the platform the unit is calibrated on |

The metric is bit-exactness with `waveflow.linalg.cg`; the cost metric is cycles a job against the
dedicated `CgVectorUnit` on the same part, formats and tool.

## Assumptions

- The column groups are independent problems, so their work can be reordered freely.
- `A` stays with the systolic array; the unit never sees it.
- One job is one solve of at most `Kmax × Nmax`; a wider right-hand side is several jobs, a column
  block each (the `rhs_<n>` workloads).
