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

**Patterns** -- how to write your own kernel or device:

- [Free-running polynomial](../examples/stream_kernel/index.md) -- one kernel on streams, the command-response
  protocol, its HLS body, harness and system flow; [on a bus](../examples/stream_kernel_mm/index.md), behind
  memory-mapped queues with a software host.
- [Block equalizer](../examples/block_eq/index.md) -- a composite: stages at different rates, a `StreamBroadcast`,
  each stage in its own harness.
- [Composite kernel interleaver](../examples/interleaver/index.md) -- blocks of BRAM between stages, and a stage's
  own timing model fitted.
- [Block FIR with state](../examples/firblock/index.md) -- state across firings, fixed point, two bodies for one
  specification.
- [A memory reached three ways](../examples/bram_access/index.md) -- hand-written Verilog joined by a wrapper, a
  dual-port BRAM shared by two tasks.
- [A memory-mapped FIR](../examples/mm_fir/index.md) -- a register bank and queues, a config ordered against its data.
- [Two kernels on a bus](../examples/markov/index.md) -- a credit stream across the crossbar, several bus masters.
- Without a page yet (stage 5 of `plans/examples_restructure.md`): `examples/state_toy` (state that
  survives at RTL), `examples/bram_ring` (a BRAM window's port B), `examples/ring_stub` (the smallest
  feedback cycle with credits), `examples/rf_blk_delay` (the default RF pattern: a sample buffer at each
  end).
- [The host-launched polynomial](../examples/stream_inband/index.md) -- the legacy path (`ap_start`, a register
  map, a sequential testbench, csim and cosim), kept as the one example of it. New designs use the
  free-running polynomial.

**Blocks** -- a block in a harness: how to drive it and what it costs:

- [Waveflow's FFT, at full rate](../examples/ssr_fft/index.md) (`SsrFft`),
  [a systolic matrix multiply, measured](../examples/systolic/index.md) (`SystolicEngine`),
  [toy vector programs](../examples/vecunit/index.md) (`VecUnit`),
  [the Vitis FFT](../examples/vitis_fft/index.md) (vendor IP wrapped),
  [free-running memory copy](../examples/memcpy/index.md) (`MemRStream` / `MemWStream`),
  [what a crossbar costs](../examples/xbar_profile/index.md) (the AXI crossbar),
  [playing a stored waveform](../examples/rf_shot_tx/index.md), [capturing without losing anything](../examples/rf_shot_rx/index.md)
  and [measuring a delay with an address](../examples/rf_shot_loopback/index.md) (the RF shot buffers),
  [a micro-scheduler on a CPU](../examples/cpu_sched/index.md) (`Processor`); `examples/cg_pool`
  (`StreamDispatch`, no page yet).
- A template to copy and change rather than import: [vector multiply resource modeling](../examples/vecmult/index.md),
  a sweep and a resource model fitted from it.
