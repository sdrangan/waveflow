---
title: The sounder at RTL
parent: A channel sounder in a ray-traced street
nav_order: 7
---

# RTL

The sounder has no RTL run of its own yet. Its design is the two library shot buffers, and each is
gated at RTL alone, in its own example, with Vitis HLS and Vivado 2025.1:

- [`rf_shot_tx`](../rf_shot_tx/index.md): the transmit buffer, its load, response and playout;
- [`rf_shot_rx`](../rf_shot_rx/index.md): the receive buffer, its capture and windows.

`RtChannel` is the air, not hardware, so it never goes to RTL. A system run would lower `RtSounderTB`
to an XSI harness with the channel's output replayed as a bundle on the ADC edge, the two buffers' RTL
between the host and the converter models, and the windows compared with pysim's word for word. That run
is planned for the lab machine and is not done.
