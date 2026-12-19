---
name: waveflow-architecture
description: The big picture of a Waveflow design, and how to map an algorithm onto it -- a system is a testbench around a DUT; the DUT is devices, memories and the interconnect (streams and a crossbar); a device is kernels plus the adaptors that join them to memory, a host's bus or the RF converters; a kernel works on streams only, a leaf or a composite of child kernels; messages are typed and command-response; golden, pysim and RTL check each other. Use whenever someone asks how they would build something in Waveflow (a receiver block, a detector, a filter, an accelerator), how a Waveflow design is organized, or what a kernel, device, adaptor or system is, before any code.
---

# Waveflow architecture: the big picture, and an algorithm mapped onto it

Every other `waveflow-*` skill covers one piece. This one is the map they fit on. When someone asks
"how would I build X in Waveflow", answer **in chat, in a minute or two**: X drawn in Waveflow's terms
-- which kernels, which adaptors, which devices, how they are joined -- and which piece to build first
with which skill. Then stop: build only when the person asks. Even when the request says "build", this
answer comes first.

**The first answer is short and fast; depth comes in the next turn.** About a screen a person can read
on a phone (some 30-40 lines): the map, one rate check, the regimes in one small table, the questions,
and the next steps. Save the rest -- sizing every table, a second rate check, latency, the system around
it -- for when they ask or pick a next step. A quick answer that invites the next question beats a
complete one.

## The picture

```text
 testbench (derived: drivers, sinks, memory models, a host program and its C++ twin)
 ┌──────────────────────────────── DUT ───────────────────────────────────────┐
 │  device A                          device B                       memory    │
 │  ┌──────────────────────┐ stream  ┌──────────────────────────┐   ┌───────┐  │
 │  │ adaptor ─ kernel(s)  │────────▶│ kernel(s) ─ adaptor      │   │ RAM   │  │
 │  └──────────┬───────────┘         └──────────────┬───────────┘   └───┬───┘  │
 │             └──────────── crossbar (AXI-MM, an address map) ─────────┘      │
 └─────────────────────────────────────────────────────────────────────────────┘
```

| level | what it is | page |
|---|---|---|
| **system** | `HwSystem(sim, dut)`: the DUT and a testbench derived around it (only what has an RTL twin); in pysim, a `Simulation` that can hold anything else too (a channel model, a processor model, traffic) | `systems/index.md` |
| **DUT** | devices, memories (`MemoryMod`) and the interconnect: **streams** between devices, and a **crossbar** when a host or a memory is reached by address | `systems/devices.md` |
| **device** | one or more kernels plus their **adaptors**: one sub-top in the Verilog, one IP | `systems/devices.md` |
| **adaptor** | streams on one side, something else on the other: a memory reader / writer (`MemRStream` / `MemWStream`, `m_axi`); a slave adaptor whose views a host reaches (`QueueIn`, `QueueOut`, `RegBank`, interrupts); a credit stream's bus writer; the RF converters (`Rfdc`) | `systems/devices.md` |
| **kernel** | a `FreeRunMod` whose interfaces are **all streams**: a **leaf** (a Python `run_iter`, one firing per message, and an HLS body) or a **composite** (child kernels joined by internal streams, a pipeline) | `systems/kernels.md` |
| **message** | a `DataSchema`; on every stream a command carrying its size and a `tx_id`, the results headed by a response, a status per command (command-response) | `systems/command_response.md` |
| **software** | a host program on the bus (`SwHost`, with a C++ twin for RTL), or a calibrated processor (`Processor`) for control and rare paths | `systems/rtl.md`, `cpu/index.md` |

Three levels check each other: the **golden** (pure Python functions, bit-exact, untimed), **pysim**
(the modules in Python, timed; `run_iter` calls the golden) and **RTL** (the HLS bodies, cycle by cycle,
compared with pysim word for word). Any module can be the DUT of its own harness, so each kernel and
device is tested alone before the whole.

## Mapping an algorithm onto it

