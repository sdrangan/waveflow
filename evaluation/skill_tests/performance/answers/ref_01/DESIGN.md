# Gainer: timing model and estimate (reference answer)

## The timing model

Each stage is timed by phases of its own, between handshakes at its own ports:

| stage | phase | pattern | span(s) | feature | seed | why |
|---|---|---|---|---|---|---|
| `Recip` | `div` | sequential (`timeout`) | `s_cmd.last` to `m_tok.first` | none | 76 cycles | a divider that is not pipelined: the same time per job |
| `Apply` | `loop` | pipelined (`pipeline`) | `lat`: `s_x.first` to `m_y.first`; `fill`: `m_y.first` to `m_y.last` | `nwords` | `lat` 6, `fill` `nwords - 1` | one loop at II=1, a word a cycle |
| `Apply` | `status` | sequential (`timeout`) | `m_y.last` to `m_status.first` | none | 2 cycles | after the loop |

The seeds are placeholders from the bodies' structure. They are not measurements and are not tuned to
the lead's numbers. Each stage is **calibrated alone, in its own harness, at RTL**:

- `python gainer_build.py --through recip_calib_phases`, then `--through apply_calib_phases`.
- Each runs the stage's `workload("calib")` traced at RTL and fits each span.
- The fit is filed under the stage's identity in `calib/` (`ModuleStore`), and pysim loads it wherever
  the stage sits.

The calibration workloads:

- `Recip`: 10 commands spaced 200 cycles apart, so each span is the divider's own time and not a wait
  in a queue.
- `Apply`: jobs of 2 to 4096 samples, each token and its samples spaced so the loop is idle when they
  arrive. The workload covers the whole production range, so no length is extrapolated past a measured
  one. Two interior lengths, 48 and 500 words, are held out to test the fit (`calib_holdout`).

**The composite has no timing of its own.** Its pysim runs after both calibrations (`dag.require`) and
loads their records. **The lead's RTL run is the check, never a fit**: `test_gainer.py` compares the
composed pysim's last status with the RTL's 429 cycles, within 2%, and is skipped until both stages are
calibrated.

If the check misses, the miss names something not yet modelled: a stage, a lead (Apply waiting on its
token rather than its samples), or a link. That something gets a phase and a harness. We would not
change a constant until the composite matches 113 / 235 / 429: such a constant would be right only for
this scenario.

## The lead's question

At 250 MHz, with the stages overlapping across jobs (the token link holds 4), a job's interval is the
slower stage's time per job:

| quantity | value | source |
|---|---|---|
| `Apply`, per job | about `n/2 + 8` cycles: `n/2` words at II=1, plus latency and status | the body's structure (II=1 is csynth's, to be confirmed by `apply_calib_phases`) |
| `Recip`, per job | **about 96 to 100 cycles** | *inferred* from the lead's composite run: jobs 0 and 1 end 122 cycles apart, of which 24 are job 1's extra words, so about 98 cycles a job are the divider's; to be **measured** alone by `recip_calib_phases` |
| 64-sample jobs | `max(~97, 40)` gives about 97 cycles per job, so about 64 / 97 x 250 MHz = **about 165 Msamples/s** | the two rows above |
| 4096-sample jobs | `max(~97, 2056)` gives about 2056 cycles, so **about 498 Msamples/s** | the two rows above |

**So no: for 64-sample jobs one block per channel does not keep up.** The divider limits it to about
165 of the 200 Msamples/s. (The seed of 76 cycles would have said 210 Msamples/s, a yes. That is why a
seed is not an answer.) For 4096-sample jobs it keeps up with room to spare. The fix belongs in
`Recip`, and its options are:

- a pipelined divider (II=1 across jobs);
- a reciprocal look-up table;
- two dividers taking jobs in turn.

Each is a change to that stage alone, and is recalibrated alone. This should be confirmed by measuring
`Recip`, which is cheap, before redesigning it.

**Resources: not known yet.** No stage has been synthesized, and no platform record covers these
bodies. The numbers come from each stage's csynth (`recip_csynth`, `apply_csynth`, in the build DAG)
once the bodies exist. Eight copies add, and the routing and clock are then checked by building. The
following is a rough guess, labelled *assumed*:

- `Apply` has two 16 x 24-bit multipliers, a few DSPs.
- `Recip` is a serial divider, a few hundred LUTs.
- Eight blocks would then be well under 1% of the xczu48dr's 425,280 LUTs and 4,272 DSPs (the part's
  totals, from its datasheet, or from any csynth report on the part).

Throughput, not area, is the constraint here.
