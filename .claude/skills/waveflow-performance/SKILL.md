---
name: waveflow-performance
description: Estimate, model and measure how fast a Waveflow design runs and how much of a part it takes -- a first budget before any code (what throughput fits in a share of an FPGA), the library's measured records (SsrFft configurations, stream blocks, memories) and what may be extrapolated from them, a timing model for a module of your own (timed phases), its harness, calibration workload and record (add_calib_steps, ModuleStore), a parent composed from its children's records with the parent's RTL as the check, and resources (csynth, estimate_system). Use whenever someone asks how fast a design will be, what throughput is achievable, how much of a part it uses, what fits in an FPGA, whether pysim's timing matches the RTL, or how to calibrate, time or price a module.
---

# Waveflow: timing and resources

How fast, and how big. Waveflow measures both **per module**, files each measurement as a **record**
under the module's identity on a **platform** (a part, a clock and a tool version), and **composes** a
design from its modules' records. This skill is the method: planning from records before any code,
what may be extrapolated, and how a module of your own gets its record.

**Read first:** `systems/calibration.md` (*Timing and resources*), then `calib/index.md` (*Model
calibration*), with `waveflow_get_doc` (MCP) or the checkout.

## The rule: a harness, a workload and a record per module

There is one pattern, with no shortcut:

- **Every timed module is calibrated alone, in its own harness**: it declares timed phases, a `calib`
  workload and `calib_holdout`. `add_calib_steps` times it at RTL and files the fit under its
  identity.
- **A parent is composed, never fitted.** Its pysim loads each child's record, and its RTL is the
  check. When the check misses, the miss names a module or an event that is not modelled yet: that
  module gets a phase and a harness. The parent never gets a constant.
- **A constant read off a composite's trace is not a model.** A "copy takes 18 cycles" seen in the
  parent's waveform is still a guess, and it breaks when anything around the module changes. Give
  that stage a harness instead (`os_filterbank` gave each of its three stages one).
- **Calibrate a module on the ports it has where it is used.** Alone, its ports are a top's
  AXI-Stream ports with register slices. Inside a composite they are internal FIFOs, and its loops
  are not timed the same there. A stage used inside a composite is calibrated in a shell,
  `harness(Stage, workload="calib", context="internal")`. The shell puts a `StreamPass` on every port,
  so the stage sits on FIFOs as it will in its parent. The record carries its context, and the
  parent's pysim loads the one that matches.
- **A seed is not tuned to the parent either.** Before calibration a phase predicts its seed. Take
  it from the body's structure (iterations, II, depth), label it a placeholder, and let the parent's
  check fail until the records exist (skip or strict-xfail it). Seeds solved from the parent's
  numbers so that pysim reproduces them are the one-off model by another name: the check would pass
  by construction and prove nothing.
- **Library blocks are looked up, not re-measured.** `SsrFft`, the stream blocks and the memories
  carry records on the packaged platform. A configuration it lacks is refused with the command that
  measures it, and that record joins the platform.

## Planning: a budget before code

A question like "roughly the best throughput on 10% of an RFSoC" is answered from records, in this
order:

1. **The budget in numbers.** Convert the rate to samples per cycle at the platform's clock (250 MHz on
   the packaged `xczu48dr` platform). Convert the share to counts of LUT, FF, DSP and BRAM_18K. A
   part's totals are in any csynth report on that part (`SynthReport.available`, *Reading the
   report*), or in its datasheet.
2. **The blocks.** Decompose the algorithm the way `waveflow-architecture` does, into kernels on
   streams, and name the library block for each one you can.
3. **Look up each block's record.** For `SsrFft`, the table of measured configurations, with each
   one's clock and resources, is in `dsp/ssr_fft/calibration.md`. Its timing is in
   `dsp/ssr_fft/timing.md`. For the stream blocks, memories and buses, see the platform pages under
   `calib/`. For the processor, see `cpu/index.md`.
4. **Compose.**
   - A pipeline's interval is its slowest stage's.
   - Its latency is the sum along the path.
   - Resources add, plus an integration term.
   - Copies multiply both throughput and resources. Divide the budget by one copy's cost to get the
     number of copies that fit.
5. **Label every number** as *measured* (a record, with its tool version), *extrapolated* (by which
   law, below) or *assumed*. An estimate is no stronger than its weakest part: `estimate_system`
   reports that part as `weakest:` (`resource/systems.md`, *The estimate*).