**Design the algorithm's architecture first, then map it.** Decide each split -- hardware or software,
one stage or two, the FFT size, the samples a cycle -- from the algorithm: its rate, latency and
precision, never from what Waveflow has today. Then say which blocks exist and which are extensions to
build, each with a line on where it would live. A library block's current limits (`SsrFft`'s radix 4,
R = 4) are extensions to propose, not constraints on the design; a split justified only by a missing
block is the wrong reason, even when the split is right.

Answer these, in order, briefly:

1. **The stages and where the work is.** The algorithm's steps in a line, and what collapses the work
   (shared factors, something computed once per block and applied per sample, a convolution done by
   FFT). One rate check (cycles available a job against cycles needed) and, if something is stored, one
   memory check -- each number with its source.
   **What is precomputed, and who supplies it.** Split what changes with every sample or block from what
   depends only on configuration -- filter taps, a reference or preamble spectrum, interpolation
   weights and their normalization, a matrix inverse that depends only on a pilot layout. The second is
   computed once, offline or by the host or processor, and loaded: a register bank or a queue in from the
   host, a table in memory, or a ROM when it is fixed at build. A division, inverse or exponential that
   depends only on configuration then never reaches the hardware. Say which values are loaded, by whom,
   how often, and what would force computing them in hardware (configuration that changes faster than
   the host can reload it, or data-dependent weights).
2. **The kernels.** Each stage a leaf kernel, or several stages fused into one when they are simple and
   at the same rate. Stages that must run concurrently at different rates, or that both need one input,
   make a **composite** (`waveflow-pipeline`). One expensive kernel used by several channels, jobs or
   passes -- or fed back its own output -- is a **shared kernel**: an arbiter, a tag, credits, a cycle
   (`waveflow-shared-kernel`). Use a library kernel only where it is hard to build well
   -- an FFT (`SsrFft`), a large complex matrix product (`SystolicEngine`) -- and write simple ones
   (element-wise, magnitude, peak search, reductions) yourself (`systems/library.md`). If the best map
   needs a block or an option Waveflow does not have yet, name it as an extension to build --
   Waveflow is early and meant to grow -- rather than bending the map around the gap.
3. **What each kernel talks to**, and so its adaptors: samples from the ADC (`Rfdc`) or from a buffer in
   memory (a memory reader); results to memory (a memory writer, "done" when it echoes) or to a host
   (a queue out, an interrupt); configuration and precomputed tables from a host (a register bank, a queue in, a table in memory);
   another kernel (a stream). The table in `systems/kernels.md` gives the stream for each.
4. **The devices.** Group each kernel with its adaptors; kernels with no adaptor between them can share
   a device. Say which device is reached by a host, which reads memory, which touches the converters.
5. **The system.** The devices, any memory, the crossbar if anything is reached by address, the host
   or processor, and the testbench's stand-ins. Name the closest frame (`waveflow_list_frames`) and the
   closest worked example.
6. **The order to build it, and the skill for each piece**: the messages (`waveflow-schema`), each
   kernel in Python and its harness test (`waveflow-kernel`), its fixed-point arithmetic and formats
   (`waveflow-fixed-point`), its HLS body (`waveflow-kernel-hls`), a
   composite (`waveflow-pipeline`), a kernel shared or on a cycle (`waveflow-shared-kernel`), a library
   block configured, tested and priced rather than rebuilt (`waveflow-blocks`), a device's
   adaptors (`waveflow-device`), a device beside the RF converters and its sample buffers
   (`waveflow-rf`), the system and its tests
   (`waveflow-system`), and how fast it runs and what it takes of the part, each module timed in its
   own harness (`waveflow-performance`). Bottom-up: the golden first, each module alone, then the whole.
   A first budget -- the throughput a share of the part allows -- comes from the platform's records
   before any code (`waveflow-performance`, *Planning*).

End with how the map depends on what was not given (below), then the two or three questions whose
answers pick among the options (the rate, what feeds it, who configures it), most decisive first, then
the next steps (below). Keep it to about a screen; read only what a number or a name needs.

