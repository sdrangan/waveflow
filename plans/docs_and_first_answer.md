# Docs for an agent-first world, and the first answer to an open question

Status: proposed 2026-12-17. Nothing built yet.
Related: `plans/try_in_claude.md` (the button, the install path; this plan takes over its Stage 6 page),
`plans/block_diagram.md` (the diagrams the pages show).

## Why

Two findings from 2026-12-17:

1. **The docs are written for one reader, and it is the agent.** The site has an Overview of seven pages,
   a Guide of 277 pages (about 345k words), Examples and Evaluation. The Guide is a reference: right for an
   agent, too much for a person. Only the four concept pages (`systems/index.md`, `kernels.md`,
   `devices.md`, `command_response.md`) and the glossary read well for a person. "Build with an agent"
   (`overview/agents.md`) still installs from a clone, does not mention asking in a chat or drawing the
   design, and puts its most useful part (what the person reviews, and when) under the setup.
2. **A first answer in a chat is fast and good, but only on a well-posed question.** In test sessions an
   agent with Waveflow's skills answered "how would I build a 5G NR PRACH detector" in about a minute with
   a sound architecture, then drew it as an interactive diagram on request. Students will ask much vaguer
   questions, such as *"how would I build a preamble detector that receives a signal on a single antenna
   and continuously searches for a target signal with some Doppler offsets"*. The right design depends on
   the preamble length, the sample rate, the number of Doppler shifts and the FPGA target, none of which
   the question gives.

And one constraint: **the quick first answer is the way in, not what Waveflow is for.** Waveflow's value,
and what the papers are about, is design-space exploration: a fast, calibrated simulation of the whole
design, checked against the RTL, so many designs can be evaluated. Every person-facing path should lead
from the first answer to exploration:

> ask → see the diagram → build with an agent → **explore the design space** (results, papers)

## Part A: the first answer to an open question

### The answer's shape

Answer first, ask second. A list of questions alone teaches a student nothing. The first answer, about
a screen long:

1. **What the problem is, in one line of signal processing.** *"This is a sliding correlation of the
   input against D Doppler-shifted copies of a known preamble of length L, compared with a threshold."*
   Students rarely say this, and saying it is half the teaching.
2. **The assumptions, stated openly.** A short table of typical values, each marked *assumed* (for
   example fs = 30.72 Msps, L = 1024, D = 8, `xczu48dr` at 250 MHz). Never invent precision silently.
3. **The general architecture**, the one that holds over most of the range. For the preamble detector:
   FFT correlation by overlap-save; one forward FFT a block; each Doppler bin a shift of the spectrum (a bin
   rotation when the Doppler step matches the bin spacing); D multiplies by the conjugate preamble
   spectrum; D inverse FFTs; magnitude and a peak against the threshold.
