---
title: The interfaces
parent: Interference covariance by Newtonized OMP
nav_order: 5
summary: "How the host drives the estimator, and how models reach their user: a ring of fixed-size command descriptors in memory and a doorbell, one list a slot. A command averages raw per-RB covariances over a set of RBs and a prior average, estimates directions and powers on the average (warm-started, with caps and a deadline), and scores a set of RBs against the model; results go to memory at addresses the command names. Commands retire in order: each writes a status record, and those flagged also push a notification -- so a notification for command n means every command up to n is complete. Models reach the downstream task by a mailbox (host) or a stream (device), never read blind. The records' layouts, the configuration, the status codes and the errors."
---

# Interfaces

The host runs the policy -- which RBs to pool, with what weight on the past, which to re-estimate and how
hard, which to score -- and the device runs the arithmetic. Once a slot, after the receiver has written that
slot's raw covariances, the host writes a list of commands into a ring in memory and rings a doorbell. The
device works through them, writes each result to the address its command names, and retires the commands
in order.

The layouts below fix the fields and their sizes. The number formats inside them (where a field says
*complex*, *fixed*) are settled by the golden's fixed-point step; until then a complex entry is a 64-bit
container, 32 bits a part. Every message is a `DataSchema`, written and read through its generated code.

## Memory the device reads and writes

| region | written by | read by | layout | address |
|---|---|---|---|---|
| raw covariances | the receiver, every RB every slot | the device | `R`: 16 x 16 complex, 2 KB | `raw_base + ((sf mod raw_depth) x 273 + rb) x raw_stride` |
| command ring | the host | the device | `CovCmd`, 192 bytes an entry | `ring_base + (i mod ring_depth) x 192` |
| averages | the device | the device (as a prior), the host if it wants | `CovRec`: a 16-byte header and `R` | the command's `r_dst`, and later its `prev_addr` |
| models | the device | the device (warm start, scoring), the host | `ModelRec`, 48 bytes | the command's `model_dst`, and later its `model_src` |
| scores | the device | the host | `ScoreRec` a scored RB, 12 bytes, in RB order | the command's `score_dst` |
| statuses | the device | the host | `StatusRec`, 16 bytes | `status_base + (tx_id mod status_depth) x 16` |

The raw ring holds `raw_depth` slots; a command may name any slot still in it.

## Configuration: the register bank

Written once at start and committed (`MemSlaveRegBank`, its `cfg_type`):

| `CovCfg` field | bits | meaning |
|---|---|---|
| `ring_base`, `raw_base`, `status_base` | 64 each | the regions above |
| `ring_depth`, `raw_depth`, `status_depth` | 16 each | entries, slots, records |
| `raw_stride` | 32 | bytes between RBs in the raw ring |
| `log_pfa` | 8 | the false-alarm budget a job, as `-log10 P_FA` in tenths (20 = 0.01); the detection threshold follows from it and each average's `L_eff` |
| `max_inflight` | 8 | jobs in the solver at once, at most its slots |