**Next steps, as a choice.** Close with one line offering two or three concrete next steps, not a bare
"should I build it?": *draw it* (`waveflow-diagram`), *work it out at your numbers* (the regimes, a rate
check, a budget), *what it would cost* (`waveflow-performance`), *pin it down* (a one-page brief, *From the answer
to the brief* below), *start building* (the golden first).
When they say to go ahead and design or build, that is the next turn's work: follow the process for the
closest frame (`waveflow frames --text`, `waveflow process <frame> --text`) and the skills in the build
order above, starting with the messages and a bit-exact golden.

## When the question is open

Most questions leave out what the design depends on: the sample rate, the sizes, the number of
channels or hypotheses, the part. Answer anyway, then ask -- a list of questions alone teaches nothing.

1. **Name the problem in one line of signal processing** ("a sliding correlation against D
   Doppler-shifted copies of a known preamble"). If the question is vague, pick the likeliest reading and
   say so ("I'll take this as an FMCW range-Doppler processor"). Ask before answering only when no reading
   gives any architecture.
2. **State the assumptions**: a short table of typical values, each marked *assumed*. Never let a number
   you chose read as one you were given.
3. **Give the general map** -- the one that holds over most of the range -- as in the steps above.
4. **Show how it depends on the parameters**: the work as a formula in them, then the regimes where the
   map changes (a small table: when, what changes, why), with the rate check worked at the assumed values.
   This is the answer's most useful part; keep the table to four or five rows. Leave resources out unless
   asked -- no DSP counts or shares of the part -- except one rough figure where a regime plainly does not
   fit the part, since that is what rules it out, labelled as your estimate.
5. **Ask the two or three questions that pick a regime**, most decisive first.
6. **Offer the next steps** (above), one of them exploration: which option is cheapest at their numbers,
   and whether it keeps up under load, is what Waveflow's simulation and measured records answer
   (`waveflow-performance`).

## From the answer to the brief

When the person accepts the first answer or asks to go on, the next turn writes **the brief**: one page,
a markdown file beside the sketch, that turns the answer's open questions into decisions the person accepts
or changes. It is the first place they commit to anything; no code yet.

- **The parameters**, a table of value and why: rates, sizes, channels or antennas, the part and clock,
  and the timing that sets every deadline (a symbol, a frame, a slot in cycles).
- **The algorithm** as the answer proposed it, and **what is precomputed** and by whom.
- **The workload** in outline: the channels or signals, the sweep (SNR, delay spread, load), the traffic.
- **The metrics and their targets**, each with the step that measures it: the one a user of the result
  feels (an estimator's SNDR loss after equalization, a detector's miss rate at a false-alarm rate, a
  BER), not a proxy; the fixed point's own loss; throughput, latency and resources.
- **Out of scope**, and **the questions left to the person**, numbered.

Then each later step ends the same way: what was decided, written into the brief with its date (a
question answered is struck through and answered; a metric gets its measured value), and the next step
as a choice. The steps, each with its skill: **the workload** (`waveflow-system`, *The workload*),
**the golden**, float first, judged by the metric (`waveflow-fixed-point`, *Float first*), **a timed
pysim** before any RTL (`waveflow-performance`, *Timed before RTL*; `waveflow-timeline` to see it).
Don't make several of these steps in one turn: the person decides between them. The worked case is
`chest_kr` (`examples/chest_kr/index.md`; its brief: `waveflow_get_example("chest_kr", file="brief.md")`).

## The shape of an answer

> **Stages.** Range FFT per chirp, corner turn, Doppler FFT per range bin, `|·|²`, CFAR. One FFT of each
> keeps up: 256 cycles a chirp at `L/R` (`dsp/ssr_fft/timing.md`) against 500 available.
> **Kernels.** `SsrFft` L=1024 and L=256 (library); `power_cfar`, a leaf kernel of mine (`|·|²` and CFAR
> fused). The corner turn is a memory, not a kernel.
> **Adaptors and devices.** Device 1: `Rfdc` → range FFT → memory writer (chirps into the corner-turn
> buffer). Device 2: memory reader (by range bin) → Doppler FFT → `power_cfar` → queue out to the host,
> an interrupt per frame. The host sets the threshold through a register bank on device 2.
> **System.** Two devices, one memory, a crossbar, a `SwHost`; closest frame `bus_system`.
> **Order.** Schemas; the golden; `power_cfar` alone; each device in its harness; the system.
> **Open.** Chirp period; whether detections need angle (a third FFT across antennas).

An open question -- *"a preamble detector on one antenna that keeps searching for a known signal at
several Doppler offsets"*:

> **The problem.** A sliding correlation of the input against D Doppler-shifted copies of a known
> preamble of length L, the peak against a threshold.
> **Assumed.** fs = 30.72 Msps, L = 1024, D = 8, the `xczu48dr` at 250 MHz -- all mine; tell me yours.
> **Map.** FFT correlation by overlap-save: a forward `SsrFft` per block of N = 4096 (lengths are powers
> of 4, and N ≥ 2L), a leaf kernel multiplying by the conjugate preamble spectrum for each Doppler bin,
> D inverse FFTs, then `|·|²` and a peak search. One FFT with `direction="runtime"` does all 1 + D
> through an arbiter (`waveflow-shared-kernel`). Device: `Rfdc` → kernels → a queue out of detections; a
> register bank for the threshold.
> **Rate check.** A block brings N − L + 1 = 3,073 new samples, every 3,073 / fs = 100 µs = 25,000
> cycles; the 1 + D = 9 FFTs take N/4 = 1,024 cycles each (`dsp/ssr_fft/timing.md`), 9,216 in all: 37 %.
> One FFT keeps up while (1 + D)·fs ≲ 750 Msps at this L.
> **How it depends.**
>
> | when | the map | why |
> |---|---|---|
> | the largest Doppler ≲ fs / 4L (7.5 kHz here) | D = 1: no Doppler bins | the phase turns under a quarter turn over the preamble: under 1 dB lost |
> | Doppler steps are multiples of fs/N | each bin a rotation of the one spectrum | otherwise each bin needs its own forward FFT too |
> | (1 + D)·fs above ~750 Msps | a second FFT, a pool (`StreamDispatch`) | one FFT is busy all the time |
> | fs·L·D / f_clk ≲ 15 (short preamble, few bins) | a direct correlator, no FFT | that many complex multipliers is about one FFT's 60 DSP |
> | the assumed values, done directly | ruled out | ~1,000 complex multipliers, roughly 3,000-4,000 of the part's 4,272 DSP (my estimate) |
>
> **Ask.** The sample rate; the preamble length; the Doppler range and step.
> **Next.** Tell me your numbers and I'll say which regime you are in -- or I can draw this, or start
> on the golden model. Which option is cheapest, and whether it keeps up at peak load, is what
> Waveflow's simulation and measured records answer.

## When they ask to see it

Draw the map before any code: load `waveflow-diagram`, write the map as a sketch, and run
`waveflow diagram`. Its warnings check this skill's rules too: a kernel on anything but a stream is
missing an adaptor.

## Before you answer, check

- [ ] Every block is named as a kernel (leaf or composite), an adaptor, a device or a memory.
- [ ] Each kernel's interfaces are streams; whatever is not a stream is reached through an adaptor.
- [ ] Library kernels only where they are hard to build; simple stages fused and written.
- [ ] A missing block or option the best map needs is named as an extension, not designed around.
- [ ] No split, size or rate is justified by what Waveflow lacks; each is justified by the algorithm.
- [ ] One rate check, each number with its source.
- [ ] What is precomputed and loaded (by the host, offline, or at build) is named, and what would move it
      into hardware.
- [ ] An open question: the problem named in a line, every assumed number marked, the regimes where the
      map changes, the questions that pick one, and a pointer to exploration.
- [ ] The frame, the closest example, the build order and the skill for each piece are named.
- [ ] A chat answer of about a screen: no files, no code; no resource figures unless asked or ruling an
      option out.
- [ ] It ends with the deciding questions and a choice of next steps, not a bare offer to build.
