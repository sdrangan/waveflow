---
title: Two kernels on a bus
parent: Reference examples
nav_order: 8
has_children: true
example_dir: examples/markov
summary: "Two free-running kernels that talk over a shared bus, with no polling anywhere: a host sends commands and sleeps on interrupts; a generator kernel draws pseudo-random numbers and streams them to a Markov-chain kernel through a credit stream routed over the crossbar; the chain writes its states to shared memory and answers the host. The kernels are deliberately simple so that the example is about the links -- why a kernel writing another kernel's queue must hold credit, how the credit comes back without stalling the bus, and how the same kernels run joined directly. Bit-exact in pysim and at RTL with four bus masters on one crossbar (Vitis/Vivado 2025.1: 1951 cycles), and pysim within 1.4% of the RTL."
---
# Two kernels on a bus

## Learning objectives

1. **Make a kernel a bus master that writes another kernel's queue**, through an MM-stream with a
   reverse credit stream (`MmCreditStreamIF`), so a write never lands in a full queue and never stalls
   the bus ([the credit link](credit_link.md); `test_the_routed_link_never_stalls_and_batches_credit`,
   `test_a_credit_port_needs_its_window_declared`).
2. **Size a credit link**: a FIFO in front of a store-and-forward writer the size of what it gathers, a
   credit window that covers the link's round trip, credit batched every 32 words with `max_write` for
   liveness ([the credit link](credit_link.md#the-numbers); `test_markov_rtl_cycles`).
3. **Make a response mean done, not seen**: the chain's response is forwarded by its memory writer only
   after the write is acknowledged ([protocol](protocol.md); `test_markov_rtl_bit_exact`,
   `test_the_core_harness_answers_every_job`).
4. **Run the same kernels joined directly and over the bus**, four bus masters on one crossbar at RTL,
   with the host on interrupts ([the system](system.md); `test_bit_exact`, `test_markov_rtl_host_never_polls`,
   `test_markov_pysim_tracks_rtl`).

## What it shows

A generator kernel draws pseudo-random numbers and streams them, across the crossbar the host also uses,
into a two-state Markov-chain kernel; the chain writes its states to shared memory and answers the host,
which sleeps on interrupts. Across a bus a stream's back-pressure does not work -- a write into a full
queue stalls the bus -- so the producer holds credit before it writes. The kernels are a few lines each;
the example is about the links between them. [Block diagram](diagram.html).

## The files

| file | what to copy from it |
|---|---|
| `examples/markov/markov.py` | the schemas, the golden, `MarkovGen` and the chain (a composite with the framework's memory writer), `MarkovHost`, `markov_system` in both wirings, the credit link's views and sizes |
| `examples/markov/src/markov_gen_task.h` | the generator body: a loop a job, a step a cycle, credit checked between chunks |
| `examples/markov/src/markov_chain_core_task.h` | the chain body: a recurrence at a step a cycle |
| `examples/markov/markov_host.h` | the host's C++ twin: commands out, interrupts in, no polling |
| `examples/markov/markov_build.py` | the build DAG: codegen, csynth of the four tops, pysim, the RTL, `--probes` |
| `examples/markov/markov_figures.py` | a docs figure rendered by a build step from the golden |

## The trap

**A credit window shorter than the round trip.** With a 64-word queue the generator could run only 63
words ahead of what the chain had reported, less than a word's round trip through the FIFO, the writer,
the queue and the credit path back; it ran out of credit at every job start and the chain starved. The
128-word queue covers the round trip. The design stays correct either way -- only slower -- so the
catch is a cycle count: `test_markov_rtl_cycles` holds the RTL at its measured cycles, and
`test_markov_pysim_tracks_rtl` holds pysim to it.

**A response sent when the write is issued, not done.** A memory writer that reports before the memory
acknowledges lets the host read states that are not there yet. The completion waits for the write
response (`hls::fence`). The host reads the states back after each response, and
`test_markov_rtl_bit_exact` compares what it read with the golden.

## Checked by

- pysim: `tests/examples/test_markov.py` -- the generator against its published sequence, the chain's
  golden, bit-exact in both wirings, the link never stalls, no polling, the stationary distribution;
  `tests/examples/test_markov_units.py` -- each kernel and the memory in its own harness.
- RTL: `tests/examples/test_markov_xsi.py` (`-m xsi`, Vitis/Vivado 2025.1) -- bit-exact with four bus
  masters on one crossbar, no polling, 1951 cycles, pysim 1924 (1.4% under), the host's traces against
  pysim's; `test_markov_units.py` runs each kernel and the memory alone at RTL.
- Also: `test_markov_bd.py`, `test_markov_ip.py`, `test_markov_routes.py`, `test_markov_tieoffs.py`
  (the block design, packaged IP, area of the routes, the memory's tie-offs) and `test_markov_figures.py`.

## The pages

| page | answers |
|---|---|
| [Theory](theory.md) | a Markov chain, the two-state chain's math, one step simulated, the two modules |
| [Protocol](protocol.md) | every message and its order: command, draws, credit, states to memory, the response |
| [Python model](python.md) | the schemas, the golden, the generator and the chain |
| [The host](host.md) | `MarkovHost` step by step, and a checklist for writing your own |
| [The system](system.md) | `markov_system`: the modules, the memory, the direct and the bus wiring |
| [The credit link](credit_link.md) | the views, the routing, the numbers that size it |
| [Python simulation](pysim.md) | both wirings, the gates, the chain's output, the timing |
| [Build flow](build.md) | the build DAG, the CLI |
| [Code generation](codegen.md) | the four tops, the two bodies as loops |
| [Synthesis](synth.md) | csynth of the four tops, the crossbar IP, the Verilog top |
| [XSI testbench](xsi.md) | the host's C++ twin, the generated harness, the gates |
| [RTL simulation](rtlsim.md) | the four-master system under XSI, finding the time with probes |

## Run it

```bash
pytest tests/examples/test_markov.py tests/examples/test_markov_units.py
python -m examples.markov.markov_build --through pysim      # no Vivado
python -m examples.markov.markov_build                      # codegen, csynth, pysim, RTL, compare
pytest tests/examples/test_markov_xsi.py -m xsi
```
