---
title: The matched filter's architecture
parent: A matched filter as a vector program
nav_order: 4
---

# Architecture

The matched filter is not a design of its own: it is [the vector unit](../../guide/dsp/vecunit/index.md)
built for it and three programs a frame. The **[block diagram](diagram.html)** is drawn from
`MfVecUnit` itself: double-click a block to look inside, hover for its resources.

## The unit

```mermaid
flowchart LR
  host(["host / harness"])
  subgraph vu["MfVecUnit"]
    direction LR
    load["load task"]
    exec["execute task"]
    store["store task"]
    load -- "qi0: X blocks" --> exec
    load -- "qi1: R blocks" --> exec
    exec -- "qo0: Y blocks" --> store
  end
  host -- "s_lprog, s_in0" --> load
  host -- "s_xprog" --> exec
  host -- "s_sprog" --> store
  store -- "s_out0" --> host
  exec -- "m_status" --> host
```

Three tasks run concurrently ([the guide's architecture](../../guide/dsp/vecunit/architecture.md#the-three-tasks)):
the **load** task lands the data in blocks on its input queues, the **execute** task runs the passes
over the vector registers, the **store** task sends each output block. They meet only at the queues,
which stall whichever side is ahead, so the loader fills the next chunk's blocks while the execute task
works on this one.

## The build

`mf_config` (`examples/vecunit_mf/mf_program.py`) configures the unit for the matched filter:

| parameter | value | meaning |
|---|---|---|
| groups | `X`, `R`, `Y` and a spare, one a bank (`NB = 4`) | the register groups' formats |
| queues | `X`, `R` in; `Y` out | one input queue an operand |
| `L` | 4 | lanes |
| `VLMAX`, `Kmax` | 64 | a chunk's rows |
| `Nmax` | 8 (`nrx_max`) | a block's columns |
| `rs_max` | 0 | no result shift, as it was calibrated |
| `word_bits` | 64 | the data ports' width |

It is the same RTL template as [CG](../vecunit_cg/index.md); only these parameters differ.

## The program

Per chunk the execute program reads `X` once into `v0` -- member 0 holds it, the other lanes are the
block's zero padding -- then runs one chained pass per column group: read `R`'s group into `v1`,
`v2 = conj(v0[member 0]) · v1`, and write `v2` straight to the output block (`mf_programs`):

```text
wf.setvl k
wf.vlse v0, qi0, 0, 1 ; wf.qpop qi0
for g:  wf.vlse.c v1, qi1, g, G ; wf.vmulc.vb.c v2, v0, v1 ; wf.vsse qo0, v2, g, G
wf.qpop qi1 ; wf.qpush qo0
```

That is `5 + 3·ceil(nrx / L)` instructions a chunk (`instructions_per_chunk`), 11 at eight antennas on
four lanes, against `VL · ceil(nrx / L)` = 128 elements: at `VLMAX` 64 the instruction words are a few
percent of the chunk (`test_instruction_count_and_assembly`). The load program alternates `wf.ld` of
`X` and of `R` per chunk; the store program is one `wf.st` per chunk, tagged with the chunk's index.
The ISA is in [the guide](../../guide/dsp/vecunit/isa.md).
