# Plan: the ring at every bus width, the crossbar by width and port count, and a port per bank

**Status: READY for the lab machine, 2026-11-28, after `plans/aoa_devices_rtl.md`** (or between its
parts, if a part is blocked). Written in the cloud planning session for the emitter example's design
space at 32 antennas (`examples/aoa_detect/dse/wide.py`, `docs/examples/aoa_detect/dse.md`). There a
sample word is 1,024 bits, so the ring is 1, 2, 4 or 8 banks of 1,024, 512, 256 or 128 bits, on a bus of
that width, behind one adaptor front or with a crossbar port per bank. pysim times all of it, but
three things in it are **extrapolated** and this plan measures them:

1. the BRAM window's timing at 256 and 1,024 bits (pysim uses the 512-bit record:
   `examples/aoa_detect/ring.py`, `ProxyTimedWindow`);
2. the crossbar's cost and timing by width and port count (the study's cost axis scales the 4-master,
   1-slave points of `plans/bram_fullrate_port.md` linearly: `dse/wide.py`, `resources`), and its
   latency settings above 128 bits (`XBAR_SETTINGS`, measured with 128-bit readers);
3. whether a 1,024-bit crossbar and window close at 4 ns. The measured slack, +1.08 ns at 128 bits and
   +0.52 at 512, extrapolates to about -0.2 ns at 1,024; the study marks those designs `risky`.

And one device shape the generator does not build: **the ring's banks on crossbar ports of their own**
(`front="per_bank"` in pysim; recorded as not built in `plans/stream_width_and_views.md`, Stage 2, and
in `plans/aoa_capture_rtl.md`'s Record).

**For the agent picking this up:** the same rules as `plans/bram_window_port_b.md`: a new branch from
`origin/main`, commit and push after each stage, no merge or PR unless asked, the venv, the tool version
(2025.1) next to every number, at most two hypotheses before stopping, never loosen a tolerance. Do not
stop between parts: record a decision only the user can make, and go on.

## Part 1: the window at 256 and 1,024 bits

The calibration fixtures of `plans/bram_fullrate_port.md` (`waveflow/calib/fixtures/bram_window.py`,
`bram_window_contention.py`) at **256 and 1,024 bits**, leaf `mm_bram_port_pipe`:

- the timing record (read, write, turnaround), filed beside the 128- and 512-bit ones;
- the one-reader trace's crossbar settings at 512 and 1,024 bits (`crossbar_latency`), filed or stated;
- timing closure at 4 ns, the window alone and behind a 4-master crossbar (the rings of that plan):
  WNS, WHS, LUT, FF, BRAM. If 1,024 bits does not close, record by how much and what the worst path is.

Then remove the proxy: `ring_memories` uses the recorded window at every width that has a record.

## Part 2: the crossbar by width and port count

AMD's `axi_crossbar` as `AxiXbarConfig.from_crossbar` generates it (SAMD), out of context at 4 ns
(`examples/xbar_profile`, `synth_axi_xbar`):

- widths 128, 256, 512 and 1,024;
- masters 2, 3, 4, 6;
- slaves 1, 2, 3, 5, 9 (the ring's banks plus the header memory, per bank or shared).

A grid of at most 80 points; if that is too long, a subset that fixes the shape: all widths at
(4 masters, 1 slave) and (4, 5); all slave counts at 512 bits and 4 masters; all master counts at 512
and 1 slave. For each point: LUT, FF, WNS. **Fit** a model of LUT and FF in width, masters and slaves,
replacing the study's linear estimate (`resources`), and the largest width that closes at each port
count. File it where the platform keeps resource models (`models/` or `modules/`, as
`plans/system_resources.md` does for vendor IP).

## Part 3: a port per bank

The device shape pysim calls `front="per_bank"`: the ring's bank windows each the only view of a slave
adaptor of its own, each on its own crossbar port, the header memory and the register bank behind a
further one. `build_mm_device` today puts every view of a device in one adaptor.

- **The extension**, following the rules of `AGENTS.md` (propose, then build in this repository): a
  device may hold several slave adaptors, each with its views. How a device declares which views share
  an adaptor is yours to choose (an `adaptor=` group on a view, say); say why. `system_top` gives each
  adaptor its crossbar port and address range.
- **The gates:**
  - every existing system top byte-identical;
  - the wide-ring test device of `plans/stream_width_and_views.md` with its banks on their own ports: at
    RTL, two readers of different banks finish together (the shared front's 2,430 / 2,449 cycles become
    about 1,233 each) and pysim's `per_bank` front agrees;
  - the read-back bit-exact.

## Part 4: the record and the docs

- `docs/guide/interface/axi_mm/` (the slave pages): several adaptors in one device.
- `docs/examples/aoa_detect/dse.md`: the 32-antenna study's extrapolations replaced, or what changed.
- A *Record* section at the end of this file: every number with its tool version.

## Read first

- `examples/aoa_detect/dse/wide.py`, `examples/aoa_detect/ring.py`, `docs/examples/aoa_detect/dse.md`
- `plans/bram_fullrate_port.md` (its Record: the window and crossbar measurements),
  `plans/stream_width_and_views.md` (the views placed by size, the wide-ring device),
  `plans/aoa_capture_rtl.md` (its Record: the shared front measured)
- `waveflow/calib/fixtures/bram_window*.py`, `examples/xbar_profile/`, `plans/system_resources.md`
- `waveflow/build/system_top.py`, `waveflow/hw/mm_adaptor.py`, the `build_mm_device` helper
