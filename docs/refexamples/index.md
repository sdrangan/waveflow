---
title: Reference examples
parent: Waveflow
nav_order: 3.2
has_children: true
summary: "The examples an agent copies from: the smallest checked design for each construct (a kernel on streams, a composite, state across firings, a bus slave, credits, a memory shared by address, the host-launched legacy path) and a harness for each library block (SsrFft, SystolicEngine, VecUnit, the Vitis FFT, memory copy, the crossbar, the RF shot buffers, a CPU), plus a template to copy and change. Each is listed in examples/catalog.yaml with its patterns, the Waveflow names it shows and the tests that check it."
---

# Reference examples

The smallest checked design for each construct, and a harness for each library block. They are what an
agent copies from: each one is listed with its patterns, the Waveflow names it shows and the tests that
check it in [`examples/catalog.yaml`](https://github.com/sdrangan/waveflow/blob/main/examples/catalog.yaml),
and `waveflow kb --text examples` finds them.

Each page opens with its learning objectives, then follows the shape of its kind: a **pattern** shows
one construct (what it shows, the files to copy, the trap, the tests that check it); a **block** shows
how to drive a block and what it costs (what it computes, driving it, measured, estimating a
configuration not measured, using it).

The tables below are generated from the catalog (`python -m examples.catalog_index`).

<!-- catalog:begin -->

## Patterns

How to write your own kernel or device: the smallest checked design for each construct.

| example | what it shows | patterns | checked |
|---|---|---|---|
| [Free-running polynomial](../examples/stream_kernel/index.md) | one free-running kernel on streams: the command-response protocol, its HLS body, its harness, the system flow | command-response, timing-model | pysim, csynth, xsi |
| [The polynomial on a bus](../examples/stream_kernel_mm/index.md) | the polynomial kernel behind memory-mapped queues on a crossbar, a two-thread software host on interrupts | bus-slave, software-host, command-response | pysim, csynth, xsi |
| [Block equalizer](../examples/block_eq/index.md) | stages at different rates, a StreamBroadcast, internal links, each stage in its harness and then the composite | composite, broadcast, command-response | pysim, csynth, xsi |
| [Composite kernel interleaver](../examples/interleaver/index.md) | a gather Y[i] = X[P[i]] on blocks of BRAM between load, compute and store, with its own fitted timing model | on-chip-blocks, memory-master, timing-model | pysim, csynth, xsi |
| [Block FIR with state](../examples/firblock/index.md) | a block FIR with coefficients loaded once and a tail carried between blocks; two bodies for one specification | state, fixed-point, composite, resource-model | pysim, csynth, xsi |
| [State that survives at RTL](../examples/state_toy/index.md) | the smallest design that needs state across firings, checked at RTL | state | pysim, csynth, xsi |
| [A memory reached three ways](../examples/bram_access/index.md) | a memory outside the kernel: hand-written Verilog joined by a generated wrapper, a true dual-port BRAM shared by two tasks | rtl-module, bram-port | pysim, csynth, xsi |
| [A ring written through BRAM port B](../examples/bram_ring/index.md) | a kernel writes a banked ring through BRAM windows' port B; the blocks are read back over the crossbar | bram-port, bus-slave, memory-master | pysim, csynth, xsi |
| [A memory-mapped FIR](../examples/mm_fir/index.md) | a FIR a host reaches over the bus: a register bank and queues, a config ordered against its data by an id | bus-slave, software-host, command-response | pysim, csynth, xsi |
| [Two kernels on a bus](../examples/markov/index.md) | two kernels on a bus: a credit stream across the crossbar, a shared memory, several bus masters, interrupts | credit-stream, multi-master, software-host, memory-master | pysim, csynth, xsi |
| [An RF delay through sample buffers](../examples/rf_blk_delay/index.md) | the default RF pattern: the user's logic reaches each converter through a sample buffer | rf-converter, rf-buffer | pysim, csynth, xsi |
| [The smallest feedback cycle](../examples/ring_stub/index.md) | the smallest cycle: one unit used twice per job, its output fed back, a tag beside it and credit on the loop | feedback-cycle, credit-stream, shared-kernel | pysim, csynth, xsi |
| [Streaming polynomial](../examples/stream_inband/index.md) | the legacy example: the polynomial host-launched (ap_start, s_axilite, a sequential testbench, csim and cosim); new designs use stream_kernel | host-launched, command-response | pysim, csim, cosim |

## Blocks

A library block in a harness: how to drive it and what it costs.

| example | what it shows | drives | checked |
|---|---|---|---|
| [Waveflow's FFT, at full rate](../examples/ssr_fft/index.md) | SsrFft, a full-rate streaming FFT, in its harness: tests, timing and resources at five lengths | `SsrFftTB` | pysim, csynth, xsi |
| [A systolic matrix multiply, measured](../examples/systolic/index.md) | SystolicEngine in its harness, measured at RTL against its three bounds, the binding stage found from a trace | `SystolicEngine`, `SystolicEngineMem` | pysim, csynth, xsi |
| [Toy vector programs](../examples/vecunit/index.md) | three toy programs for the programmable vector unit, checked by the assembler and bit-exact with NumPy | `VecUnit`, `VecUnitConfig` | pysim, csynth, xsi |
| [Wrapping vendor IP: the Vitis FFT](../examples/vitis_fft/index.md) | AMD's FFT wrapped as a module and calibrated as a black box (a reference: use SsrFft) | `VitisFftFixture` | pysim, csynth, xsi |
| [Free-running memory copy](../examples/memcpy/index.md) | MemRStream and MemWStream, the memory adaptors, in a copy kernel: also the pattern for a kernel that masters memory | `MemRStream`, `MemWStream`, `HwSystem`, `DutTop` | pysim, csynth, xsi |
| [What a crossbar costs](../examples/xbar_profile/index.md) | the AXI crossbar measured into a platform's record store: a census by shape, mode and width, not a design | `AxiXbarConfig`, `SweepRunner` |  |
| [A pool of CG workers](../examples/cg_pool/index.md) | a pool of M CG workers: StreamDispatch sends each job to a free worker, StreamArbiter merges the results | `StreamDispatch`, `StreamArbiter` | pysim, csynth, xsi |
| [Playing a stored waveform](../examples/rf_shot_tx/index.md) | RfShotTx: a stored waveform played out of memory at the converter's rate | `RfShotTx`, `Rfdc` | pysim, csynth, xsi |
| [Capturing without losing anything](../examples/rf_shot_rx/index.md) | RfShotRx: a capture into two memory regions, every loss reported | `RfShotRx`, `Rfdc` | pysim, csynth, xsi |
| [Measuring a delay with an address](../examples/rf_shot_loopback/index.md) | the two shot buffers closed through one converter, a delay read as an address difference | `RfShotTx`, `RfShotRx`, `RfSampDelay` | pysim |
| [Micro-scheduler on a CPU](../examples/cpu_sched/index.md) | a micro-scheduler as software on the calibrated Cortex-A53 beside the hardware | `Processor`, `SwFunction`, `CpuPlatform`, `CpuReport` | pysim |

## Templates

A one-off datapath with no library block, measured so a similar block can be estimated: copy it and change it rather than import it.

| example | what it shows | drives | checked |
|---|---|---|---|
| [Vector multiply resource modeling](../examples/vecmult/index.md) | a vector multiply swept over two parameters and a resource model fitted from the sweep | `ParamGrid`, `ModuleStore`, `KernelTask` | pysim |

<!-- catalog:end -->
