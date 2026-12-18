---
title: The matched filter's interfaces
parent: A matched filter as a vector program
nav_order: 5
---

# Interfaces

The unit's interfaces are the vector unit's, unchanged; the matched filter decides only what goes on
them. The full protocol, with the word formats, is
[the vector unit's interface](../../guide/dsp/vecunit/interface.md).

## The streams

| stream | direction | words | carries, for a frame |
|---|---|---|---|
| `s_lprog` | in | 64-bit | the load program: `wf.ld` of `X` and of `R`, alternating, a pair a chunk |
| `s_xprog` | in | 64-bit | the execute program: `5 + 3·ceil(nrx / L)` instructions a chunk |
| `s_sprog` | in | 64-bit | the store program: one `wf.st` a chunk |
| `s_in0` | in | 64-bit (or 128) | per chunk, `X`'s block then `R`'s, one burst each |
| `s_out0` | out | 64-bit (or 128) | per chunk, a `VecResp` burst then `Y`'s block |
| `m_status` | out | 64-bit | one `VecStatus(tx_id, status)` a frame |

## The protocol

A frame is one job, with one `tx_id`: the three programs, one burst each, then the data. Nothing has to
be sent in step: each task takes its next program when it finishes the last, so a host may send the
next frame's programs and data at once, and the tasks overlap frames.

## Errors

The unit's own ([the interface's errors](../../guide/dsp/vecunit/interface.md#errors)): an error the
execute task finds stops the job, its status (not `OK`) goes out on `m_status`, and the unit takes no
more input until it is reset. The matched filter adds none of its own. Its programs pass
`waveflow.vecunit.asm.check` before they are sent (`test_instruction_count_and_assembly` assembles
them), and its data bursts are made by `job_bursts` from the same programs, so each is the length its
`wf.ld` names. A burst of the wrong length is the one error the unit does not report: it is the host's
to get right.