Its status (`status_type`), the latest whenever read: `retired` (the last `tx_id` retired), `now` (the
device's tick counter, 250 MHz, 32 bits), `error` (a fatal code, below, or 0).

## The doorbell: a queue in

`Doorbell(first: u32, n: u16)` -- commands `first .. first + n - 1` are in the ring. One write is one
doorbell; the queue holds several, so the next slot's list may be rung before this one finishes.

**Ordering on the host side.** The ring is in memory and the doorbell on the device: two slaves, and the bus
keeps order only behind one. The host waits for its ring writes to be acknowledged (a barrier) before
writing the doorbell.

**Flow control.** The host keeps at most `ring_depth` commands not yet retired, and at most `status_depth`
retired but not yet read; the notifications tell it how far the device has got.

## The command: `CovCmd`

| field | bits | meaning |
|---|---|---|
| `tx_id` | 32 | the command's number; consecutive across the ring (`first`, `first + 1`, ...) |
| `flags` | 16 | `AVG` average, `EST` estimate, `WARM` warm-start from `model_src`, `SCORE` score, `IRQ` notify when retired, `FENCE` wait until everything before has retired, `PUBLISH` send the model to the downstream task when retired (below) |
| `sf` | 16 | the slot whose raw covariances this command reads |
| `avg_mask` | 288 | the RBs of slot `sf` to average (273 bits, a word's padding) |
| `prev_addr` | 64 | a prior average (`CovRec`) to fold in; read when `w > 0` |
| `w` | 16 | the prior's weight, unsigned fixed point `<16,0>`: 0 none, up to just under 1 |
| `r_dst` | 64 | where the new average goes; 0 to not write it |
| `model_src` | 64 | the model to warm-start from (`WARM`), and to score against when there is no `EST` |
| `model_dst` | 64 | where the new model goes (`EST`) |
| `k_max` | 8 | directions at most, 1 to 4 |
| `niter` | 8 | Newton steps at most, a new direction |
| `refine` | 8 | refinement rounds after each new direction |
| `tol` | 16 | stop a direction's Newton steps when the step in `(u, v)` is under this, `<16,0>` |
| `score_mask` | 288 | the RBs of slot `sf` to score |
| `score_dst` | 64 | where the scores go |
| `deadline` | 32 | the device tick by which the estimate is needed; 0 none |
| `pub_mask` | 288 | with `PUBLISH`, the RBs the model is for |

192 bytes with padding. What a command does, in order:

1. **Average** (`AVG`). `R = w Prev + (1 - w) C`, where `C` is the mean of the raw `R` over `avg_mask` (its
   `L = 168 n` snapshots for `n` RBs) and `Prev` the record at `prev_addr`. The snapshot count follows the
   same rule, as for independent snapshots: `L_eff = 1 / (w^2 / L_prev + (1 - w)^2 / L_C)`. Written to `r_dst`
   with its header. With no `AVG`, the command works on the record at `prev_addr` as it is.
2. **Estimate** (`EST`). The N-OMP of [the theory](theory.md) on `R`, its threshold from `L_eff` and
   `log_pfa`. With `WARM`, the directions of `model_src` are refined first (Newton, then their powers),
   then the search continues for more. Caps: `k_max`, `niter`, `refine`, `tol`. If `deadline` passes, the
   estimate stops at the end of its current pass and keeps what it has. The model goes to `model_dst`.
3. **Score** (`SCORE`). Each RB of `score_mask`, its raw `R` from slot `sf`, against the model -- this
   command's new one with `EST`, else `model_src`: `S = U^H R U` with `U` an orthonormal basis of the
   model's directions, the in-model deviance against `U^H Q^ U`, and the power outside the model,
   `e = tr R - tr S`. One `ScoreRec` an RB to `score_dst`, in RB order.
4. **Retire.** When every command before it has retired and the memory writer has confirmed each of its
   writes, its `StatusRec` is written; then, with `IRQ`, a notification; with `PUBLISH`, the model to the
   downstream task.

Any of the three steps may be left out; a command with none still retires (a marker).

## The records

**`CovRec`** -- an average: a header, then `R` (16 x 16 complex, row major).

| field | bits | meaning |
|---|---|---|
| `l_eff` | 32 | effective snapshots, unsigned fixed point `<32,24>` |
| `sf` | 16 | the newest slot in it |
| `n_rb` | 16 | the RBs of that slot in it |
| (padding) | 64 | |

**`ModelRec`** -- a model: up to four directions.

| field | bits | meaning |
|---|---|---|
| `k` | 8 | directions |
| `code` | 8 | as the command's status: `OK`, `CAPPED`, `LATE` |
| `sf` | 16 | the slot of the average it was fitted on |
| `l_eff` | 32 | that average's |
| `u[4]`, `v[4]` | 16 each | the directions, signed fixed point `<16,1>` |
| `p[4]` | 32 each | per-element powers over the noise, unsigned fixed point `<32,12>` |

**`ScoreRec`** -- an RB's score: `rb` (16), `d_in` (32: the in-model deviance, unsigned `<32,20>`), `e_out`
(32: the power outside the model, unsigned `<32,20>`), padding to 12 bytes. The host combines them; the residual check
(`examples/cov_nomp/checks/residual.py`) found the two together rank RBs as well as a full grid search.

**`StatusRec`** -- `tx_id` (32), `code` (8), `k` (8), `passes` (8: trips round the solver), `steps` (16: Newton
steps), `n_scored` (16), `t_done` (32: the tick it retired).

**The notification** -- one 32-bit word on the queue out, the `tx_id` of a retired command with `IRQ`. Its
interrupt line is high while the queue holds at least its threshold of words; the host sets 1, so the line
rises on the first notification and falls when the host has read them all.

## Publishing to the downstream task

The downstream task ([Metric](metric.md#at-the-time-of-use-the-downstream-task)) uses a model only once
something has said it is complete. A CPU passes data by loads and stores, so the message is memory-mapped,
in the same pattern as the command ring: the data in memory, then a short message written after it, then a
release.

**The mailbox.** The downstream task has a queue in on the bus. After the notification that covers a model,
the host -- having waited for nothing more, since the device's writes are confirmed before it notifies --
pushes

| `Publish` field | bits | meaning |
|---|---|---|
| `seq` | 32 | the publication's number, consecutive |
| `model_addr` | 64 | a `ModelRec` in memory |
| `rb_mask` | 288 | the RBs it is for |

The task copies the model when it reads the message and stamps the time; from then on it holds that model
for those RBs. It returns `Release(seq)` on its queue out, and the host does not reuse the buffer before then
-- or rotates two buffers per RB group, which the release makes safe. A message is a few dozen bytes, so even
a publication per RB is a few hundred uncached stores a slot; the models themselves never cross the bus as
stores.

**Or the device publishes.** A command with `PUBLISH` (a seventh flag) and a `pub_mask` names the RBs its
model is for; `retire`, once the model's write is echoed, sends `Publish` with the model itself on a stream
out of the device to the task -- no notification, no host. Faster, but the host no longer chooses what is
used (keeping an old model when a new one came back `CAPPED`, say). The two are compared in the study.

## Status codes and errors

| code | meaning | then |
|---|---|---|
| `OK` | done within its caps | |
| `CAPPED` | stopped by `k_max` with the threshold still exceeded, or by `niter` before `tol` | the model is written; the host may re-run it |
| `LATE` | stopped by its deadline | the model written is the one it had |
| `BAD_SEQ` | a `tx_id` not one more than the last | fatal |
| `BAD_CMD` | `k_max` outside 1 to 4; `EST`, `SCORE` or `WARM` with no model to use; a mask bit past RB 272 | fatal |
| `BUS` | a read or write answered with an error | fatal |

A fatal error is [command-response's](../../guide/systems/command_response.md): the device writes the
command's status with the code, sets `error` in the register bank, pushes a notification whatever its
`IRQ`, and takes no more commands until a reset. Commands before it have retired; none after it are begun.