4. **How it depends on the parameters.** The cost as a formula, then the regimes where the architecture
   changes, best as a small table with one rate check worked at the assumed values. For the preamble
   detector:
   - direct correlation needs about fs·L·D complex multiplies a second: at the assumed values about 1,000
     multipliers in parallel at 250 MHz, most of the part's DSPs, so only for small L·D;
   - FFT correlation grows with log L, not L: one or two FFTs of moderate width at the same values;
   - large D: the D inverse FFTs dominate, so share one FFT (`waveflow-shared-kernel`), or partial
     correlations followed by an FFT across Doppler;
   - fs near or above the clock: several samples a cycle, a wider FFT (larger R), which multiplies
     everything.
   (These numbers are a sketch for this plan, to be checked when the skill's example is written.)
5. **The two or three numbers that change the design most, in order**: *"Tell me fs, L and D and I'll say
   which regime you are in."*
6. **The way to exploration**: *"Choosing between these at your numbers, and checking it holds at peak
   load, is what Waveflow's simulation and measured records are for."*

No resources or cost unless asked (as now, `README.md` "Ask an AI assistant"). Ask before answering only
when no reading of the question gives any architecture. For a vague question ("a radar on an FPGA"), pick
the most likely reading and say so ("I'll take this as an FMCW range-Doppler processor").

### Stage A1: the skill

1. `waveflow/skills/waveflow-architecture/SKILL.md`: a short section *When the question is open*, with
   the shape above; the closing "two or three open questions" becomes *parameter dependence*: the cost
   formula, the regimes and the questions that pick one. A second example in *The shape of an answer*:
   the preamble detector, with checked numbers (rate checks from `dsp/ssr_fft/timing.md` and the
   platform's records, each with its source).
2. The checklist gains: the problem named in one line; assumptions marked; regimes given; ends at
   exploration.
3. The copies (`.claude/skills/`, `.agents/skills/`) regenerated, as for every skill change.
4. `README.md` / `docs/index.md` "Ask an AI assistant": one sentence pointing at the same shape.

Gate: the skill's tests pass, and the preamble example's numbers each name their source.

### Stage A2: the test set

1. Six prompts, from well-posed to vague, in student words: the PRACH detector; the preamble detector
   above; *"an OFDM receiver for my project"*; *"a radar on an FPGA"*; *"beamforming for 16 antennas"*;
   *"make my MATLAB channel estimator run in hardware"*.
2. A rubric: names the problem; states assumptions; gives the formula and the regimes; asks the right
   two or three questions; about a screen; no resources unless asked; points to exploration; time to the
   answer.
3. Each prompt in a fresh session (Claude Code via `waveflow blind-test`, and by hand in a claude.ai chat
   as in `plans/try_in_claude.md` Stage 7), with the install command in the prompt. Results in
   `docs/evaluation/first_answer.md`, beside `docs/evaluation/agent_skills/`.

Gate: five of six prompts meet the rubric on both surfaces.

## Part B: the docs, by who is reading

The agent-facing content does not move: `waveflow kb` paths, the skills' links into the guide and the
index all keep working. What changes is the person-facing top of the site and the nav.

### The new top level

1. **Home** (`docs/index.md`). The claim as now (a fast, calibrated, RTL-checked simulation for
   exploring designs) and the results. Then three doors: **Try it** (a minute in a chat), **Build with an
   agent** (your own design), **Research** (what is measured).
2. **Try it** (new, `docs/overview/try.md`; this is `plans/try_in_claude.md` Stage 6's page). The
   preamble prompt (with the install command, a copy button and, once it exists, the
   `claude.ai/new?q=` link); the first answer in about a minute, trimmed, showing the parameter
   dependence; *"Can you draw a block diagram?"* with the live interactive page on github.io and a
   screenshot for the README; *"What would it cost?"* with measured records and the agent's estimates
   labelled; and the hook: which regime is cheapest at your numbers, and whether it holds at peak load,
   is exploration.
3. **Build with an agent** (rewrite of `overview/agents.md`). One path, laid out by what the person
   reviews: the sketch and its diagram; the specification and golden (stop for review); pysim; the RTL
   check; calibration; exploration. Setup shrinks to `pip install` and `waveflow init`. **Concepts**
   beside it: the four concept pages and the glossary, the one part of the guide written for people.
4. **Explore designs** (new, for people). What exploration means here, on the emitter-detector study:
   the question, the space, the tool time the simulation saved, how agents searched it, and how to ask
   your agent to explore your own design. Links into `guide/dse/` for the mechanics.
5. **Research**: Why Waveflow, How it works, Results and status, Evaluation, Compare, SALSA, papers and
   talks. Where reviewers and paper readers go.
6. **Examples**: a gallery, each curated example with its generated interactive diagram at the top
   (`waveflow diagram` on the example's factory), rebuilt by a test so it cannot drift.
7. **Reference**: today's Guide, renamed in the nav and placed last, unchanged inside, with a note at the
   top: *"Written for agents and Waveflow developers. Your agent reads this; you rarely need to."*

### Stage B1: the doors

Home, Try it and the Build-with-an-agent rewrite. Depends on Stage A1 (the Try-it answer is the skill's
shape) and on the interactive diagram being served by github.io (`just-the-docs`; check it loads its
script from the site).

Gate: a person new to Waveflow reaches a working chat prompt from the home page in one click, and the
Try-it diagram opens on the published site.

### Stage B2: exploration for people

The Explore-designs page, drawn from `evaluation/agentic_dse/` and `guide/dse/`, with numbers copied from
those pages and their tool versions (Vitis / Vivado / xsim 2025.1).

Gate: every number on the page links to the evaluation page it came from.

### Stage B3: the nav

Overview → Research, Guide → Reference (titles, `nav_order`, `parent`), the Concepts grouping, the
Reference note. Front matter and nav only: no file moves.

Gate: the site builds with no broken links; `waveflow kb --text browse` and the knowledge-index tests
(`tests/mcp/`) pass unchanged.

### Stage B4: the gallery

A diagram per curated example, generated by a test into the docs, and the examples index as a gallery.

Gate: the test regenerates all 31 and fails if one is stale.

## Order

A1, then B1 (needs A1's answer shape), A2 (tests the answer the Try-it page shows), B2, B3, B4.

## Decisions for the user

- **D1**: is the Try-it prompt the preamble detector (more open, shows parameter dependence) or PRACH
  (well-posed, already tested)? Proposed: the preamble detector.
- **D2**: the name of the reference section: "Reference", or keep "Guide".
- **D3**: whether the first answer may give one rough resource figure when a regime is far over the part
  (as in the direct-correlation case above), since that is what picks the architecture. Proposed: yes, as
  a fraction of the part, labelled as an estimate.
