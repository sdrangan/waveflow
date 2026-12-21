---
name: waveflow-blocks
description: Use Waveflow's library blocks instead of rebuilding them -- find the right one in the catalog (systems/library.md, and its list of what no block covers), choose between a library block, a kernel of your own and software on the processor, then configure, wire, test and price it -- the streaming FFT (SsrFft -- L, reorder, inverse or direction per frame, RadixWord ports, frames by count, its harness SsrFftTB, its records on the xczu48dr platform), the systolic matrix multiply (SystolicEngine, SystolicEngineMem -- MUL, MUL_AH, GRAM, panels, the command and its rules, the bit-exact matmul model, the harness and the resource model in waveflow.linalg.cost), the NCO and CORDIC sin / cos (Nco as a tone or a mixer, SinCos -- the frequency per command, dphase, CORDIC or table, accuracy and cost), the stream blocks (StreamArbiter, StreamBroadcast, StreamDemux, StreamDispatch, StreamFramer, StreamPass), the calibrated processor for software beside the hardware (Processor, SwFunction, CpuReport, CpuPlatform on the A53 platform), and where VecUnit fits; never the retired blocks in waveflow/linalg/legacy. Use whenever a Waveflow design needs an FFT, a matrix product, a Gram matrix, a beamformer or a correlation, an oscillator, a mixer or frequency-offset correction, a sin / cos, a merge, split, copy or pool of streams, or control and scheduling software, or whenever someone asks which block to use, how to drive or test a library block, or what one costs in cycles, DSP, LUT or BRAM.
---

# Waveflow: using the library blocks

Waveflow ships blocks that are hard to build well -- a full-rate FFT, a complex matrix product, the
stream plumbing around a shared unit, a calibrated processor for software -- each with a bit-exact
model, a pysim module, an HLS body, a harness and measured records on a platform. This skill is how to
find one, configure it, drive it on its ports, test it and price it **without rebuilding it**. Writing a
kernel of your own is `waveflow-kernel` (its body `waveflow-kernel-hls`); timing and resources in
general are `waveflow-performance`; composites `waveflow-pipeline`; sharing a unit
`waveflow-shared-kernel`.

**Read first:** `systems/library.md` (*Library blocks and their models*): the catalog in the words of
the algorithm, each block's interfaces and how well its cost is known, *What no block covers*, and
*Pricing a point without building it*. Look up every name there or with `waveflow kb --text usage
<Symbol>` -- **do not guess an API name**: Waveflow is recent and specialised.

## The blocks

| block | what it computes | import | guide | example |
|---|---|---|---|---|
| `SsrFft` | a streaming FFT / IFFT of length `L = 4^S` (16 to 4096), 4 complex samples a cycle | `waveflow.dsp.ssr_fft.hw` | `dsp/ssr_fft/index.md` | `examples/ssr_fft/index.md`; `examples/fft_corr/index.md`, `examples/os_filterbank/index.md` |
| `SystolicEngine` | `C = q(A·B)`, `q(Aᴴ·B)` or the Gram matrix `q(Aᴴ·A)`, complex fixed point, operands on streams | `waveflow.linalg.systolic_engine` | `dsp/systolic/systolic_engine.md` | `examples/systolic/index.md` |
| `SystolicEngineMem` | the same for matrices in memory, tiled over the engine | `waveflow.linalg.systolic_engine_mem` | `dsp/systolic/systolic_engine_mem.md` | `examples/systolic/index.md` |
| `Nco`, `SinCos` | a tone, a mixer (frequency translation, offset correction) by a frequency set per command; cos / sin of an angle stream; CORDIC or a table, `S` samples a cycle | `waveflow.dsp.nco.hw` | `dsp/nco.md` | `examples/nco/index.md` |
| stream blocks | merge, copy, route, pool, frame, buffer framed streams | `waveflow.streams` | `streams/index.md` | `examples/os_filterbank/index.md`, `examples/cg_pool/index.md` |
| `Processor` + `SwFunction` | software beside the hardware, priced on a calibrated A53 | `waveflow.cpu` | `cpu/index.md` | `examples/cpu_sched/index.md` |
| `VecUnit` | a programmable vector unit (see the last section) | `waveflow.vecunit.unit` | `dsp/vecunit/index.md` | `examples/vecunit_cg/index.md` |