## What may be extrapolated, and what may not

| kind | examples | extrapolate? |
|---|---|---|
| a fitted span, inside its feature range | `fill = n - 1`, a latency constant | yes: that is the model |
| a fitted span, beyond its range | lengths past the largest calibrated | no: add the length to the `calib` workload and re-fit |
| resources of identical copies | N channels of one kernel | yes, they add; routing and the clock are checked by building |
| a library block, unmeasured configuration | an `SsrFft` length or direction not on the platform | no: the lookup refuses; run the command it names |
| anything csynth chooses | II, pipeline depth, BRAM vs LUTRAM, DSP mapping, the estimated clock | no: synthesize that configuration |
| another part, clock or tool version | a number from Vitis 2024.1, or another device | no: a record belongs to its platform |

Interpolating *between* measured configurations of a library block (e.g. the resources of an FFT
length between two measured ones) is allowed only for a rough plan. Say that you did it, and measure
the configuration before relying on it.

## A model for your own module

| step | read |
|---|---|
| what a timed phase is: spans between port handshakes, features | `timing_model/timed_phases.md` |
| declaring the phases beside the endpoints | `timing_model/insertion.md` |
| waiting them in the body: sequential, pipelined | `timing_model/block.md`, `timing_model/streaming.md` |
| the calibration workload, `calib_holdout`, `add_calib_steps`, `ModuleStore` | `flows/units_calibration.md` |
| how a span is fitted from the RTL trace | `timing_model/fit.md` |
| the harness the calibration runs in | `flows/units_harness.md` |
| composing a parent from its children's records, and ordering it after them | `flows/units_composing.md` |
| a memory's timing | `flows/units_calibration.md`, *A memory* |
| resources: csynth, per device, the system estimate | `resource/systems.md` |
| sweeping build parameters, priced by the models | `systems/dse.md` |

**Spans.** Start each span at an event the body waits on, and end it at a write the body issues. A
span measured from a write to a later write also counts the register slice behind the port, and
mis-charges it. Read the inputs a span depends on before its `timeout()`, so that no transfer ends
while the span is open.

**An element stage** (a body that processes individual elements, successive ones overlapping, at
II = 1: a word in, a word out, no length known) is timed differently from a loop per message:

- its fill is **fixed at 0** (`fixed=("fill_time",)`), never fitted: the input paces the output, and a
  fit would be the mean burst length, delaying every short burst;
