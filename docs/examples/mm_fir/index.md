---
title: A memory-mapped FIR
parent: Reference examples
nav_order: 7
has_children: true
example_dir: examples/mm_fir
summary: "A kernel the host configures over the bus. A free-running FIR whose taps are a register bank and whose samples and results are queues, all behind an AXI slave port that a host program writes and reads through AMD's crossbar. The kernel stays stream-only; a memory-mapped adaptor in the RTL top turns bus transactions into its messages. Because a config and the samples travel on different streams, the order between them is carried in the messages: each packet's in-band header names the config it needs by its id, the kernel waits for that config, and a response FIFO echoes which config each packet was filtered with. Bit-exact against an exact-integer golden in pysim and at RTL, in two adaptor topologies."
---
# A memory-mapped FIR

## Learning objectives

1. **Choose a view for each kind of host traffic**: a register bank for the config (shadow and commit)
   and the status (the latest value), queues for the samples, results and responses, laid out as the
   kernel type's `MemSlaveLayout` and reached by the host as `at(view, base)`
   ([slave adaptor](slave_adaptor.md); `test_rung1_fixed_taps_bit_exact`, `test_message_sizes`).
2. **Order a config against its data on another stream**: each config carries a `cfg_id`, each packet's
   header names the one it needs, the kernel waits for it, and a response echoes which config was used
   ([protocol](protocol.md); `test_a_config_committed_late_is_waited_for`,
   `test_negative_control_a_wrong_tag_is_exposed_by_the_responses`).
3. **Build one device in two adaptor topologies** -- a front per view (`per_view`) or one front and a
   generated decoder (`one_front`) -- with one address map and the same host program
   ([synthesis](synth.md); `test_the_host_is_the_same_class_with_the_same_schedule_in_every_wiring`,
   `test_mm_fir_rtl_bit_exact`).
4. **Wait on interrupts, never poll**, and line pysim's bus operations up with the RTL's
   ([Python simulation](pysim.md#how-close-is-pysims-timing); `test_mm_fir_rtl_host_never_polls`,
   `test_mm_fir_host_traces_match_pysim`, `test_mm_fir_rtl_cycles`).

## What it shows

A free-running FIR a host configures over the bus. Its taps are a register bank and its samples and
results are queues, all behind one AXI slave range reached through AMD's crossbar. The kernel stays
stream-only; a [memory-mapped slave adaptor](../../guide/interface/axi_mm/slave.md) in the RTL top turns
bus transactions into its messages. [Block diagram](diagram.html).

## The files

| file | what to copy from it |
|---|---|
| `examples/mm_fir/mm_fir.py` | the schemas (`cfg_id` in the config, the header and the response), the views in `mm_views`, `MmFir.run_iter` waiting for its config, the host program, the golden |
| `examples/mm_fir/include/mm_fir_task.h` | the hand-written HLS body: straight-line per packet, the sample loop at II=1 |
| `examples/mm_fir/mm_fir_host.h` | the C++ host, line for line the Python `FirHost`: a writer thread and a reader, on the generated endpoints (`cfg`, `qin`, `qout`, `qresp`, `status`) |
| `examples/mm_fir/mm_fir_build.py` | the build DAG for both topologies, the scenario, `--probes` for handshake probes |

## The trap

**A config and its data on two streams have no order.** Committing taps to a register and pushing
samples into a queue does not say which samples the taps apply to; a host that commits late, or a
kernel that runs ahead, filters with the wrong taps and still produces plausible numbers. The `cfg_id`
carries the order, and the response FIFO makes a mistake visible:
`test_negative_control_a_wrong_tag_is_exposed_by_the_responses` runs a host that tags every packet with
the wrong config and checks that the responses expose it.

## Checked by

- pysim: `tests/examples/test_mm_fir.py` -- one tap set, switches at samples 16, 96 and 101, the late
  commit and the wrong tag, each in three wirings; the RTL crossbar generated from the pysim one.
- RTL: `tests/examples/test_mm_fir_xsi.py` (`-m xsi`) -- both topologies bit-exact against the golden
  through a mid-stream tap switch, no polling, the host's bus traces against pysim's, and the cycle
  counts: 618 (`per_view`) and 611 (`one_front`), pysim 635, within the gate's 5%
  ([RTL simulation](rtlsim.md)). The tool version is not recorded on these pages.

## The pages

| page | answers |
|---|---|
| [Protocol](protocol.md) | a config, then per packet a header naming its config, the results and a response; why the id |
| [Slave adaptor](slave_adaptor.md) | the adaptor, its views, the local memory map and the global base, the views from the host |
| [Python model](python.md) | the schemas, `run_iter`, the host program, the golden |
| [Python simulation](pysim.md) | three wirings, the tap switch, the negative control, pysim's timing against RTL |
| [Build flow](build.md) | the build DAG for both topologies, the CLI |
| [Code generation](codegen.md) | what each pysim object generates, the generated top and headers, the HLS body |
| [Synthesis](synth.md) | csynth, the crossbar IP, the Verilog top in both topologies, the generated decoder |
| [XSI testbench](xsi.md) | the C++ host program, the conformance gate, the bus master |
| [RTL simulation](rtlsim.md) | both topologies bit-exact, 618 and 611 cycles |

## Run it

```bash
pytest tests/examples/test_mm_fir.py
python -m examples.mm_fir.mm_fir_build --through per_view_pysim       # pysim only, no Vivado
python -m examples.mm_fir.mm_fir_build                                # both topologies, end to end
pytest tests/examples/test_mm_fir_xsi.py -m xsi
```