Import from the module, not the package: `from waveflow.dsp.ssr_fft.hw import SsrFft` (the package
`waveflow.dsp.ssr_fft` exports only the model, `Geometry` and `ssr_fft`).

## The rules

1. **Search the catalog before designing a block.** Reuse what is hard to build well (an FFT, a large
   complex matrix product, the memory adaptors, the RF converters, an NCO). Write a dedicated kernel for simple
   work -- an element-wise product, a magnitude, prefix sums, a threshold, a peak or interval search --
   fusing neighbouring steps: it is smaller and faster than a general unit. Put small, irregular,
   low-rate glue (deflation, a least-squares fit per source, track updates, scheduling) on the
   processor first, and let its report say whether it keeps up.
2. **Never rebuild a library block by hand**, copy its HLS body into your design, or edit its generated
   headers. A block that lacks an option you need is an extension to propose (what, where, its model,
   pysim, body, tests, page), following the block itself -- not a hand-made substitute.
3. **What no block covers** (`systems/library.md`): a direct inverse, Cholesky, LU or QR, a triangular
   solve; LDPC, polar, turbo, Viterbi, soft demapping; square root, log, `atan2`; sorting,
   top-k, tree search; resampling and the filters of a DUC / DDC (its mixing is `Nco`). Such a step is
   yours to build, and its cost is **unknown until a csynth probe**: say so, and name the
   configuration to synthesize.
4. **Never the retired blocks**: `SystolicUnit` / `SystolicCore`, `CgVectorUnit` / `CgVectorCore`
   (`waveflow/linalg/legacy/`, bodies in `waveflow/build/legacy/`), nor the archived SIMD core. They
   remain only for `studies/mimo_cg` (`dsp/legacy/index.md`).
5. **Give every block the design's clock.** `SsrFft` and the systolic engine default to 250 MHz, the
   stream blocks to **100 MHz**: pass `clk=` explicitly, or a pysim run times them at the wrong rate.
