---
title: Metric
parent: Interference covariance by Newtonized OMP
nav_order: 3
summary: "A job's estimate is scored by the log-eigenvalue distance of its parametric covariance to the truth, less the best K-path fit's: regret, so a scene's bias floor does not count against a design. The estimate is scored at the time it is used -- a deadline after the job's slot -- so a late one counts as the estimate held then, stale or none: delay and quality become one number. Reported as regret against deadline, over a matrix of scenes and loads. The golden's regret against its iteration budget on Denver and Munich."
---
# Metric

## A job's distance to the truth

An estimate `theta` is a few directions and powers; its covariance is `Q(theta) = I + sum p_k a_k a_k^H`. Its
distance to the job's truth `Q` is the log-eigenvalue distance

    d1(Q, Q(theta)) = sum_i |ln lambda_i|,     lambda_i the eigenvalues of Q^-1 Q(theta)

(and `d2 = sum ln^2 lambda_i`, the squared affine-invariant distance, beside it). A miss and a phantom of the
same strength cost the same, power errors count in dB, angle errors count by the energy they leak relative to
the noise, and weak components weigh little. Totals are normalized by the empty report's, `d1(Q, I)`, so 0 is
exact and 1 is reporting nothing.

## Regret

A few point directions cannot represent everything: a multipath interferer whose paths decorrelate across the
subband, or more interferers than `K_max`. The part of `d1` that no estimate of `K_max` directions can remove
is the scene's, not the design's. So a job's score is its **regret**,

    regret = d1(Q, Q(theta)) - d1(Q, Q(theta*)),

with `theta*` the best `K_max`-direction fit to the truth itself: the same algorithm run on `Q` with a generous
budget (20 Newton steps, 3 refinement rounds of 5). That is an approximation to the optimum, and the bench
freezes it per job.

## At the time of use

A job arrives when its slot's samples are complete; its estimate is used at a deadline -- the start of the slot
in which interference-rejection combining or the scheduler needs it. The score of a job is the regret of
**the estimate held at its deadline**: its own if it finished, else the last estimate for that subband from
an earlier slot (stale), or none (the empty report). Lateness costs regret by itself, so a design is described
by one curve: **regret against deadline**.

## The scenario matrix

| axis | values |
|---|---|
| scene | Denver (near line of sight), Munich (rich multipath); more to come ([workload](workload.md#the-scenes)) |
| our cell's load | sets the jobs a slot: the fewer RBs used, the more jobs |
| the neighbouring cells' load | sets the directions a job, and so the work |
| deadline | from the end of the job's slot to a few slots after |

For each point: the mean regret per job and its 90th percentile, the fraction of jobs that missed their
deadline, and the design's resources. Means are over long runs -- thousands of slots -- because the tail is set
by bursts of busy slots.

## The golden's regret against its budget

Without timing, the golden's regret on 40 slots of each scene (normalized by the empty report's
total; `python -m examples.cov_nomp.figures`):

| budget | Denver regret | Munich regret | work a job (thousand complex MACs, Denver / Munich) |
|---|---|---|---|
| grid only | 0.309 | 0.225 | 218 / 215 |
| 1 Newton step | 0.092 | 0.060 | 182 / 190 |
| 2 Newton steps | 0.086 | 0.057 | 184 / 193 |
| 6 steps + 1 refinement round (the default) | 0.057 | 0.030 | 200 / 217 |
| 6 steps + 3 refinement rounds | 0.055 | 0.028 | 229 / 258 |
| the best 3-path fit's own `d1` | 0.010 | 0.214 | |

Newton is worth most of it: a single step cuts the grid's regret by three to four, the refinement by another
one and a half to two. In absolute `d1` Munich looks flat -- its floor of 0.214 dominates -- but its regret falls as much as
Denver's: the bias belongs to the scene, and regret takes it out. A grid-only estimate also costs more, not
less: its rough directions leave energy behind that the grid finds again as extra directions.

![The golden's regret against its iteration budget, Denver and Munich](images/regret_budget.png)