- its latency is fitted, a constant per configuration (csynth's loop depth): seed it from the
  structure, and let each configuration's record replace it;
- `pipeline(..., overlap=k)` with `k` at least the latency, so short bursts are in flight together as
  at RTL. Compute such derived values in a method, never an attribute set in `__post_init__`: an
  attribute is hashed into the module's identity and moves the key its records are filed under.

**A first output that waits for two inputs** (a command and its data) gets a span from each to the
store's first beat: lower bounds, the later one decides. One alone is not enough, because the register
slice on a top's input takes the next data early and stretches a span measured from it. The `calib`
workload must make each bound hold somewhere: back-to-back commands, and commands whose data comes late
(`StreamBurst.gap_before`). Both are in `timing_model/streaming.md`; the NCO is the worked case.

**The worked example is `fft_corr`.** Its three stages are each calibrated alone and composed, and its
statuses come within 0.14% of the RTL (`docs/examples/fft_corr/calibration.md`). Copy its shapes.
`os_filterbank` does the same around a shared FFT.

## A resource model for your own module

A module that will be priced at configurations nobody synthesized gets a `VitisResourceModel`
(`resource_model/vitis.md`; `fir_block`'s `FirCompute` is the worked case,
`docs/examples/firblock/resource_model.md`). Its `resource_structure()` sits beside the body and
returns a `DesignStructure` with two halves:

- **Counted, no free parameters.** `multipliers=[MultGroup(count, operand_bits)]` for DSPs. Block RAM,
  UltraRAM and LUTRAM you count yourself, with a plain call per buffer you wrote:
  `bram_estimate(banks, depth_per_bank, elem_bits, part).blocks` for an array (its `.binding` says
  `"lutram"` below the threshold, then count `lutram_luts(...)` instead), `fifo_blocks(depth, bits,
  part)` for each `hls::stream`, a URAM count only where a `BIND_STORAGE` pragma asks for it. Pass
  the sums as `bram=`, `uram=`, `lutram_luts=`. A fully partitioned array is registers, not a block:
  count none, and put its bits in the basis. Do not write a memory wrapper of your own.
- **Fitted.** `lut_ff_basis=LutFfBasis(bases=[...], names=(...))` for LUT and FF, regressed per
  counter on the sweep's records. Start from the terms that describe your body, with no constant
  (the intercept is automatic):

| term | stands for | when |
|---|---|---|
| `lanes` (`LW`) | logic replicated per lane | a loop unrolled `LW` times |
| `n_mult` | the registers and glue around each multiplier | the design multiplies |
| `n_mult * acc_bits` | accumulator and pipeline registers at their width | multiply-accumulate; the accumulator widens with a parameter |
| `store_bits` | arrays partitioned into registers, in bits | a fully partitioned array |
| `log2(depth)` | address registers and counters | the body indexes a buffer or counts to a parameter |
| bits of FIFOs under a block | shift registers | `fifo_blocks` returns 0 for streams that scale with a parameter |
| `LW**2` | any-to-any lane routing | an index into the lanes is decided at run time |
| `LW**2 * log2(LW)` | the routing's select depth | only after `LW**2` alone misses on held-out points |

  Use the quantities the hardware is built from (a `HwParam`, a derived lane or multiplier count),
  never a runtime command field. Keep a term only if it lowers the **leave-one-out** error, not the
  in-sample fit, and give each counter its own subset when they grow differently (`fit_basis`).
  Read predictions, not coefficients: the two quadratic terms are collinear.

Count with the part's rules (`waveflow.calib.device_rules`, keyed on the part): on UltraScale+ the
BRAM layout is the cheapest legal shape, measured with Vitis HLS 2025.1 on xczu48dr. Then sweep
(`build/sweep.md`), fit (`resource_model/fit.md`) and check through `compose`.

## Timed before RTL: a plan

From an open question (`waveflow-architecture`, *From the answer to the brief*) the design is timed in
pysim **before any HLS body exists**, to choose its size. This is the seed rule above, used on purpose:

- Each stage is a kernel with its timed phases, **seeded from its body's structure** (a word a cycle on
  a link, `ceil(work / P)` cycles a word for `P` units, a pipeline depth) and every assumed number in
  one labelled table, so the plan says where each number came from. Nothing is fitted.
- **The knob is a build parameter** (units per cycle, lanes, copies), and the run is swept over it.
- **Read the answers off the run**, not off a formula: the latency against the brief's target; whether
  it keeps up (an input from converters that has to wait is samples lost); and what the latency costs
  elsewhere (what a later stage must buffer until the result is out).
- Tests pin the plan (the latency, that a too-small design falls behind) and say it is not the RTL. When
  the bodies exist, each stage is calibrated in its own harness and the seeds are replaced.

The worked case is `chest_kr` (`examples/chest_kr/index.md`: `chest.py`, `timeline.py`): the sweep picked 8 complex MACs a
cycle, and the run showed the one-slot latency costs a slot of buffered data.

## When Waveflow cannot answer

If no record or model exists for a block you need (a part with no platform, a library block with no
calibration path), do not invent a number and do not fit one to a parent. Say what is missing, and
propose the measurement: its harness, its workload, and where its record would live. In a design
outside the Waveflow repository, ask the user before changing Waveflow.

## Before you finish, check your own work

- [ ] Every number is labelled measured (with its platform and tool version), extrapolated (by which
      row of the table) or assumed.
- [ ] Every timed module has its own harness, a `calib` workload, `calib_holdout` and a record filed by
      `add_calib_steps`. No stage is timed by a constant read off its parent.
- [ ] A stage used inside a composite was calibrated in its shell (`context="internal"`), not at its
      own top's ports.
- [ ] No parent is fitted: its RTL is a check, and the bound is stated beside the gate.
- [ ] No seed was solved from the parent's numbers, and the parent's check does not pass on seeds.
- [ ] Each library block's configuration is on the platform, or the command that measures it was run.
- [ ] A miss against the RTL was located to a module or event before anything was changed.
- [ ] Resource numbers name their part and tool version, and a total is read with its `weakest:`
      verdict.
