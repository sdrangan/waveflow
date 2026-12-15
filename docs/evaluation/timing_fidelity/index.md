---
title: Timing fidelity
parent: Evaluation
nav_order: 3
has_children: true
summary: "Is Waveflow's pysim right, and what does checking it find? Two claims: pysim's cycles match the RTL's within a stated tolerance, for compositions of calibrated blocks and not only for the blocks alone; and where they do not, attributing the difference finds real performance bugs -- the calibrated simulator as a performance oracle. The method (an accuracy gate; per-frame timelines in both backends; the gap attributed hop by hop; every discrepancy classified as a pysim error, a real cost, a design flaw or a wrong conclusion drawn from the RTL alone), and the ledger of every discrepancy found so far: of 21, 5 were design flaws and 3 wrong conclusions that RTL numbers alone had not exposed. Weaknesses: one loop and its blocks so far, and the RTL-only counterfactual not yet tested."
---

# Timing fidelity

[Simulation speed](../sim_speed/index.md) asks whether pysim is fast enough to be the design loop. This
section asks the other half: **is it right** -- and what does checking it find?

## The claims

1. **pysim's cycles match the RTL's within a stated tolerance, for compositions, not only for blocks.**
   Each block is calibrated alone; a design is a composition. Whether block-level calibration carries over
   to compositions it was not measured in is the key technical claim of the architecture study
   (`plans/dse_arch.md`, *held-out topologies*). The first loop checked did not, at first: it did,
   within 2.7% and 0.6%, once its calibration covered the patterns the loop makes and every task in it
   was timed ([os_filterbank](os_filterbank.md)) -- so the claim held with that condition, on one design.
   Fixing the FFT's half rate (#11) put the bank outside its gate again (#23). It closed when each stage
   was calibrated alone in its calibration shell, on the ports it has in the bank (#27, #28): within 0.93%
   and 0.04%, from the stages' records alone.
2. **Where pysim and the RTL disagree, attributing the difference finds real performance bugs.** A
   designer working only in RTL has the right cycle counts but no statement of what they *should* be, so a
   slow design and a wrong explanation both pass unnoticed. A calibrated simulator is an executable
   statement of the expected cost of every block, checked against the RTL by a gate: a disagreement is a
   signal, and attributing it localises the cause. Call it a **performance oracle**.

The comparison is against what designers actually do -- RTL simulation, read by a person -- and the
weakness of claim 2 is stated with it (*What is not shown*, below).

## The method

1. **A gate per design**: pysim's cycles against the RTL's at the points the design's RTL gates already
   pin, both directions, a stated tolerance. A design without one can drift unnoticed: `os_filterbank`'s
   pysim ran 9% short, then 27%, while every gate passed, because the gates compared words, not cycles.
2. **When the gate fails, a per-frame timeline in both backends**: for every frame, keyed by its tag, the
   cycle its first and last word cross each link, from a traced RTL run (`waveflow.utils.trace`) and from
   pysim's own events.
3. **The gap attributed hop by hop** along the RTL's critical path, each hop charged to a cause, the causes
   summing to the gap. A cause is fixed only once explained; a constant that absorbs unexplained cycles is
   never added.
4. **Every discrepancy classified**:

   | class | meaning |
   |---|---|
   | **design flaw** | the hardware is worse than it should be, and can be fixed |
   | **real cost** | the hardware spends cycles the model did not charge; not a flaw, now modelled |
   | **pysim error** | the model spent cycles the hardware does not, or moved data differently |
   | **wrong conclusion** | a claim or explanation drawn from RTL results alone that the attribution showed false |

The tool for steps 2-3 is `examples/os_filterbank/fidelity.py` (`--timeline`, `--attribute`); the
stream blocks' calibration is `waveflow/calib/fixtures/stream_blocks.py`.

## The ledger

Every discrepancy found so far, oldest first. Measured with Vitis HLS / Vivado / xsim 2025.1 throughout.

| # | date | design | what disagreed | class | how it was found | fix | record |
|---|---|---|---|---|---|---|---|
| 1 | 2026-10-19 | systolic unit | every job serialized: its receiver-to-store channel was 2 words deep against a 3-word reply header, so job n+1's load waited for job n's store | design flaw | timing the unit's phases for its calibration | the channel two headers deep: **821 -> 390 cycles a job** (8x8x32, back to back) | commit `c008cd7` |
| 2 | 2026-10-19 | systolic unit | the 2024.1 cycle model's "transfers add" explanation was measuring #1's serialization, not the memory interface | wrong conclusion | the same | the explanation replaced | commit `c008cd7` |
| 3 | 2026-11-07 | LTBF system | HLS masters issue 16-beat bursts and the shared memory serves one at a time (`2n + 2` cycles a read burst); the vector unit's writer waits for each burst's write response (21 cycles a 16-beat burst); pysim read a transfer as one transaction | real cost | the system gate 5-12% off; RTL traces | modelled: pysim within 1.5% of RTL at every memory setting | `plans/dse_cg.md`, step 1f |
| 4 | 2026-11-22 | `StreamArbiter` | pysim ran; the RTL hung from 3 inputs (4 in the arbiter-demux pair): Vitis kept one copy-loop module for every input, its stream muxed per call | design flaw | the RFSoC resource sweep's extra configurations | the copy loop `INLINE`, one per input | `plans/shared_kernel_rfsoc_timing.md` |
| 5 | 2026-11-22 | `StreamArbiter`, `StreamDispatch` | the RTL spends 3-8 idle cycles a frame (arbiter) and 3-15 a job, 4-12 a credit (dispatcher) deciding; pysim spent 1 and 0 | real cost | measuring the blocks' cost per frame | a calibrated lookup per block, opt-in by platform | [Stream blocks](stream_blocks.md) |
| 6 | 2026-11-22 | `StreamDispatch` | round-robin's search costs 10 and 20 cycles a job at 8 and 16 workers, against first-free's 5 | design flaw (minor) | the same | accepted for now; a faster search written down | `plans/stream_dispatch.md`, open question 3 |
| 7 | 2026-11-22 | `StreamDispatch` | at one credit a worker, first-free at RTL sends every job to worker 0 | real cost (a load-balance behaviour) | comparing which worker took each job, RTL against pysim | modelled (#8); stated on the block's page | [Stream blocks](stream_blocks.md) |
| 8 | 2026-11-22 | both blocks | pysim moved a burst whole; the RTL commits on a frame's first word and copies as words arrive, so pysim returned credits late and spread first-free's jobs 20 / 20 | pysim error | #7 | both blocks commit on a begun burst | [Stream blocks](stream_blocks.md) |
| 9 | 2026-11-22 | both blocks | inside a composite a firing costs 2-4 cycles less than alone, so a bare timed pool runs 6-15% long | pysim error (calibration context) | the pool's end cycle against the RTL | **closed (2026-12-15)**: both blocks measured in their calibration shells (`waveflow.hw.shell`, Stage 4's; `stream_blocks --context internal`) at 2 and 4 ports, filed as `<component>_internal`, and taken by a block inside a synthesized composite where they hold its points. In the shell the dispatcher's job gap is 2 / 4 and its credit firing 3 / 5 (2 workers first-free / 4 round-robin; alone 3 / 5 and 4 / 5), the arbiter's gap a cycle less at every point. The pool at one credit, 40 jobs: 522 cycles against the RTL's 524 at 2 and 4 first-free and 2 round-robin (was 601-602), 681 against 682 at 4 round-robin (was 721); same workers, same order. Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz | `plans/stream_dispatch.md`, open question 5; `plans/ssr_fft_platform_ledger.md`, Stage 10 |
| 10 | 2026-11-22 | `os_filterbank` | #8's fix moved the bank's pysim **away** from its RTL (-9% to -17%, -20% to -27%): the arbiter's store-and-forward, a cost the RTL does not have, had been hiding a larger gap | pysim error (masking) | asking which way the end cycle moved | closed: attributed (rows 11-21) and fixed; each channel within 2.7% (`test`) and 0.6% (`long`) of the RTL, gated at 3% / 1% | `plans/stream_dispatch.md`, Stage 8 record; [os_filterbank](os_filterbank.md) |
| 11 | 2026-11-22 | `SsrFft` | after any gap of 1 to `L/R` cycles the RTL's frame interval is `2L/R`, not `L/R + gap`: half rate. The last transposer commutator commits to a frame-long bubble group | design flaw | #10's attribution: 92-103% of the gap | **closed (2026-12-14): fixed in the HLS**, buffered commutators, `SsrFft`'s default: the interval is `L/R + g` after every gap at every `L` (16-4096, constant and random gaps; random runs 636 -> 589, 9,587 -> 8,299, 44,264 -> 39,760 cycles at `L` = 64, 1024, 4096), for a fixed latency (+221 cycles at `L = 1024`); the delay-line form kept as `commutator="delay"` | `plans/ssr_fft_gap_throughput.md` |
| 12 | 2026-11-22 | `SsrFft` | its documented interval, "`L/R`, by construction", held only for the patterns measured (back to back, isolated) | wrong conclusion | #11 | `docs/guide/dsp/ssr_fft/timing.md` corrected | the same |
| 13 | 2026-11-22 | `os_filterbank` | `pre` leaves a cycle or more between frames, which is what puts the FFT at half rate (#11) | design flaw | #11's trace | closed by #11's fix: `pre`'s gap now costs its cycles only (the FFT's output frames 20-23 cycles apart on `long`, median 23, against 32); `post` binds, and the bank moves little (`long` -1.4% to -1.8%) | `plans/ssr_fft_gap_throughput.md`, Stage 3 |
| 14 | 2026-11-22 | `os_filterbank` | its page said `post` was why the FFT is under half busy; the FFT's own half rate after a gap is | wrong conclusion | #11's attribution | the page corrected | commit `3b20f22` |
| 15 | 2026-11-22 | `os_filterbank` | `pre`, `post` and `front` were charged only their links' word rate in pysim (causes B, C, D) | pysim error | #10's attribution | each charges what its HLS body does | commit `3b20f22` |
| 16 | 2026-11-22 | `StreamDemux` | its decision cycles are untimed in pysim, and it stores and forwards where its body copies through (causes F, H) | pysim error | #10's attribution | closed: the demux commits on a frame's first word and copies through (as #8 for the arbiter), and a decision table, opt-in by platform: 3 idle cycles a frame at every point measured; the bank's F share +4 -> -2 (`test`), +3 -> 0 (`long`), H -12 -> -2 | `plans/osfb_pysim_fidelity.md` |
| 17 | 2026-11-22 | `StreamArbiter` | its decision table was measured at 32 bits and 1-burst frames; at 128 bits and 2 bursts every gap is a cycle longer | pysim error (calibration coverage) | the spot check; #10's attribution (cause E) | closed: the arbiter's table keyed by width and frame (`w`, `fb`), calibrated at the bank's 128 bits and 2-burst frames (4 / 5 cycles, priority / round-robin, against 3 / 4); the bank's E share +5 -> +2 (`test`), +1 -> 0 (`long`) | `plans/osfb_pysim_fidelity.md` |
| 18 | 2026-11-22 | `SsrFft` (pysim) | #11's rule counted a gap from the previous frame's start -- exact for a driver the FFT stalls -- and in `os_filterbank` charged the loop's own back-up twice (+17-20%); counted from the arrivals the bank lands on its RTL (-2.2%, +0.1%), but a driver the FFT stalls is early: 4-8% short on random gaps, since pysim's links move a burst at a time and do not stall a source word by word | pysim error (link back-pressure) | #11's model against the bank and the driver runs | counted from the arrivals; the driver's limit stated and pinned; word-by-word back-pressure (the same root cause as #8 and #16) DECIDED (rejected, 2026-11-22, the user): too slow, it defeats the point of pysim -- pysim keeps moving bursts, and the driver's 6-8% stays a named limit, not modelled | `plans/osfb_pysim_fidelity.md`, Sections 7-8 |
| 19 | 2026-11-22 | `SsrFft` at `L = 16` | no rate lost after a gap, but each frame's latency moves 40-43 cycles with the gaps before and after it (arrival phase); at a constant 1-3 cycle gap the RTL falls up to 13 cycles behind `L/R + g` over 11 frames | real cost (arrival phase) | #11's gap sweep at every `L` | closed by #11's fix: the buffered build runs `L/R + g` (5, 6, 7 at gaps of 1, 2, 3) with one latency, 37, on every frame; pysim exact on every frame | `plans/ssr_fft_gap_throughput.md`, Stage 2 |
| 20 | 2026-11-22 | `os_filterbank` | `pre` spends 6 cycles from a frame's tag word to its first word into the FFT (its `COPY` loop's entry); pysim charged 3, the residual of #15's cause B (+9 on `test`) | real cost | Step 3 again, after #16 and #17 | modelled: `STAGE_CYC["pre_copy"]`; B +9 -> 0, the bank `test` -2.7% -> -2.0%, `long` -0.1% -> exact | commit `b5c65bc7` |
| 21 | 2026-11-22 | `os_filterbank` | `post` begins its last inverse frame on `test` 38 cycles after the FFT's first word of it at RTL, 24 in pysim: 14 of the 23 cycles left at `test`'s end event (cause C; none on `long`) | pysim error, then an attribution artifact | Step 3 again, after #20 | **closed (2026-12-15)** by #27 and #28: re-traced (`fidelity --rtl --timeline --attribute`, Vitis HLS / xsim 2025.1), `test` ends at 1,073 against 1,081 (-0.7%), and the last inverse frame's answer starts within 2 cycles of the RTL's. Cause C is still charged +14 along the RTL's critical path, 13 of it on one hop -- frame (1,10,2,1)'s answer, 58 cycles after its first word at RTL and 45 in pysim, beside the FFT hop before it at -19 -- but that is the walk's, not pysim's: `post` is a FIFO server, and its outputs there (fb 660 / 654, fb 700 / 694, ans 720 / 714, fb 762 / 757, ans 782 / 777, RTL / pysim) run a steady 5-6 cycles early with every gap between them equal within a cycle (22 / 22, 2 / 2, 23 / 24, 2 / 2). The answer waits on `post`'s previous output, on another link (`fb`); `fidelity.py`'s predecessors of an event do not include that, so the wait is charged to the frame's arrival | `plans/osfb_pysim_fidelity.md`, Step 5; `plans/ssr_fft_platform_ledger.md`, Stage 10 |
| 22 | 2026-11-28 | BRAM window, 1-4 readers over the crossbar | pysim read every block 5.2-5.4% fast: the slave adaptor's front takes the next burst's address the cycle after the previous burst's last beat, a 1-cycle turnaround a 16-beat burst, which the memory's one-master harness (a master that never requests ahead) cannot show | pysim error (calibration coverage) | the contention gate's first comparison, then the one-reader trace | the turnaround fitted from the trace (1.0 cycle on 63 of 63 bursts) and filed beside the memory's timing; with the crossbar's measured settings (2, 2, 1): within 0.41% at one reader and 0.21% at 2-4 | `plans/bram_fullrate_port.md`, Stage 4 |
| 23 | 2026-12-14 | `os_filterbank` | with #11's fix the bank's pysim ran short of its RTL, outside the 3% / 1% gate. Read hop by hop: (1) `post`'s answer pass was timed from the FFT frame's arrival, right only when `post` is idle; when the frame waits in its link the RTL still spends the `OUT` loop's entry and dropped words, 2 cycles an answer; (2) the runtime FFT +1 cycle a pass; (3) the credit demux charged 4 cycles a 1-word frame against 2 (calibrated on 8-word frames); (4) the rest: a stalled output freezes the RTL FFT as one pipeline, while pysim's per-task FFT keeps going and stretches the frame | pysim error ((1)); calibration coverage ((2), (3)); link back-pressure ((4), #18's limit, hidden while the FFT's half rate bound first) | the gate, after #11's fix | (1) modelled (`STAGE_CYC["post_out"]`): per channel `test` -3.5 / -2.8 / -3.8%, `long` -1.1 / -1.2 / -1.3%; (2), (3) open, in calibration; (4) open, about -3% / -1.3%: measure the FFT alone under a stalling sink first. **Closed (2026-12-15)** with every stage on its record (#27, #28): within 0.93% / 0.04%; the FFT's latency a frame within a cycle of the RTL's | `plans/ssr_fft_gap_throughput.md`, Stage 3 |
| 24 | 2026-12-15 | `fft_corr` | pysim answered +36% late at the first answer and +161% on `long`, and streamed one-pair commands every 513 cycles against the RTL's 264, while every RTL gate passed: its three stages were store-and-forward in pysim (a command read whole, the two spectra one after the other, the answer written after the burst), where the HLS bodies forward a word a cycle | pysim error | a new cycle gate on the composite (pysim's last status against the RTL's, every scenario) | each stage cut-through, as its body; with the FFT's measured latencies (#25) and the stages' own (#26) every status within 0.14% and the interval exact, gated at 1% | `plans/ssr_fft_platform_ledger.md`, Stages 1 and 1b |
| 25 | 2026-12-15 | `SsrFft` | pysim's FFT finished each frame 1, 3 and 5 cycles early at `L` = 256, 1024, 4096, one constant on every frame: a stage's latency is csynth's pipeline depth (3 to 5 by stage, length, format and direction) where the model charged a fixed 3, and the ping-pong reorder takes a cycle more | real cost | tracing every task's hop at RTL | measured per configuration and filed on the platform (`SsrFft(platform_dir=...)`); pysim on the RTL's cycle on every frame of every run; the same hops give the word chain's depths | `plans/ssr_fft_platform_ledger.md`, Stage 2 |
| 26 | 2026-12-15 | `fft_corr`'s stages, each alone | calibrated alone in their own harnesses, the first fit of `rx` and `tx` gave a span from 2 to 522 cycles, and one negative: Vitis puts a register slice on each AXI-Stream port, so alone an input is accepted up to two words before the body reads it, and a span from an input that was already waiting measures the queue | pysim error (calibration context) | the fit's rows, which should have been constant | every span starts at an event the body waits on; a wait on two things is two spans ending at one event, each fitted by its lower envelope; every row then constant, and the composite from those records alone within 0.14% of its RTL | `docs/guide/timing_model/composites.md`, item 1 |
| 27 | 2026-12-15 | timed phases (framework) | `os_filterbank`'s `post` fitted a 38-cycle answer span where its body spends 6: a span that starts at a read's first word, taken while that read was begun and not ended, started at the previous transfer | pysim error (framework) | a span's rows, which should have been constant | a begun read (and a held block) is the span's start; a test on a cut-through reader; `pre` and `post` refitted | `waveflow/hw/timed_phase.py`, `tests/hw/test_timed_phase.py` |
| 28 | 2026-12-15 | `os_filterbank`'s stages | each fitted alone at its own top's ports, the stages ran 1-2 cycles a firing slower in pysim than in the bank (`post`'s feedback 23 cycles against 22), and fronts 1 and 2, with no record, sent their first frames early and reordered the arbiter's tie: per channel `test` +3.5 / +2.6 / +3.9%, `long` +5.4 / +5.4 / +5.5% | pysim error (calibration context, as #9) | each frame's FFT latency and `post`'s firing period, RTL against pysim | a calibration shell, `harness(..., context="internal")`: a `StreamPass` on every port, the stage behind internal FIFOs; records carry their context; every channel's front calibrated: `test` -0.60 / -0.93 / -0.45%, `long` -0.04 / 0.00 / +0.04%, gated at 3% / 1% | [os_filterbank](os_filterbank.md); `docs/guide/timing_model/composites.md`, item 2 |
| 29 | 2026-12-15 | `SsrFft`'s word chain | at `L = 256` and `1024` (forward and inverse), with random gaps and the sink stalling 25%, the RTL took one input word and gave one output word a cycle later than the chain, once a run: the reorder stopped reading for two cycles while it had nothing to write. A task's write to an `axis` port blocks on the port slice's ready whether or not the iteration writes; a write to a FIFO between tasks blocks only when it writes. Only at those lengths does the reorder idle (its next half still filling) with the slice full while the sink stalls | pysim error (model rule) | the replay of every beat of each new length's `backpressure.json` runs | the task that writes the output port freezes whenever the port's slice is full; all 27 ping-pong runs (`L` = 64, 256, 1024, forward and inverse, runtime) then exact on every beat, and the rule on every task instead breaks 9 of them | `waveflow/dsp/ssr_fft/chain.py`; `plans/ssr_fft_platform_ledger.md`, Stage 3 |
| 30 | 2026-12-15 | `SsrFft` with `reorder="sob"` | (1) the word chain had no model of the stream-of-blocks reorder; built from the lock events, it gave frames up to 3 cycles early under a stalling sink: the reader releases its block only once its last word has left the port's register slice (a cycle after that last beat, or on it if the sink stalled the cycle before), and the writer's commit waits for that release. (2) Its first timing record charged the reader the writer's whole block fill (latency 20 against 5): no channel separates the two, so the output hop spans the fill, which pysim's writer already charges: pysim then ran 359 cycles long over 24 frames | (1) pysim error (model rule); (2) pysim error (calibration) | (1) the replay of six `L = 64` runs, then two traced reruns; (2) pysim with the record against the RTL | (1) `SobModel` in the chain: every beat of the six runs (0-75% stalls, back to back and random gaps); (2) the fill subtracted when the record is filed: the reader's 5, its first beat and its `L/R + 5` interval as the RTL's (the first frame a cycle early, as on the ping-pong record) | the same |
| 31 | 2026-12-15 | `StreamBroadcast` | the RTL copied a word every **2** cycles, where pysim (a burst written on every output at the link's rate) and the block's page had one a cycle: half rate. The body was one `hls::task` firing a word with no pipeline (read, then write every output), so each firing took two cycles. Its gates compare recordings only, so nothing caught it | design flaw | measured at RTL alone (`plans/ssr_fft_platform_ledger.md` Stage 10, an item the plan carried): its own harness, 2 x 32 and 3 x 64 bits, the source offering every cycle, Vitis HLS / xsim 2025.1 | **closed (2026-12-15): fixed in the HLS**, a `while(1)` `PIPELINE II=1` element stage, as `StreamPass`'s: a word in and out every cycle, 3 cycles in to out (32 words in 32 cycles, was 64); its two gates and `block_eq`'s four pass | `docs/guide/streams/broadcast.md` |

**So far:** 6 design flaws (#1, 4, 6, 11, 13, 31), 6 real costs (#3, 5, 7, 19, 20, 25), 16 pysim errors (#8, 9,
10, 15, 16, 17, 18, 21, 22, 23, 24, 26, 27, 28, 29, 30) and 3 wrong conclusions (#2, 12, 14). Every design
flaw and wrong conclusion was in hardware or documentation that had passed its RTL gates. By status: 29
closed (fixed, modelled or corrected; #9, #21 and #31 on 2026-12-15, `plans/ssr_fft_platform_ledger.md` Stage 10);
#6 accepted; #18 a stated limit, not modelled; none open.

`os_filterbank` has its own page, [Timing fidelity: os_filterbank](os_filterbank.md): the attribution, each
fix with its before and after, the gate and its tolerance, what it cost in speed and what remains. Its
lessons for the next composite are a checklist in the guide,
[Timing a composite](../../guide/timing_model/composites.md).

## What is not shown

- **One loop and its blocks.** Rows 5-21 come from one week, one example and the blocks it uses. Whether
  the rate of real findings holds on other designs is unmeasured.
- **Selection.** The method finds only what pysim and the RTL disagree on. A flaw both share -- a model
  written from the same wrong assumption as the RTL -- passes. Row 12 is the warning: the FFT's model
  and its documentation agreed, because both were checked on the same narrow patterns.
- **The counterfactual is not tested.** Claim 2 says an RTL-only designer would miss these, or pay more to
  find them. That is argued from rows 2, 12 and 14 (each a person reading RTL results and concluding
  wrongly), not measured. An experiment would give a person or an agent only the RTL of `os_filterbank`
  and ask why its FFT is under half busy, and record what they find and what it costs.
- **The cost of the method is not totalled.** Each row's effort is in its plan's progress log; a total
  (agent hours, RTL hours) against the findings would make claim 2's trade explicit.

## The pages

- [Stream blocks](stream_blocks.md) -- `StreamArbiter` and `StreamDispatch`: their decision cycles, word
  against burst, the pool's fidelity, and what each fix cost in simulation speed.
- [os_filterbank](os_filterbank.md) -- a loop around one shared FFT: from 16% and 26% short to within 0.93%
  and 0.6% per channel, cause by cause, gated; 1-4% more wall time, no word-level events.
