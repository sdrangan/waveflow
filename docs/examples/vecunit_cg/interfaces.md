---
title: CG on the vector unit, interfaces
parent: CG as a vector program
nav_order: 5
---

# Interfaces

The unit's interface is the vector unit's own ([Vector unit interface](../../guide/dsp/vecunit/interface.md));
CG uses one input port and one output port.

## Messages

| stream | carries | per job |
|---|---|---|
| `s_lprog`, `s_xprog`, `s_sprog` | each task's program: a `VecJob(tx_id, ninstr)` word, then the instructions | one framed burst each |
| `s_in0` | `B`, then each `S`: `k × n` elements a burst, in the input queue's format | `1 + nit` bursts |
| `s_out0` | each `P`, then `X`: a `VecResp(tx_id, tag, k, n)` then `k × n` elements | `nit + 1` bursts |
| `m_status` | `VecStatus(tx_id, status)` | one |

The elements travel through the generated lane routines, packed as the queue's format at the port's
width (64 bits; 128 bits measured too).

## The protocol

Command-response, with the command split three ways: each task's program is its command, and the
three carry one `tx_id`. The loader lands each data burst as the next block of its queue; the execute
task takes a block at its first `wf.vlse` and returns it at `wf.qpop`, so the loader fills the next
block meanwhile (two blocks a queue). The store answers each output block with a `VecResp` whose `tag`
says which `P` it is (0 to `nit − 1`), then `X`.

**The loop outside the unit.** In a system, the `P` on `s_out0` goes to the systolic array, and its `S`
comes back on `s_in0`. The load program asks for the next `S` with its `wf.ld qS`; nothing in the unit
knows where it comes from. The harness feeds the `S` matrices from the closed-loop interpreter run
([Workload](workload.md#where-the-data-comes-from)).

## Errors

An error the execute task finds -- an unknown or out-of-range instruction, a pass that breaks a pass
rule, a program burst of the wrong length -- stops the job: its status (not `OK`) goes out on
`m_status`, the outputs pushed before go out, and the unit takes no more input until it is reset
([the unit's errors](../../guide/dsp/vecunit/interface.md#errors)). CG's programs come from the builder
and pass the assembler's checks, so a CG job's status is `OK`; a data burst of the wrong length is not
reported by the unit, and is the host's (here the harness's) to get right.
