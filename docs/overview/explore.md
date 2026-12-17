---
title: Explore designs
parent: Get started
grand_parent: Waveflow
nav_order: 3
summary: "Design-space exploration, Waveflow's purpose, for readers new to it: a design has choices, each set of choices is a design, and the best one depends on timing under realistic traffic, which only a simulation of the whole design shows. On a Sionna-traced emitter detector (648 designs), Waveflow's calibrated simulation gives the RTL's answers in seconds instead of most of an hour, an optimizer finds the best design with 2.4 to 3.4 times less tool time, a cheaper RTL shortcut picks a design 32% slower, and in 44 pilot runs agents found the optimum with 1.1 to 3.5 times less tool time. Preliminary; every number links to its source. Exploring a design of your own with an agent is being made general."
---

# Explore designs

A first answer gives you *a* design ([Try it](./try.md)). Hardware is a choice among many: how many
units, how deep a buffer, how wide a lane, what is shared. Each set of choices is a different design, with
a different cost, speed and accuracy. **Design-space exploration** is the search for the set that best meets
your goal -- and it is what Waveflow is for.

> **Status: preliminary.** Each step below is measured, on one design problem, with Vitis HLS, Vivado and
> xsim 2025.1; the agent comparison rests on pilot runs, and the scored study is next
> ([Agentic design-space exploration](../evaluation/agentic_dse/index.md)). Exploring a design of your own
> with an agent works today for designs set up like the study's examples; making that general is being
> worked on.

## Why it is hard

Two things make it hard. The space is large: a handful of parameters gives hundreds or thousands of
designs. And the answers that matter are slow: when timing depends on the data (shared units, queues,
bursts of traffic), the only way to know whether a design keeps up is to simulate all of it on long,
realistic traces, and at the register-transfer level (RTL) that takes most of an hour per design, after
synthesis. Nobody can measure every design, so the skill is in choosing which few to measure
([Why Waveflow](./motivation.md)).

Waveflow adds a third kind of evaluation between the algorithm's model (no timing) and the hardware tools
(slow): **pysim**, a bit-exact simulation of the whole design whose timing is calibrated block by block
against the RTL, and checked against it ([How it works](./how_it_works.md)).

## An example: an emitter detector for a cellular site

The study's design ([the site study](../examples/aoa_detect/site_study.md)) watches twelve streams of a
three-sector site, ray-traced with NVIDIA Sionna RT through a city scene, searches them for arrivals and
estimates their direction. Eight parameters -- how the capture is buffered and how deep, the number of
search and check units, the search lanes, the credits, whether to catch up -- give **648 designs**, 516 of
which fit the part (an `xczu48dr` RFSoC at 250 MHz). The goal: the lowest delay (the 99th percentile) with at
most 5% of blocks in error, at three sizes of the part.

![Resource level against block delay p99 at load 0.75: each point a design; the step line is the best design at each size](../examples/aoa_detect/images/site_front.png)

*Each point is a design simulated in pysim; the step line is the best design at each size of the part
([the front](../examples/aoa_detect/site_study.md#the-front)).*

What was measured
([the results at a glance](../evaluation/agentic_dse/index.md#the-results-at-a-glance)):

- **pysim gives the RTL's answers.** On the study's three reference designs, at RTL and in pysim on 1,000
  blocks: the same detections, the same decisions, the same block-error rates, and the delay's 99th
  percentile within 10 cycles of 4,706 to 6,613
  ([the simulator gives the RTL's answers](../evaluation/agentic_dse/index.md#1-the-simulator-gives-the-rtls-answers)).
- **In seconds instead of most of an hour.** 10 to 16 seconds of pysim per design, against about 0.7 hours
  of RTL simulation for 2,000 blocks
  ([what each step costs](../examples/aoa_detect/site_study.md#what-each-step-costs-at-c--12)).
- **The search gets cheaper.** The same optimizer finds the best design in 15 to 17 tool-hours with pysim,
  against 37 to 57 at RTL: **2.4 to 3.4 times less tool time**. Synthesis, the same in both, is most of what
  remains ([the simulator makes the search cheaper](../evaluation/agentic_dse/index.md#2-the-simulator-makes-the-search-cheaper)).
- **The usual shortcut misleads.** Simulating fewer blocks at RTL to save time makes the best design look
  worse than it is, and the search settles on one 32% slower
  ([the same section](../evaluation/agentic_dse/index.md#2-the-simulator-makes-the-search-cheaper)).
- **Agents use it.** In 44 pilot runs, agents with a budget of tool time all found the best design; those
  with pysim needed **1.1 to 3.5 times less tool time**, for under a dollar a run
  ([agents use it](../evaluation/agentic_dse/index.md#3-agents-use-it)).

## How an agent explores

The agent works like an engineer with a budget of tool time. It is given the design's parameters, the
goal and the tools -- the algorithm's model, synthesis, RTL simulation and, with Waveflow, pysim -- each
charged what it costs. It decides which designs to evaluate, with which tool, and submits its best; the
answer is confirmed at RTL. The method is written for the agent as a skill and a short description of the
design, and the tools are served to it by a small service that keeps the account
([Agentic DSE](../guide/dse/index.md) has the details).

## Exploring your own design

Today this works for designs set up like the study's examples: the design's parameters declared, an
adaptor that builds and measures any point, and a description of the problem for the agent
([the DSE problem](../guide/dse/problem.md), [the service for a user](../guide/dse/service.md#the-service-for-a-user)).
Taking a design from a first answer to one an agent can explore, without that setup by hand, is the part
being worked on now ([Build with an agent](./agents.md)).
