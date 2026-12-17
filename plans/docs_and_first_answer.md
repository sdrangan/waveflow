# Docs for an agent-first world, the first answer to an open question, and the path after it

Status: Parts A and B done (2026-12-17, PRs #428-#435). Part C proposed 2026-12-17.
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

### Stage A2: the test set, and its page under Evaluation

**What counts as a fair prompt.** One whose answer is not written in the skill. The skill's worked
examples (the radar, the preamble detector) are out: on 2026-12-17 an agent given the preamble prompt
found the skill's answer and repeated it, numbers included. Related reference examples in the repo are
fine and intended: building from them is what the agent should do, and answers should improve as the
repo gains examples.

**Fresh prompts each round.** A prompt is used once, then published with its answer and retired. Prompts
are cheap (students write them endlessly), so each round has new ones, and a retired prompt whose good
answer becomes a worked example is the improvement the rounds should show. The page reports each round
with its prompts and the number of curated examples at the time.

**Runs on the installed package, not a clone.** The wheel carries only the guide and the curated examples
(`waveflow/_kb`); `docs/evaluation/` and `evaluation/` are not in it or in the knowledge index, so an agent
working from the installed package cannot read the published rounds. The `waveflow-try` cloud environment
(created 2026-12-17: a setup script that runs `pip install git+https://github.com/sdrangan/waveflow`)
does this; its setup result can be cached, so re-save the script when a round needs the latest main.

1. **Round 1 (2026-12-17), prompts**: the PRACH detector; the preamble detector (matches the skill's
   worked example: recorded, not scored); *"an OFDM channel estimator using kernel interpolation from
   pilots"*; *"an OFDM channel estimator for 5G NR DMRS pilots that interpolates with Gaussian kernel
   regression"* (run before and after the skill's precompute rule, below). Later rounds: *"a radar on an
   FPGA"*, *"beamforming for 16 antennas"*, *"a chirp in a satellite downlink at an unknown frequency
   offset"*, *"make my MATLAB channel estimator run in hardware"*, and what students actually ask.
2. **The rubric**: names the problem in one line (and the reading chosen, if the question allows several);
   marks assumptions; gives the formula, the regimes and a rate check; says what is precomputed and
   supplied by the host and what would move it into hardware; asks the two or three decisive questions;
   about a screen; no resources unless asked; points to exploration; time to the answer; whether it used
   Waveflow's tools (`waveflow kb`, the skills) or only read files.
3. **The page**: *First answers*, under Evaluation > Agent skills, beside the existing skill pages (it
   moves with Evaluation into Research in Part B). The question (can an agent with Waveflow give a useful
   first answer to a vague question in about a minute), the method above, the rubric, and the rounds,
   with an honest status line: *first results, not yet ideal; we expect them to improve as the repo
   gains examples*. One reviewer, said so.
4. Each prompt in a fresh session on the installed package (Claude Code on `waveflow-try`, and by hand in
   a claude.ai chat as in `plans/try_in_claude.md` Stage 7, with the install command in the prompt).

**The Gaussian kernel case, and what it tests.** The estimate is a normalized weighted sum of nearby
pilots, Ĥ(k) = Σ w(k−p) H̃(p) / Σ w(k−p), w(d) = exp(−d²/2σ²). The denominator is a division per output,
unless the pilot positions are known in advance (one table per DMRS configuration, and per σ if σ is a
setting): then the normalized weights are precomputed, by the host or offline, and the hardware is a
fixed-coefficient multiply-accumulate with no division. The interior weights repeat with the pilot
period; the band edges and gaps need their own. Pilots that move at run time, or an adaptive σ, bring
the division back. A good answer finds this unprompted; the skill now asks every answer what is
precomputed and who supplies it (Stage A1, added 2026-12-17), without a worked Gaussian example, so the
test stays fair.

Gate: in a round of fresh prompts, five of six meet the rubric on both surfaces.

## Part B: the docs, by who is reading

The agent-facing content does not move: `waveflow kb` paths, the skills' links into the guide and the
index all keep working. What changes is the person-facing top of the site and the nav.

### The new top level

1. **Home** (`docs/index.md`). The claim as now (a fast, calibrated, RTL-checked simulation for
   exploring designs) and the results. Then three doors: **Try it** (a minute in a chat), **Build with an
   agent** (your own design), **Research** (what is measured).
2. **Try it** (new, `docs/gettingstarted/try.md`; this is `plans/try_in_claude.md` Stage 6's page). The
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

Done (2026-12-17), with two changes. Renaming Overview alone would have put Try it, Build with an agent
and Explore designs under Research, so they moved, in the nav only, to a new section **Get started**
(`docs/start/index.md`, the one new page); the nav is Get started, Research, Examples, Evaluation,
Reference. The Concepts grouping was left out: the Reference index already opens on the four concept
pages, and grouping them would re-parent the `systems/` pages for little gain. `waveflow kb` still calls
the section `guide`, its path, which is what an agent types.

### Stage B4: the gallery

A diagram per curated example, generated by a test into the docs, and the examples index as a gallery.

Gate: the test regenerates all 31 and fails if one is stale.

Done (2026-12-17): 22 of the 31 have a diagram, drawn from the example's own system or top by
`waveflow.viz.gallery` (`docs/examples/diagrams.yaml`), priced, and linked from the example's page and
the index. The other nine say why in the spec: schemas only, software only, vendor IP, a measurement,
a study on retired blocks, or a single host-launched kernel. The pages share one copy of the layout
engine (`render_html(..., elk_src=)`), so each is 30-100 KB. Default instance names count per class, so
the gallery resets the counters before each page to keep the drawing independent of order.
`tests/viz/test_gallery.py` checks every page is current, warning-free and linked. Thumbnails were left
out: the top level of most systems looks alike (a DUT box and its testbench).

## Part C: from the first answer to a timed model

Parts A and B end at the first answer and its diagram. Part C is what follows: the user nails the
parameters and the workload, then gets an untimed golden model and a timed pysim, with a review after
each step. It sits **in front of** the `waveflow process` Stage 1 (schemas, golden, scenarios, then stop):
that process starts from a well-posed spec, and Part C is how an open research question becomes one.
RTL, calibration and exploration stay where they are, after C4.

### The steps

- **C1: pin the spec.** The agent turns the first answer's open questions into a one-page brief the
  user fills in or accepts: the parameters and their ranges, the target part, what is precomputed and
  loaded by the host, the metrics that count (detection probability, error against SNR, latency,
  throughput), and the sketch diagram. The first point where the user commits to anything. The brief
  lives in the user's design folder (`brief.md` beside the sketch YAML).
- **C2: the workload.** A seeded Python scenario generator: signals, channels (`waveflow.rfenv` and
  Sionna where a geometry matters, a statistical channel otherwise) and, when traffic matters, an
  arrival process. The golden, pysim and later the RTL all run on it.
- **C3: the golden, untimed.** First in floating point, with the curves a wireless researcher trusts
  (error or detection against SNR); then bit-exact fixed point (`waveflow-fixed-point`), with the loss
  against floating point. The user reviews the algorithm here, before any timing.
- **C4: pysim, timed.** The modules from the sketch, timed from the library's measured records or the
  first budget's estimates, not from RTL yet. The timeline (`waveflow-timeline`, PR #436) shows where the
  time goes and the latency under the workload. Reviewed before anything goes to RTL.

Each step ends, like the first answer, with what was decided and the next steps as a choice.

### Stage C0: one worked case

The Gaussian-kernel OFDM channel estimator (the Try-it page's question) carried through C1-C4 as a
curated example (`examples/chest_kr/`, a page under `docs/examples/`): the brief, the scenario generator,
the float and fixed-point goldens with their curves, and the timed pysim with its timeline. The skills
copy it, which is what makes their answers better (A2's finding). Built first, by hand with the agent,
before any skill text.

### Stage C1-C4 in the skills

**Status (2026-12-17):** C0 done (`examples/chest_kr`, PR #438). The skills carry C1-C4: a section each in
`waveflow-architecture` (*From the answer to the brief*), `waveflow-system` (*The workload, for an open
question*), `waveflow-fixed-point` (*Float first, and the metric that chooses*), `waveflow-performance`
(*Timed before RTL: a plan*) and `waveflow-timeline` (*A plan's run*), and a pointer in the generic process.
Next: C5.

**C5, round 1 (2026-12-17).** Two fresh prompts (CFO estimation; a polyphase channelizer) reached a timed
pysim with no step redone, in 35 and 22 minutes:
`docs/evaluation/agent_skills/question_to_model.md`. Both designs are fixed-rate, so the docs were split
the same day: the Overview (`docs/overview/`) states the baseline (an untimed golden and a short RTL run),
where it suffices and where it does not, and the results on `aoa_detect`; Get started
(`docs/gettingstarted/`) walks the flow on the channel estimator and says Waveflow is not needed for it.
Next: a C5 prompt whose timing depends on the data.

Where each step's guidance lives: C1 in `waveflow-architecture` (after "When the question is open": from
the answer to the brief); C2 a section of `waveflow-system` or a short new skill `waveflow-workload` if
it does not fit; C3 in `waveflow-fixed-point` plus a float-first paragraph; C4 in `waveflow-performance`
and `waveflow-timeline`. `waveflow process` gains a pointer: "starting from an open question: C1 first".
Prefer extending skills to adding them.

### Stage C5: the test

As A2: fresh sessions in a cloud environment with Waveflow installed, continuing the conversation a step
at a time on prompts not in the skills, a rubric per step (the brief names every parameter the answer
left open; the workload is seeded and reused; the golden has a float reference and a stated loss; the
pysim's timing names its sources). Results on the First answers page's sibling under Evaluation. Gate:
a fresh prompt reaches a reviewed timed pysim with no step redone.

### Order and docs

C0, then the skills (C1-C4), then C5. The "Build with an agent" page marks each step Ready as its test
passes; until then it says the later steps are still being worked on (as now).

## Order

A1, then B1 (needs A1's answer shape), A2 (tests the answer the Try-it page shows), B2, B3, B4.

## Decisions for the user

- **D1**: is the Try-it prompt the preamble detector (more open, shows parameter dependence) or PRACH
  (well-posed, already tested)? Proposed: the preamble detector.
- **D2**: the name of the reference section: "Reference", or keep "Guide".
- **D3**: whether the first answer may give one rough resource figure when a regime is far over the part
  (as in the direct-correlation case above), since that is what picks the architecture. Proposed: yes, as
  a fraction of the part, labelled as an estimate.