6. **Read widths and formats off the built module**: `fft.m_out.bitwidth`, `fft.out_fmt`,
   `eng.out_format(op)`; never recompute them. Pack operands with the block's own utilities
   (`waveflow.linalg.lanes.to_words`, the RadixWord schema's `write_array` / `read_array`), never by hand.
7. **Price from the records, never from a guess.** Every number names part, clock and tool version
   (the packaged `xczu48dr_250mhz_vitis2025_1` is `xczu48dr-ffvg1517-2-e`, 250 MHz, Vitis HLS / Vivado
   2025.1) and is labelled measured, extrapolated or assumed. A library block is looked up, not
   re-measured; an unmeasured configuration is refused with the command that measures it -- run it.
   What may be extrapolated is the table in `waveflow-performance`, *What may be extrapolated, and what
   may not*: do not restate or stretch it.

## `SsrFft`: the FFT

```python
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.hw.clock import Clock

fft = SsrFft(name="fft", sim=sim, clk=Clock(freq=250e6), L=1024, reorder="pingpong")
# fft.s_in: 128 bits, fft.m_out: 216 bits, fft.out_fmt: ap_fixed<27,13>
```

- **Parameters**: `L` (a power of 4, at least 16; `R = 4` is fixed), `in_w` / `in_i` (16, 2), `tw_w` /
  `tw_i` (18, 2), `reorder` (default `"sob"`; **`"pingpong"`** is the build measured at every length
  and the one that keeps `L/R`), `inverse=True` (exact `1/L`), `direction="runtime"` (adds `s_dir`, one
  8-bit word a frame, bit 0 = inverse; each frame bit-exact with the fixed build), `lanes=True`
  (`VitisFft`'s four-port group), `pysim` (`"auto"` picks the word-exact chain where the platform has
  the configuration), `platform_dir`.
- **Ports**: `s_in` / `m_out`, one RadixWord a beat (4 complex samples; sample `n` in lane `n % 4` of
  word `n // 4`), natural order out. **Frames are delimited by count** (`L/4` beats), not `TLAST`: put
  a `StreamFramer(frame_words=L // 4)` before anything that reads whole frames (a demux).
- **Bit-exact model**: `waveflow.dsp.ssr_fft.model.ssr_fft(x_re, x_im, length, ...)` returns the bins
  and their format; the harness golden is `golden()` in `waveflow.dsp.ssr_fft.testbench`.
- **Test it**: `SsrFftTB` / `run_pysim(root, length=..., n_frames=...)` / `pysim_output(tb)` in
  `waveflow.dsp.ssr_fft.testbench` (driver -> FFT -> sink, every frame against the golden); the gates
  are `tests/dsp/ssr_fft/` and `tests/examples/test_ssr_fft.py`, the RTL flow `waveflow/dsp/ssr_fft/rtl.py`.
- **In your design** it is one child of your composite; `hls.write_sources_for(design, root,
  INCLUDE_DIR)` writes every FFT's headers, numbering identical copies so they do not share state;
  the tcl takes `solution_config=("config_rtl -reset state",)`. `fft_corr` is the worked case.
- **Timing**, by construction: a frame every `L/4` cycles, `L/4 + g` after a gap of `g`; latency about
  `17L/12` plus a few cycles a task, the same for every frame (1,497 cycles at `L = 1024`, measured,
  `dsp/ssr_fft/timing.md`). Only `pysim="words"` is exact when the consumer back-pressures the FFT.
- **Resources**: `waveflow.dsp.ssr_fft.calib.csynth(fft, calib.default_platform())` returns the
  record. Fifteen configurations are on the platform (`dsp/ssr_fft/calibration.md`): `L` = 16 to 4096
  forward, 1024 inverse, 64 runtime, the `sob` reorder and lanes at 64 / 256 / 1024. At `L = 1024`,
  ping-pong, forward: 48 DSP, 54 BRAM_18K, 22,519 LUT, 26,203 FF, 2.901 ns estimated (csynth, Vitis HLS
  2025.1, xczu48dr at 250 MHz). **There is no resource model between lengths**: another length,
  format or option is `python -m examples.ssr_fft.ssr_fft_calibrate --length <L> [--inverse]
  [--direction runtime] [--reorder sob] [--lanes]` (Vitis needed). Copies multiply.

## `SystolicEngine` and `SystolicEngineMem`: the matrix product

```python
from waveflow.linalg.systolic_engine import SystolicEngine, command
from waveflow.linalg.matmul import MatmulOp, matmul
from waveflow.utils.fixputils import Format, OMode, QMode

fmt = Format(12, 3, True, QMode.AP_RND, OMode.AP_SAT)          # W bits, I integer, rounded, saturated
eng = SystolicEngine(name="eng", sim=sim, Mmax=8, Kmax=8, Nmax=32, Pmax=4, R=4, C=8, L=4,
                     word_bits=128, a=fmt, b=fmt, c=fmt)
eng.status(command(1, MatmulOp.MUL, 8, 8, 32, npanels=4))      # what the receiver would answer
```

- **What it computes**: `MatmulOp.MUL`, `MatmulOp.MUL_AH` or `MatmulOp.GRAM` (`Aᴴ·A`, the operand sent
  once), exact before one rounding to `c`, bit for bit `waveflow.linalg.matmul.matmul(...)`. `form` 4
  or 3 real multiplies a complex product (same values, different DSP / LUT).
- **Parameters**: the largest `m`, panel `kp`, `n` (`Mmax/Kmax/Nmax`), panels summed on chip (Pmax),
  the array `R × C`, lanes `L` (`R <= L`), `word_bits` 32 to 512, formats `a`, `b`, `c`. At `Pmax=1` the
  array is hand-written RTL (`SystolicArray`) -- the build that closes 4 ns up to 32 × 32.
- **Ports and messages**: `s_in` takes an `EngineCmd` (`tx_id`, `op`, `m`, `kp`, `n`, `npanels`, `nb`,
  `keep_a`) then its operands in `operand_order(c)`; `s_out` gives per output an `EngineResp` then `C`;
  `m_status` one `EngineStatus` per command. `m` must be a multiple of `R`, `n` of `C`: **pad with
  zeros** for other shapes. A refused command (BAD_DIMS, BAD_OP) is fatal: the receiver stops until
  reset (`systems/command_response.md`). Batch outputs into one command (`nb`) to spread its fixed
  cost. `SystolicEngineMem` takes an `EngineJobDesc` on `s_job`, reads and writes block-major matrices
  over `m_in` / `m_out` (`block_major`, `read_c`) and answers an `EngineDone` on `s_done`.
- **Test it**: `harness(eng, workload="test")` (`waveflow.hw.harness`) with the engine's own
  `workload()` / `golden()`; `examples/systolic/engine_harness.py` (`engine()`, `build_dag(...)`, `python
  -m examples.systolic.engine_harness --root <short dir> --through golden` for pysim only) and
  `engine_mem_harness.py`. Gates: `tests/linalg/test_systolic_engine.py`, `tests/examples/test_systolic.py`.
  `pysim="flat"` for long system runs (within 2 % of the tasks' timing); `"tasks"` to see inside.
- **Timing**: the largest of three bounds -- compute, input words, output words
  (`dsp/systolic/systolic_theory.md`) -- plus fixed costs a command. Measured at the centre above (Vitis
  HLS / xsim 2025.1, xczu48dr, 4 ns): `8×8×32` back to back in 171 cycles with 64-bit words, 94 with
  128-bit, 81 an output with four outputs a command. At 16 × 16, 512-bit words, `Pmax=1`: a 256-sample
  Gram matrix and a 16 × 256 scan in 566 cycles back to back (`dsp/systolic/systolic_engine.md`).
- **Resources**: `type(eng).get_rm(cost.platform())` with `from waveflow.linalg import cost`, then
  `.predict(eng)` and `.confidence(eng)` -- no toolchain. DSP and BRAM are counted by rule (exact);
  LUT and FF are fitted per task, 3.7 % / 3.3 % mean on held-out builds (`examples/systolic/resource.md`).
  Quote the confidence and its `facts["summary"]` (it names the weakest task). csynth's LUT and FF were
  about twice the implemented at 16 × 16: closing timing is checked by implementation, not by the model.

## The stream blocks

Short, because `waveflow-pipeline` and `waveflow-shared-kernel` teach the patterns around them: load
those for the design, and read the block's page before wiring it. Each has a `workload()`, so
`harness(block)` tests it alone (`tests/streams/`). Pass `clk=`. The arbiter, demux and dispatch have
records at 2 and 4 ports on the RFSoC platform; the rest move a word a cycle by construction.

- `StreamArbiter` (`n_in`, `frame_bursts`, `policy`): several clients' whole frames into one stream,
  and so into one shared kernel; the winner on `m_sel` -- `streams/arbiter.md`.
- `StreamDemux` (`n_out`, `route`): each frame back to its client, by `s_sel` or a header field -- `streams/demux.md`.
- `StreamBroadcast` (`n_out`): every word to every output, in lockstep; drain your copy before waiting
  on a sibling -- `streams/broadcast.md`.
- `StreamDispatch` (`n_out`, `credits`, `policy`): jobs of varying length to a pool of identical
  workers, credits back on `s_free` -- `streams/dispatch.md`.
- `StreamFramer` (`frame_words`): `TLAST` every N words, after a block that frames by count -- `streams/framer.md`.
- `StreamPass`: a FIFO stage; the calibration shell's port -- `streams/pass.md`.

## The processor: software beside the hardware

It charges **compute only**: bus traffic goes through the bus model, so split a task at each
hardware interaction.

```python
from waveflow.cpu import Processor, SwFunction
from waveflow.cpu.platform import CpuPlatform

plat = CpuPlatform.load()                                    # a53_hpi_1200mhz_gem5v25_1_vitis2025_1
cpu = Processor(name="cpu", sim=sim, config=plat.cpu_config(n_cores=1))
cdot = plat.sw_function("cdot_q15")                          # a calibrated family
feats, cycles, energy_pj = cdot.price({"n": 1024}, plat.cpu_config(n_cores=1))
# inside a SimPy process: result = yield from cpu.execute(func, *args, prio=p)
```

- A `SwFunction(name=..., fn=..., cycles=...)` runs real Python and returns `(result, counters)`; the
  counters are priced by a calibrated model. **Use a calibrated family when your code does the same
  work** (`sched_ops.add` / `.delete` / `.reprio` / `.sort`, `cdot_q15`, `gather_hist`, `dispatch`,
  `ctx_switch`); price other arithmetic by the nearest family with the mapping stated (a complex MAC as
  four `cdot_q15` elements), or mark it unknown.
- **Decide inside the call**: the body runs when a core is granted; a choice made by the caller
  beforehand is stale (`examples/cpu_sched/index.md` found two races this way). Lower `prio` is more
  urgent; `CpuConfig(preemptive=True)`; `cpu.interrupt(handler)`.
- **Read `cpu.report()`** (a `CpuReport`): utilization per core, per-function latency and queueing,
  energy, footprint, and the confidence of every price. EXTRAPOLATED means a call left the calibrated
  range: quote it.
- **Known limits** (`cpu/calibration.md`, gem5 v25.1 HPI, gcc 13.3.0 from Vitis 2025.1): single small
  calls can miss by tens of percent (a sort of six: 46.8 %); back to back the model priced
  `cpu_sched`'s scheduler **43.1 % high**. Rank configurations by load rather than trusting absolute
  latencies of small calls. Tests: `tests/cpu/`, `tests/examples/test_cpu_sched.py`; `-m gem5` re-measures.

## `Nco` and `SinCos`: oscillators and mixers

Read `dsp/nco.md` first; `examples/nco/` is the block in its harness, to copy.

- **Which.** `Nco(source=1)` makes a tone; `Nco(source=0)` is a mixer, its data on `s_data` and its
  commands on `s_cmd` (two streams: they come from different sources). `SinCos` is the bare core, an
  angle stream in and `(cos, sin)` out, with no commands. Import from `waveflow.dsp.nco.hw`.
- **The frequency is per command**, never a build parameter: `NcoCmd(tx_id, flags, n, phase0, dphase)`.
  The sample rate is `S` times the clock; `dphase = round(f / fs * 2**32)` for `wp` = 32, a negative
  frequency `-dphase % 2**32`. The mixer multiplies by `exp(+j·2π·phase)`: to bring `+f` to DC, command
  `-f`. `flags = CONTINUE_PHASE` starts where the last command left off (a tone split over commands).
- **Configure from accuracy and cost** (the tables in `dsp/nco.md`). The table (`impl="lut"`) with
  `datapath="multiply"` is about 4 times cheaper in LUTs than CORDIC, and spends DSPs and a BRAM a
  lane; CORDIC spends no BRAM, and its error is about `2**(16 - n_iter)` LSBs at a 16-bit output. A
  tone's SFDR is about `6.02·wa` dBc whichever core. `n` must be a positive multiple of `S`.
- **Errors are fatal**: a data burst shorter than `n` (`NcoCode.TLAST_EARLY`) or a bad `n`
  (`NcoCode.BAD_N`) answers its status and stops the block until a reset. Test both, counting statuses.
- **Test** in its harness against the model: `NcoJob`s for the commands (and the mixer's data), then
  `harness(nco, workload=nco_stimulus(nco, jobs))`, compared with `nco_expected(nco, jobs)` word for
  word (`tests/dsp/nco/`).
- **Price** with `Nco.get_rm` / `SinCos.get_rm` (or `estimate_system`): EXACT for a configuration in
  the ledger, INTERPOLATED between. Its timing is calibrated: latency is the loop's depth (7 to 15
  cycles), a word a cycle after it. A configuration with no timing record runs on a placeholder seed;
  `python -m waveflow.dsp.nco.timing run` times it on a machine with Vitis.
- **Beside the converters**: the RFSoC's hard mixer suits a fixed tuning; `Nco` is for a frequency
  that changes per command, phase carried across bursts, or mixing in the fabric (`waveflow-rf`).

## `VecUnit`, in one paragraph

`VecUnit` (`waveflow/vecunit/`, `dsp/vecunit/index.md`) is a programmable complex fixed-point vector
unit, meant for reconfigurable settings -- modes switched at run time, algorithms updated after
deployment, many low-rate tasks sharing one unit. It is **not a default block**: for a fixed workload
a dedicated kernel wins on area and rate. Its instruction set (`dsp/vecunit/isa.md`) has no compare,
maximum, select, branch or square root, so a search, an argmax or "repeat until nothing is detected"
cannot run on it until it is extended -- an extension built and costed like any new block. Read its
guide before choosing it; this skill does not teach it.

## Which page before which step

| step | page |
|---|---|
| which block, what no block covers, pricing before code | `systems/library.md` |
| the FFT | `dsp/ssr_fft/parameters.md`, `dsp/ssr_fft/interfaces.md`, `dsp/ssr_fft/build.md`, `dsp/ssr_fft/timing.md`, `dsp/ssr_fft/calibration.md` |
| a matrix product | `dsp/systolic/index.md`, `dsp/systolic/systolic_theory.md`, `dsp/systolic/systolic_engine.md`, `dsp/systolic/systolic_engine_mem.md`, `dsp/linalg_common.md` |
| a tone, a mixer, cos / sin | `dsp/nco.md`, then `examples/nco/index.md` |
| a stream block | `streams/index.md`, then its page |
| software on the processor | `cpu/index.md`, `cpu/scheduling.md`, `cpu/calibration.md`, `cpu/dse.md` |
| what may be extrapolated; composing a budget | `waveflow-performance`; `resource/systems.md` |

## Before you finish, check your own work

- [ ] Each step was looked up in `systems/library.md`; each is a library block, a kernel of your own
      (with the reason) or software on the processor; a step no block covers is named as such.
- [ ] No library block was rebuilt, copied or edited; no retired block (`waveflow/linalg/legacy/`) is used.
- [ ] Every constructor and import was checked against the code or its page; every block has `clk=`.
- [ ] Widths and formats are read off the built modules; operands are packed by the blocks' utilities.
- [ ] `SsrFft` frames are framed (`StreamFramer`) before anything that needs `TLAST`; engine shapes are
      padded to multiples of `R` and `C`; a refused command is treated as fatal.
- [ ] Each block has a harness test against its bit-exact model that counts frames, outputs and statuses.
- [ ] Every cost is labelled measured (part, clock, Vitis 2025.1, the page it came from), extrapolated
      (by which rule in `waveflow-performance`) or assumed; confidences are quoted; an unmeasured
      configuration was measured with the command the lookup named, or reported as unknown.
- [ ] Software on the processor uses calibrated families or states its mapping, and its report's
      confidence and the back-to-back limit are quoted beside its latencies.
