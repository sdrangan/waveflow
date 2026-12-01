---
title: Evaluation
parent: Waveflow
nav_order: 3.5
has_children: true
summary: "An honest assessment of Waveflow, measured rather than claimed: what each potential gain is, how it was tested, the numbers -- including where Waveflow is slower or does less than the alternative -- and what to improve. Starts with simulation speed, agent skills, timing fidelity and agentic design-space exploration; agentic design end to end will follow. Every number names the script that produced it, and the section is expected to change as the measurements do."
---

# Evaluation

Waveflow makes claims: one Python specification for simulation, synthesis and documentation; a
faster design loop than RTL; a platform an agent can design with. This section tests them, one
measurement at a time, and reports what it finds -- including where Waveflow is slower than the
alternative, does less, or has not been measured yet.

Three rules for every page here:

- **Every number has a script.** The page names the command that produced it, and the results file
  is committed beside the script, so a reader can rerun it and a reviewer can check it.
- **The comparison is against what people actually use**, not against a straw man -- and where a
  stronger baseline exists, the page says so.
- **The weaknesses are part of the result.** Each page ends with what is slow, what is not covered,
  and what to do next.

This is a living section: the numbers change as Waveflow does, and each page records when it was
measured and on what machine.

## The evaluations

- [Simulation speed](sim_speed/index.md) -- what a loosely-timed Python simulation costs against an
  untimed model and against RTL or gem5: per transaction, per frame, per job and per scheduler
  operation.
- [Agent skills](agent_skills/index.md) -- whether short skill files help an agent new to Waveflow
  follow its patterns. Six design skills, one test each, one run per arm on Opus and Sonnet: most
  tasks reach the ceiling with the MCP server alone, and the skill's effect shows on the weaker model,
  on details no worked example shows, and on the cost.

- [Timing fidelity](timing_fidelity/index.md) -- whether pysim's cycles match the RTL's, for compositions and
  not only blocks, and what checking it finds: a ledger of every discrepancy, classified as a pysim error,
  a real cost, a design flaw or a wrong conclusion drawn from RTL alone. So far 17, of which 5 design flaws
  and 3 wrong conclusions had passed their RTL gates.

- [Agentic design-space exploration](agentic_dse/index.md) -- whether an agent explores a hardware design
  space better with pysim than with the traditional tools alone. Preliminary: pysim gives the RTL's answers on
  whole designs (5 of 7 identical in every count and rate), the same optimizer needs 3.0 to 4.3 times less
  tool time with it, and in 44 pilot runs every agent found the optimum, the Waveflow arm with 1.1 to 3.5
  times less tool time.

Planned: agentic design end to end (an agent building a block from the docs).
