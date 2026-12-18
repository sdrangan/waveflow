---
title: CG on the vector unit, architecture
parent: CG as a vector program
nav_order: 4
---

# Architecture

The hardware is the [vector unit](../../guide/dsp/vecunit/architecture.md), unchanged: three
free-running tasks -- load, execute, store -- each taking its own program stream, joined by queues of
blocks. The **[block diagram](diagram.html)** is drawn from `CgVecUnit` itself: double-click a block to
look inside, hover for its resources. Everything particular to CG is in two places: the configuration
the unit is built with, and the programs it is sent.

## The configuration

`cg_program.cg_config(formats)` builds a `VecUnitConfig` from a `CgFormats`. Per column group `g` of
`L` columns (`Nmax / L` groups, 8 at `L` 4):

| | what | where |
|---|---|---|
| vector groups | `X_g, R_g, P_g, S_g` | groups `4g .. 4g + 3`: one a bank, so a pass reads four banks without conflict |
| scalars | `ps_g, alpha_g, beta_g, rz_g, rz2_g` | five a column group |
| input queues | `B`, `S` | landed by the loader |
| output queues | `P`, `X` | sent by the store |

The unit is built for jobs up to `Kmax × Nmax = 8 × 32`, four banks, `g_div` from the formats, and no
result shift (`rs_max = 0`: CG's program does not use it).

## The program

`cg_programs(cfg, nit, k, n)` emits a job's three programs. Per iteration and column group, the
execute program is CG's steps 2-9:

```
wf.vlse.c      S_g, qS, g, G       # pass 1: S in, ps = q_ps(Σ Re(conj P · S))
wf.vdotr       ps_g, P_g, S_g
wf.sdivz       alpha_g, rz_g, ps_g # alpha (0 if ps == 0)
wf.vmacc.vs.c  X_g, alpha_g, P_g   # pass 2: X = q_X(X + P·alpha)
wf.vnmsac.vs.c R_g, alpha_g, S_g   #         R = q_R(R − S·alpha)
wf.vdotr       rz2_g, R_g, R_g     #         rz' = q_rz(Σ|R|²), on the new R
wf.sdivz       beta_g, rz2_g, rz_g # beta (0 if rz == 0)
wf.vmadd.vs.c  P_g, beta_g, R_g    # pass 3: P = q_P(P·beta + R)
wf.vsse        qP, P_g, g, G       #         (after the last iteration: X to qX)
```

with `wf.qpop qS` and `wf.qpush qP` around each iteration. Two things the hardware never sees:

- **`rz = rz'` is a renaming.** The builder swaps the names `rz_g` and `rz2_g` each iteration, so no
  move instruction is needed.
- **The last iteration skips dead work** (`skip_dead`): its `R`, `rz'`, `beta` and `P` feed nothing,
  so its second pass is `X = X + P alpha` then `X` out, and there is no third.

The load program is `wf.ld qB` then one `wf.ld qS` an iteration; the store program one `wf.st` from
`qP` for each `P`, then one from `qX`. A steady `8 × 32` job of three iterations is 233 instruction
words.

## The order

The column groups are independent CG problems, so their work can be reordered. With
`order="kind"`, the default, the builder emits every group's pass 1, then every `alpha`, every pass 2,
every `beta`, every pass 3. The execute task fuses consecutive independent passes into one pipelined
run, and consecutive independent scalar instructions into another, so each kind becomes one run of
eight passes and each set of eight divides one scalar run on the pipelined dividers.

| order | pass runs a job | scalar runs a job |
|---|---|---|
| `"kind"` (default) | 11 | 5 |
| `"group"` (group by group, as listed above) | 46 | 40 |

Both orders give the same bits (`test_element_major_passes_and_the_full_last_iteration`); the counts
are `test_the_program_counts`. The order is what makes the program faster than the dedicated kernel,
whose loop serializes the column groups ([RTL](rtl.md#against-the-dedicated-kernel)).
