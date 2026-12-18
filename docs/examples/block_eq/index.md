---
title: Block equalizer
parent: Reference examples
nav_order: 3
has_children: true
example_dir: examples/block_eq
summary: "A composite kernel: a stream-only pipeline of free-running modules. One input stream carries, per command, the channel estimates and the received symbols; StreamBroadcast gives a copy to each of two stages -- gain computes the MMSE equalizer g = conj(h)/(|h|^2+N) once a row (a division), apply multiplies every symbol by its row's g -- and gain passes g to apply on an internal framed stream. Each stage keeps consuming its own copy (the broadcast's rule, or the RTL hangs), errors are fatal (a zero noise, a burst that ends early), and the arithmetic is float32 in a fixed operation order, bit-exact with signed zeros. Each stage is verified alone in its own harness, then the composite, in pysim and at RTL, with one templated HLS body serving a stage in both places."
---

# Block equalizer

## Learning objectives

1. **Split a kernel into stages where its rate changes** and wire them as a composite: children, internal
   framed links with depths sized against what can pile up, a boundary ([the stages](stages.md);
   `test_the_composite_matches_the_golden`).
2. **Feed two stages from one input with `StreamBroadcast`**, each stage keeping consuming its own copy so
   the broadcast's lockstep cannot deadlock
   ([one input, two consumers](stages.md#one-input-two-consumers-the-broadcast);
   `test_rtl_recordings_match_pysim`).
3. **Carry the command and its errors between stages** so the last stage answers, errors fatal
   ([the protocol](protocol.md); `test_errors_are_fatal_and_nothing_follows`).
4. **Verify each stage alone in its harness, then the composite**, with one HLS body a stage, templated on
   its port types ([the HLS bodies](hls.md), [the system flow](system_flow.md);
   `test_gain_alone_matches_the_golden`, `test_apply_alone_matches_the_golden`).

## What it shows

A receiver's MMSE equalizer, $g_i = \overline{h_i} / (|h_i|^2 + N_i)$ a row and $z_{i,j} = g_i r_{i,j}$ a
symbol, as a pipeline of two free-running stages behind a
[`StreamBroadcast`](../../guide/streams/broadcast.md): a division once a row and a multiply once a symbol
run at different rates, so they are two stages; one input carries what both need, so each gets a copy;
`gain` hands `g` to `apply` on a link between them. [Block diagram](diagram.html).

```mermaid
flowchart LR
  src(["source"])
  sink_out(["sink"])
  sink_st(["sink"])
  subgraph beq["block_eq"]
    direction LR
    bc["StreamBroadcast(2)"]
    gain["gain"]
    apply["apply"]
    bc --> gain
    bc --> apply
    gain -- "g" --> apply
  end
  src -- "s_in" --> bc
  apply -- "m_out" --> sink_out
  apply -- "m_status" --> sink_st
```

## The files

| file | what to copy from it |
|---|---|
| `examples/block_eq/block_eq.py` | the schemas (`CmdHdr`, `GainHdr` between the stages, `Resp`, `Status`); the float32 golden in a fixed operation order; `Gain`, `Apply` and the composite `BlockEq` (children, `StreamBroadcast(2)`, internal links and their depths) |
| `examples/block_eq/src/eq_gain_task.h`, `eq_apply_task.h` | each stage's HLS body, templated on its port types so it runs alone and inside the composite |
| `examples/block_eq/block_eq_build.py` | four systems on one DAG: the composite, `gain_`, `apply_`, `early_` |
| `tests/examples/test_block_eq.py` | the gates: each stage alone, the composite, the error cases, every recorded burst at RTL |

## The trap

**A stage that waits on a sibling with its own broadcast copy unread deadlocks the RTL.** The broadcast
moves both outputs in lockstep, so a full copy stalls both: if `apply` waited for `g` before discarding
its copy of the estimates, `gain` would never get the rest of the estimates and `g` would never come. In
pysim a framed transfer moves a whole burst, so the violation does not hang; it shows only at RTL, as a
hang or a run that ends early and looks like success. The gates compare every recorded burst at RTL
(`test_rtl_recordings_match_pysim`). Link depths do not fix it; the keep-consuming order does
([link depths](stages.md#link-depths)).

## Checked by

- pysim: `test_the_golden_reproduces_the_worked_examples_bit_for_bit`, `test_the_composite_matches_the_golden`
  (`test` and `early`), `test_errors_are_fatal_and_nothing_follows`, `test_gain_alone_matches_the_golden`,
  `test_apply_alone_matches_the_golden`.
- RTL (`-m xsi`): `test_rtl_recordings_match_pysim`, for the composite, each stage alone and the early
  TLAST.
- Vitis HLS and Vivado 2025.1, `xc7z020-clg484-1` at 10 ns.

## The pages

| page | answers |
|---|---|
| [What an equalizer does](theory.md) | the channel, the equalizer, the MMSE gain, one worked number |
| [The protocol](protocol.md) | one input, three bursts a command; the two outputs; fatal errors |
| [The golden](golden.md) | the schemas, the float32 operation order, the worked examples, the scenarios |
| [The stages](stages.md) | why two, the broadcast and its rule, `gain` and `apply` in Python, the composite and its link depths |
| [The HLS bodies](hls.md) | each stage's body loop by loop; one body, two placements |
| [The system flow](system_flow.md) | four systems on one DAG; the gates |

## Run it

```bash
python -m examples.block_eq.block_eq_build --through pysim          # pysim only
python -m examples.block_eq.block_eq_build                          # the composite through compare
python -m examples.block_eq.block_eq_build --through gain_compare   # gain alone, at RTL
python -m examples.block_eq.block_eq_build --through apply_compare  # apply alone, at RTL
python -m examples.block_eq.block_eq_build --through early_compare  # the fatal early TLAST, at RTL
```
