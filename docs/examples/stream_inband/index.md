---
title: Streaming polynomial
parent: Reference examples
nav_order: 9
has_children: true
example_dir: examples/stream_inband
summary: "The command-response contract between a host and a streaming kernel, taught on a polynomial accelerator. Commands and their configuration travel on the input stream -- each DATA header carries its own coefficients -- responses on the output stream, and AXI-Lite carries only ap_start/ap_done and a halted/error/tx_id status. On an error the kernel closes its output burst with TLAST and returns; the host resets and starts again. Seven numbered rules, the reason for each, the alternatives and why they are worse, then the build: a pure bit-exact model, pysim, a hand-written C++ body behind a generated boundary, csim and cosim at 32 and 64 bits, all checked against expected responses computed from intent."
---

# Streaming polynomial: the host-launched command-response contract

## Learning objectives

1. **State a host-launched streaming kernel's contract as numbered rules** -- commands and their
   configuration in-band, AXI-Lite for control and status only, nothing carried over, the status cleared at
   every activation -- and check a design against them ([the contract](#the-contract);
   `test_the_coefficients_do_not_carry_over`, `test_the_header_carries_the_coefficients`).
2. **On an error, set the status, close the output burst with TLAST and return**; on the host, reset before
   the next `ap_start` ([the error path](error_path.md);
   `test_the_error_scenarios_halt_and_close_the_output_burst`).
3. **Write the body by hand behind a generated boundary** and check it in csim and cosim at 32 and 64 bits
   against responses computed from intent ([code generation](02_hls_codegen.md),
   [C simulation](03_csim_verification.md); `test_the_committed_body_is_used_not_a_stub`,
   `test_vitis_csim_cosim_and_timing`).

## What it shows

**The legacy host-launched path**, kept as its one example: `ap_start`, `ap_done`, a status register map
over AXI-Lite, a sequential testbench, csim and cosim. New designs are free-running: start from
[Free-running polynomial](../stream_kernel/index.md), the same arithmetic as a `FreeRunMod`.

A polynomial $y = c_0 + c_1 x + c_2 x^2 + c_3 x^3$ on bursts of float32 samples, as a `HostActivated`
kernel. Control travels **in-band**: each command is a header ahead of its samples on `in_stream`, and the
kernel runs one loop over the commands until an `END` command (or an error) ends the run; `out_stream`
carries a response header and the results for each `DATA` command; AXI-Lite carries only `ap_start`,
`ap_done` and the status registers `halted`, `error` and `tx_id`.

![The host sends commands on in_stream and receives responses on out_stream; AXI-Lite carries only ap_start, ap_done and the status registers](images/protocol.svg)

## The contract

These are the rules the kernel and the host follow.  They are numbered so that you can cite them
("this design breaks rule 4") and check your own design against them.

> **The `stream_inband` contract**
>
> 1. **Two streams.**  `in_stream` carries `CmdHdr | samples`, repeated.  `out_stream` carries
>    `RespHdr | results`, one per `DATA` command -- plus a `RespFtr` if the design needs one: a
>    fixed-length schema, sent as its own burst, holding only values that are known after the data.
>    A footer is response data and is sent only when the command succeeds.  This kernel has none.
> 2. **Everything the kernel computes with travels on `in_stream`.**  Each `DATA` command carries its
>    own coefficients.  The host never writes configuration over AXI-Lite.
> 3. **AXI-Lite carries only control and status.**  The host starts the kernel with `ap_start`.  The
>    kernel processes commands until `END` or an error, then returns (`ap_done`).  The host then reads
>    `halted`, `error` and `tx_id`.
> 4. **Nothing carries over.**  A `DATA` command depends only on its own header and samples: not on an
>    earlier command, and not on an earlier activation.
> 5. **The kernel clears its status at the start of every activation.**
> 6. **On an error, the kernel:**
>    1. sets `halted = 1`, `error` and `tx_id`;
>    2. puts TLAST on the last word it wrote, if it had started an output burst;
>    3. returns at once, reading nothing more from `in_stream`.
>
>    It writes no footer and does not try to recover.
> 7. **An error ends the run.**  After an error the contents of `in_stream` are undefined: commands
>    the host queued behind the failed one may still be there.  The host resets the accelerator and
>    its stream path before the next `ap_start`.  The kernel never drains to the next TLAST.

## Who does what

| When | Host | Kernel | Why |
|---|---|---|---|
| **start** | writes `ap_start` | clears its status | Rule 5: the status describes this run and no other. |
| **per command** | sends `DATA` (a header with its coefficients, then the samples) or `END`; never touches AXI-Lite | `DATA`: writes the response header, then one result per sample.  `END`: returns | Rules 2 and 4: one ordered path, so no race between configuration and data, and every command stands alone. |
| **on error** | waits for `ap_done`; reads `halted`, `error`, `tx_id` | sets the status, closes its output burst with TLAST, returns without reading more | Rule 6: a DMA receiving the output never waits for a TLAST that never comes, and no hardware is spent on recovery. |
| **restart** | resets the accelerator and its stream path; restarts; resends from the failed command | starts clean | Rule 7: the FIFO may still hold commands queued behind the error, so only a reset gives a known state. |

The reasons are argued at length, against the designs a student usually proposes first, in
[Why this contract](./why_not.md).

## A run is a batch

A host-activated kernel like this one runs a **bounded batch** of commands under a host program:
`ap_start`, commands until `END`, `ap_done`.  An error is fatal to the run.  The kernel stops
cleanly, and the host resets and starts over -- simple hardware, and a simple host.

A kernel that must run **continuously** and keep going after a bad packet -- a radio receiver, a
network function -- is a different design: a free-running kernel that resynchronizes on its own.
That is the free-running flow (`FreeRunMod`; see [the shapes a design takes](../../guide/systems/command_response.md#the-shape)),
not this one.

## The files

| File | What it holds | Written by |
| --- | --- | --- |
| [`poly.py`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/poly.py) | Schemas; the pure model (`poly_eval`, `poly_stream_model`); the module `PolyAccel`; the pysim testbench `PolyTB` | you |
| [`scenarios.py`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/scenarios.py) | The scenarios, their stimulus, their expected responses, and the checker | you |
| [`poly_body_impl.tpp`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/poly_body_impl.tpp) | The whole kernel body, in C++ | you |
| [`poly_tb.cpp`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/poly_tb.cpp) | The C++ testbench: one kernel run per scenario, recorded | you |
| [`poly_build.py`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/poly_build.py), [`run.tcl`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/run.tcl) | The build graph and the Vitis driver | you, mostly from stock steps |
| [`poly_figures.py`](https://github.com/sdrangan/waveflow/blob/main/examples/stream_inband/poly_figures.py) | The figures on these pages | you |
| `gen/poly.hpp`, `gen/poly.cpp` | The kernel boundary: tops `poly` (32-bit words) and `poly_bw64` | Waveflow |
| `include/*.h` | Schema headers, serializers, stream and testbench helpers | Waveflow |

`gen/`, `include/`, `data/`, `results/` and the Vitis projects are build output and are not
committed.

## The trap

**An error path that leaves the output burst open, or a host that does not reset, hangs the next run.** A
DMA receiving the output waits for a TLAST that never comes, and commands queued behind the failed one are
still in the input FIFO. Rule 6 closes the burst and returns; rule 7 resets. The error scenarios are
checked in the model, in pysim and in csim and cosim at both widths
(`test_the_error_scenarios_halt_and_close_the_output_burst`, `test_vitis_csim_cosim_and_timing`), and
`test_the_checker_rejects_wrong_answers` checks that the checker can fail.

## Checked by

- Python: `tests/examples/test_poly_demo.py` (the model, pysim, the error scenarios at 32 and 64 bits, the
  timing model) and `tests/examples/test_poly_codegen.py` (the generated boundary and the committed body).
- csim and cosim (`-m vitis`): `test_vitis_csim_cosim_and_timing`, Vitis HLS 2025.1, `xc7z020`.

## The pages

| page | answers |
|---|---|
| [Protocol and interfaces](protocol.md) | what crosses each interface, word by word, at 32 and 64 bits; the register map; when to add a footer |
| [Why this contract](why_not.md) | the alternatives, and what goes wrong with each |
| [The error path](error_path.md) | a failing command on the wire, from a co-simulation waveform |
| [Decisions your spec must make](decisions.md) | a checklist for adapting the pattern |
| [Python model](01_python_golden_model.md) | how the Python model is known to be right |
| [Code generation](02_hls_codegen.md) | what Waveflow writes and what you write |
| [C simulation](03_csim_verification.md) | how csim checks the error paths |
| [C synthesis](04_csynth_resources.md) | what was built, and whether every loop reaches II = 1 |
| [RTL co-simulation timing](05_cosim_timing.md) | what cosim tells that csim cannot |
| [Reading the protocol off a waveform](poly_axi_stream.md) | the bursts on the AXI-Stream signals |

## Run it

```bash
python examples/stream_inband/poly_build.py --through check_pysim   # Python only
python examples/stream_inband/poly_build.py --through summary       # everything, with Vitis
```

## Check your understanding

1. The host sends three `DATA` commands and then `END`, and the second command's TLAST comes early.
   What does the host see on `out_stream` and in the status registers, and what must it do before
   the next `ap_start`?
2. Why does the kernel clear its status at the start of a run, rather than leaving it to the host?
3. Two consecutive `DATA` commands carry different coefficients.  Which coefficients does each use,
   and which rule guarantees it?
