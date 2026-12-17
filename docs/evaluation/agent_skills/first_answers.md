---
title: "Agent skills: first answers"
parent: Agent skills
nav_order: 10
summary: "Can an agent with Waveflow give a useful first answer, in about a minute, to a vague question such as 'how would I build an OFDM channel estimator with Gaussian kernel regression in hardware'? The rubric (name the problem, mark assumptions, give the regimes where the design changes, say what is precomputed and supplied by the host, ask the deciding questions, offer next steps), the method (fresh prompts each round, run on the installed package), and round 1: eight runs on four prompts, and the three changes to the architecture skill they led to. Only the first answer is tested; the design and build steps after it are not yet."
---

# Agent skills: first answers

> **Status: round 1, first results.** The first answer now has the shape we want on the prompts tried,
> but these are single runs on four prompts, scored by one reviewer, and two runs of the same prompt on
> the same skill differed a lot. **Only the first answer is tested.** What comes after it (designing,
> building and exploring with an agent) is still being worked on, step by step. We expect the answers to
> improve as the repository gains worked examples.

## The question

A wireless researcher with no hardware background asks an AI assistant, *"how would I build X in
hardware?"* Their question leaves out most of what the design depends on: sample rates, sizes, the
number of antennas, the part. Can an agent with Waveflow's skills and examples give a useful first
answer in about a minute, one that teaches what the design depends on rather than guessing silently or
answering with a list of questions?

This is the entry point to everything else: if the first answer is wrong or tedious, nobody reaches the
simulation and the design-space exploration that are Waveflow's purpose.

## The answer we want

The `waveflow-architecture` skill asks for this shape (its section *When the question is open*):

1. **The problem in one line of signal processing**, and the reading chosen if the question allows several.
2. **The assumptions**, each marked as the agent's own.
3. **The map**: which kernels, adaptors and devices, and the closest worked example.
4. **What is precomputed, and who supplies it**: values that depend only on configuration (taps,
   interpolation weights and their normalization, a reference spectrum) are computed once and loaded by
   the host, so divisions and exponentials stay out of the hardware; and what would force them back in.
5. **How it depends on the parameters**: one rate check, and a small table of the regimes where the
   design changes.
6. **The two or three questions that decide the design**, most decisive first.
7. **A choice of next steps**: draw it, work it out at your numbers, what it would cost, start building.

And: about a screen; no resource figures unless asked (except one that rules an option out); no files,
no code.

## Method

- **Fresh prompts each round.** A prompt whose answer is written in the skill is not a test: in round 1,
  an agent given the preamble-detector prompt found the skill's worked example for it and repeated it,
  numbers included. Related examples in the repository are fine, and building from them is the point.
  A prompt is used for one round, then published here and retired.
- **The installed package, not a clone.** The package carries the guide and the curated examples, not
  this section, so the agent cannot read earlier rounds. Runs use a cloud environment whose setup
  script installs the latest Waveflow before the agent starts; its install is cached, so each round
  uses a fresh one.
- **Claude Code cloud sessions**, one session per run, the prompt as a person would type it. A chat in
  the claude.ai app has not been tested yet.
- **One reviewer** scores each answer against the shape above and checks every number in it.

## Round 1 (2026-12-17)

Four prompts, eight runs, as the skill changed under them: **v0**, before the open-question section;
**v1**, with it; **v2**, adding *what is precomputed and who supplies it*; **v3**, adding a short first
answer that ends with a choice of next steps. Times are to the end of the answer.

| prompt (in the person's words) | skill | time | what the answer did | missing |
|---|---|---|---|---|
| a 5G NR PRACH detector | v0 | 80 s | a sound map; quoted the FFT's resources correctly | called synthesis estimates "measured"; resources unasked |
| the same | v0 | 61 s | one shared FFT for both directions; rate check; resources left out, offered | -- |
| a preamble detector on one antenna, searching several Doppler offsets | v1 | 56 s, 44 s | repeated the skill's worked example | **not scored**: the answer is in the skill |
| an OFDM channel estimator using kernel interpolation from pilots | v1 | 48 s | kernel ridge regression; the weights precomputed; full against windowed weights, with a rate check; regimes; questions | did not say it chose that reading of "kernel interpolation" |
| an OFDM channel estimator for 5G NR DMRS pilots, Gaussian kernel regression | v1 | 55 s | found the precompute (no `exp`, no division) and that the 2-D regression separates on the DMRS grid | long; no regimes; no questions |
| the same | v1 | 65 s | regimes, including weights adapted per slot; questions | long |
| the same | v2 | 2 min | what the host loads and when; the output bandwidth binds before the arithmetic; fusing into the equalizer; latency | long; an unasked DSP figure; ended with "should I build it?" |
| the same | v3 | 75 s | the shape above in 34 lines: a polyphase interpolator with host-loaded taps, five regimes, three questions, next steps | -- |

**What the round shows**

- **The skill sets the shape, and the shape is what makes a vague question answerable.** Each change
  to the skill showed up in the next answer: the open-question section brought assumptions and
  regimes, the precompute rule brought the host's role, and the length rule brought a 34-line answer
  that ends by offering the next step.
- **The technical content came from the agent, not from the skill.** No worked example covers channel
  estimation. The agents found, unprompted, that the normalized Gaussian weights depend only on the
  DMRS configuration (so the host loads them and the hardware never divides), that the regression
  separates into frequency and time passes on the DMRS grid, and that the output bandwidth, not the
  arithmetic, binds first at many antennas. They built from the repository's examples (`block_eq`,
  `mm_fir`, `firblock`, `fft_corr`).
- **Single runs are noisy.** The same prompt on the same skill (v1) gave an answer with no regimes and
  one with them. Later rounds need about three runs a prompt.
- **Installing is the first obstacle.** When the install request came from a fetched page rather than
  the person, Claude Code's safety check blocked it and the agent answered from files it read instead.
  The prompt now asks for the install in the person's own words.

## What is next

- More rounds, with fresh prompts and three runs each: *"a radar on an FPGA"*, *"beamforming for 16
  antennas"*, *"a chirp in a satellite downlink at an unknown frequency offset"*, and what students ask.
- The claude.ai chat app, by hand.
- The steps after the first answer (drawing the design, working it out at the person's numbers, the
  specification and build, exploration), one at a time, each with its own test.
