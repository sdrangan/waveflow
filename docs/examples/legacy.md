---
title: Legacy examples
parent: Examples
nav_order: 40
has_children: true
summary: "Older examples, kept for the designs and courses that still use them: two host-activated kernels (a control-driven kernel the host launches with ap_start, verified by a sequential C++ testbench in Vitis C-simulation and C/RTL co-simulation -- the Legacy flows of the guide), the first vectorization example, the first RF loopback and an unfinished MU-MIMO study. New designs start from the showcase and the reference examples."
---

# Legacy examples

Older examples, kept for the designs and courses that still use them. New designs start from the
[showcase](index.md) and the [reference examples](../refexamples/index.md); the one host-launched
example kept as a reference is [the streaming polynomial](stream_inband/index.md).

Two are the worked material of the **sequential (host-activated) flow**, now under
[Legacy flows](../guide/legacy/index.md) in the guide: one control-driven kernel -- `ap_ctrl_hs` and an
`s_axilite` register map -- that a host launches and waits on, verified by a sequential C++ testbench
([`SeqTB`](../guide/comp_codegen/testbench.md)) in Vitis C-simulation and C/RTL co-simulation.

- [Register mapped simple function](regmap/index.md) -- a host-launched kernel over an AXI-Lite register
  map: the launch protocol, a sequential testbench, csim and cosim.
- [Histogram with shared memory](shared_mem/index.md) -- a host-launched histogram that reads and writes
  several buffers in memory over one `m_axi` master.

The others came before the system flow:

- [Basic vector arithmetic](basic_vec/index.md) -- schemas and vectorized goldens, no module.
- [RF loopback](rf_loopback/index.md) -- the first design on the RF converter; the RF shot buffers
  replace it.
- [MU-MIMO whitening with CG](mimo_cg/index.md) -- an unfinished study, measured with Vitis 2024.1.
