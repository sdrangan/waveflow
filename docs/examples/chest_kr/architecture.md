---
title: Architecture
parent: A channel estimator for 5G NR uplink
nav_order: 4
summary: "The architecture as first proposed -- a dozen-line sketch of the whole receiver path (the RF converter, cyclic-prefix removal, the SSR FFT, least squares, the interpolator, the equalizer, host queues), drawn -- then the rate check that sets the FIR's size (260 complex MACs a subcarrier, a slot of 124,996 cycles: about 7 a cycle, so P = 8), and the design as built: the estimator alone, two kernels, rx and fir, with what changed from the sketch and why."
---

# Architecture

## The sketch

Before any code, the first answer's architecture as a sketch,
[`chest_sketch.yaml`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest_sketch.yaml):
the whole receiver path in one device. Each block says what it is -- the RF converter, a library block
(`SsrFft`), a kernel of the design's own, a host view -- and the links say what crosses them.

```yaml
title: DMRS channel estimator (Gaussian kernel regression)
dut:
  devices:
    chest:
      blocks:
        rfdc: Rfdc
        cp_strip: {kind: kernel, note: remove the cyclic prefix; frame 4096 samples a symbol}
        fft: {lib: SsrFft, L: 4096}
        dmrs_ls: {kind: kernel, note: "pick the DMRS REs, multiply by conj(X); pass the data REs"}
        kr_interp: {kind: kernel, note: "Gaussian kernel regression as a polyphase FIR: taps precomputed by the host"}
        eq: {kind: kernel, note: equalizer (the block_eq example's pattern)}
        taps: {kind: host_view, note: "QueueIn: normalized weight tables per DMRS configuration and sigma"}
        regs: {kind: host_view, note: "RegBank: the config id and sigma set"}
        q: {kind: host_view, note: QueueOut of equalized symbols}
  ...
```

**[The sketch, drawn](sketch.html)** (double-click `dut`, then `chest`, to open the device). Redraw it with
`waveflow diagram examples/chest_kr/chest_sketch.yaml --no-price`; the page here is drawn by the gallery
(`docs/examples/diagrams.yaml`).

## The rate check

Arithmetic on the brief's numbers, before any code:

- **The input.** A symbol is 8,919 cycles at 250 MHz (35.7 us). The FFTs deliver its 3,276 subcarriers
  for the 4 antennas, a word (a subcarrier, the 4 antennas) a cycle: 37% of the symbol time. A slot is 14
  symbols, 124,996 cycles.
- **The FIR.** Each subcarrier takes 65 taps on each of 4 antennas: 260 complex multiply-accumulates, and
  851,760 a slot (one DMRS symbol). Within the one-slot latency that is **6.8 a cycle**. With P complex MACs
  a cycle the FIR takes `ceil(260 / P)` cycles a subcarrier: P = 8 gives 33, 108,108 a slot, under the
  slot; P = 6 gives 44, 144,144, over it.
- **The price of the latency.** The equalizer cannot start a slot before its estimate is out, so it holds
  the data that arrives first: at one slot of latency, a slot of data (5.9 Mbit). One symbol of latency
  would need about 96 MACs a cycle (about 380 DSPs).
- **The resources, estimated.** A complex MAC takes 3 to 4 DSPs: 24 to 32 for P = 8. The table, 8,450
  complex weights of 36 bits, is 304 kbit (9 BRAM_36K).

[pysim](pysim.md) checks the throughput with a sweep over P; [RTL](rtl.md) measured 32 DSPs for the FIR
(4 a complex MAC) and found a buffer the estimate missed.

## The built design

**[The built design, drawn from its Python](diagram.html)** (`examples.chest_kr.chest:ChestEst`; double-click
`chest_est` to see `rx` and `fir`). What was built is the estimator, not the whole receiver path:

| in the sketch | as built | why |
|---|---|---|
| `dmrs_ls` | `rx` (`DmrsLs`) | as sketched: LS on the DMRS symbol's pilots, the data symbols passed on |
| `kr_interp` | `fir` (`WienerFir`) | the golden changed the algorithm: a profile-aware Wiener table, complex taps, the same FIR |
| `taps` | `s_table`, a stream | one table per user, headed by `TableHdr(user)`; a host queue in a device |
| `regs` | dropped | nothing to configure: the table carries the user, the command names the slot's user |
| -- | `s_sign`, a stream | the pilots' signs, a burst a slot; in a receiver, a Gold-sequence generator |
| -- | `m_status` | command-response: a `Status` a slot ([Interfaces](interfaces.md)) |
| `rfdc`, `cp_strip`, `fft` | not built | outside the question: the estimator starts at the FFTs' output |
| `eq`, `q` | not built | the next block: `rx` passes the data symbols out on `m_d` |

`waveflow diagram <target> --against <sketch>` colours what a build adds, drops or renames, but it
compares at the top level: a built composite kernel against a sketch of a whole system matches nothing,
so the table above is written by hand. Comparing against one device of a sketch is an extension
`waveflow diagram` does not have yet.
