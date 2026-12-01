# Plan (proposal): the DSE-cost replay and the agentic study on the site (cache v7)

**Status: PROPOSAL, 2026-12-01, written overnight while the user slept. Nothing here is built or run; the
decisions marked "the user's" are open.** The paper's path, step 4 (`plans/aoa_buffer_pool.md`, *The model
frozen for the paper*): the DSE cost (the black-box replay) and the agentic study, on the same records as the
front. Both exist for the C = 8 study (`dse/replay.py`, `docs/examples/aoa_detect/optimizer.md`;
`plans/aoa_agentic.md`, decided 2026-11-29 on the v3 space). This is what moving them to the site takes.

## What carries over

- **The replay** (`dse/replay.py`): TPE over a measured table, a simulated clock with 4 worker slots, every
  step priced by `dse/costs.py`; arms RTL on the full trace, RTL on short prefixes then confirmed, pysim then
  confirmed, random, and the pysim sweep. It reads `table(model, blocks)` from the cache and scores by
  `score()` / `acceptable()`.
- **The agentic harness** (`examples/dse_cg/`: the service, the brief, `run_agent.py`, `prereg.py`), with a
  design adaptor per study.
- **pysim stands in for RTL**: on the site the lab ran the whole DUT at RTL against pysim (the ring's five
  designs, Part D of `plans/aoa_site_c12_rtl.md`; the pool's two, *At RTL: the pool's whole DUT*; six more
  next) -- every count and the per-block rates exact, the p99 within 9 cycles. So the table pysim makes is the
  table RTL would make, as v3 argued from Part E.

## What has to change

1. **The objective** (the user's): the site's rule is per-block -- block error (miss + false alarm against the
   golden) within 5%, then the block delay p99. Proposed: the hard objective, `acceptable(r)` := block error
   ≤ 5%, `score(r)` := block delay p99; the levels the rule's, 50%, 65% and 80%. (The soft objective of v3, J
   = p99 (1 + loss / 1%), would become p99 (1 + error / 1%).)
2. **The tables**: every design (516 that fit) at the full trace and at short prefixes. The full trace: the
   2,000 blocks of v7 (three seeds; the replay's v3 used one). Short prefixes: proposed 500 and 200 blocks of
   seed 1 -- pysim, about 15 minutes each on 4 cores, no tool. (The 10,000-block runs exist for ten designs
   only, so they cannot be the full trace.)
3. **The costs at C = 12** (`costs.py`): the block configurations of a site design (the capture: ring or pool,
   R, catch-up, the bank shape; the units at C = 12; the controller at C = 12; the crossbar at 512 / 256
   bits), each csynth and implementation time from the lab's records at C = 12 (Vitis / Vivado 2025.1), and
   **xsim of the whole DUT at C = 12: about 1,170 cycles a second** (the pool's two designs, 458,660 cycles in
   392 to 395 s, one search and one check unit; more units to be measured on the six). At 2,083 cycles a block,
   2,000 blocks are about an hour of xsim a design, 500 about 15 minutes. The lab has most of these numbers in
   its records; the six designs' runs give the rest.
4. **The truth for the regret**: the table itself (pysim = RTL above), at the full trace.

## The agentic study on the site

`plans/aoa_agentic.md`'s decisions (K = 2 designs per level, synthesis-only submissions confirmed by the
scorer, 24 and 96 tool-hours on 4 slots, 5 runs per arm per budget) were taken for the v3 space. Whether they
carry over is the user's; the site's slower xsim (an hour a design at 2,000 blocks) makes 24 tool-hours very
short for the traditional arm, which is the point of the comparison but worth a pilot. The adaptor
(`AoaAdaptor`) would take the site's space (ring and pool, `space.designs("v4") + designs("v4_pool")`), the
workloads (`siteg` at the table's lengths) and the C = 12 block configurations.

## Proposed order

1. The short-prefix tables (pysim, no decisions needed beyond the lengths): about half an hour.
2. `costs.py` at C = 12 from the lab's records, each number with its source; the six RTL designs' xsim times.
3. The replay on the site (`replay.py --version v7 ...` with the per-block objective), its page.
4. The agentic study: the user's decisions above, a pilot, the pre-registration, then the runs.

## For the user

- The objective and levels (1 above).
- The short-prefix lengths (2).
- Whether the agentic study's v3 decisions carry over, in particular the budgets.

## Decided (the user, 2026-12-01)

- **The replay**: the proposals above -- the hard objective (block error at most 5%, then the block delay
  p99), the levels 50%, 65% and 80%, the full trace 2,000 blocks and the short prefixes 500 and 200
  (`dse/replay_site.py`).
- **The agentic study**:
  - one budget, **48 tool-hours** on 4 worker slots (about 12 hours of wall time);
  - **one design per level** submitted;
  - submissions need synthesis only: the **scorer confirms** each at RTL, charged to both arms alike;
  - **3 runs per arm** to start (6 sessions); more only if the arms are close;
  - the **same model** for both arms, named in the paper;
  - **a pilot** run per arm on a small budget, read by hand, before the scored runs.

What one RTL run of 2,000 blocks costs in the price list (xsim 2025.1, C = 12, the model calibrated on the
pool's whole-DUT run alone, 1,162 cycles a second): 4.17 million cycles, about **1.0 hour** with one 16 x 16
search unit, 1.9 with two, 3.75 with four (0.35 hour with one 8 x 8), plus about two minutes of build.
