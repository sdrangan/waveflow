---
title: The correlator's architecture
parent: An FFT correlator from library FFTs
nav_order: 1
---

# The architecture

Six tasks: three library FFTs and three stages of the example's own. The command and the data arrive
on one input stream; the answer leaves on two.

```mermaid
flowchart LR
  src(["source"])
  out(["sink"])
  st(["sink"])
  subgraph corr["fft_corr"]
    direction LR
    rx["rx"]
    fx["fft_x: SsrFft"]
    fy["fft_y: SsrFft"]
    mult["mult"]
    ifft["ifft: SsrFft(inverse)"]
    tx["tx"]
    rx -- "x (128)" --> fx
    rx -- "y (128)" --> fy
    fx -- "xhat (216)" --> mult
    fy -- "yhat (216)" --> mult
    mult -- "zhat (128)" --> ifft
    ifft -- "zo (216)" --> tx
    rx -. "tag (64), one a frame" .-> tx
  end
  src -- "s_in (256): CorrCmd, x|y" --> rx
  tx -- "m_out (216): Resp, z" --> out
  tx -- "m_status (32): Status" --> st
```

## The tasks

| task | what it is | written by |
|---|---|---|
| `rx` | reads the command, splits each 256-bit word into an `x` word and a `y` word, writes a tag after each frame | this example (`src/corr_rx_task.h`) |
| `fft_x`, `fft_y` | forward `SsrFft(L=1024, reorder="pingpong")`, one configuration | the library |
| `mult` | `xhat * conj(yhat)`, four bins a word, scaled into the inverse's input format ([The multiply](mult.md)) | this example (`src/conj_mult_task.h`) |
| `ifft` | `SsrFft(L=1024, inverse=True, reorder="pingpong")` | the library |
| `tx` | `Resp`, the frames of `z` in one burst, `Status`; stops after an error | this example (`src/corr_tx_task.h`) |

## The channels

| channel | from -> to | carries | width (bits) | depth |
|---|---|---|---|---|
| `s_in` | boundary -> `rx` | `CorrCmd(tx_id, n)`, then one burst of `n * 256` words: 4 samples of `x`, then the 4 of `y` at the same index | 256 | -- |
| `x`, `y` | `rx` -> `fft_x`, `fft_y` | 4 samples, `ap_fixed<16,2>` | 128 | 4 |
| `xhat`, `yhat` | `fft_x`, `fft_y` -> `mult` | 4 bins, `ap_fixed<27,13>` | 216 | 4 |
| `zhat` | `mult` -> `ifft` | 4 bins, `ap_fixed<16,2>` | 128 | 4 |
| `zo` | `ifft` -> `tx` | 4 samples of `z`, `ap_fixed<27,3>` | 216 | 4 |
| `tag` | `rx` -> `tx` | `Tag(tx_id, n, frame, err)`, one a frame | 64 | 8 |
| `m_out` | `tx` -> boundary | `Resp(tx_id, n)`, then one burst of `n * 256` words of `z` | 216 | -- |
| `m_status` | `tx` -> boundary | `Status(tx_id, status)`, one a command | 32 | -- |

The input word is 256 bits so that it carries four samples of `x` **and** the four of `y` at the same
index: both forward FFTs then take a word every cycle, and so does the inverse. Because the two forward
FFTs are one configuration fed in lockstep, `xhat` and `yhat` reach `mult` aligned to the cycle, and a
depth of 4 on each is enough. The `tag` link's depth is measured in [Timing](timing.md).

## The composite in Python

The composite is its children and links (`examples/fft_corr/fft_corr.py`, `FftCorr`):

<!-- snippet: skip -->
```python
fft = dict(sim=self.sim, clk=self.clk, L=L, reorder="pingpong", pysim=self.fft_pysim)
self.rx = CorrRx(name=f"{n}_rx", sim=self.sim, clk=self.clk)
self.fft_x = SsrFft(name=f"{n}_fft_x", **fft)
self.fft_y = SsrFft(name=f"{n}_fft_y", **fft)          # the same configuration: nothing more to say
self.mult = ConjMult(name=f"{n}_mult", sim=self.sim, clk=self.clk)
self.ifft = SsrFft(name=f"{n}_ifft", inverse=True, **fft)
self.tx = CorrTx(name=f"{n}_tx", sim=self.sim, clk=self.clk)
...
link("x", self.rx.m_x, self.fft_x.s_in, E_IN.bitwidth)          # StreamIF at DEPTH["x"], bound, add_if
link("xhat", self.fft_x.m_out, self.mult.s_x, E_SPEC.bitwidth)
link("tag", self.rx.m_tag, self.tx.s_tag, W_TAG, framed=True)
```

`pysim="flat"` models each FFT as one process (fast); `"tasks"` models every one of its tasks.

## Two identical FFTs

`fft_x` and `fft_y` are the same configuration. The generated C++ keeps an FFT's state (its ping-pong
buffers, its counters) in its functions, so two blocks calling the same functions would share one copy of
that state. csynth accepts this without complaint, and the RTL then deadlocks. The build prevents it:
when a composite holds two blocks that would call the same stateful functions, it gives the second its
own copy (`_c1` in its names, [Building the FFT](../../guide/dsp/ssr_fft/build.md)). You write nothing for
this, and the generated top shows it:

```text
ssr_fft_L1024_16_2_18_2_block(x, xhat);       fft_x   (copy 0)
ssr_fft_L1024_16_2_18_2_c1_block(y, yhat);    fft_y   (copy 1: its own functions, its own state)
ssr_fft_L1024_16_2_18_2_inv_block(zhat, zo);  ifft    (another configuration)
```

Each FFT is **one call** in the top: a generated function holding its own channels and its 16 tasks. The
top itself has six entries: three tasks of the example's own and three FFT calls.

## The command beside the datapath

The FFTs frame by count and carry nothing through them, so the command cannot ride along with the data.
`rx` sends `tx` **one tag a frame** on its own link: `Tag(tx_id, n, frame, err)`. It writes the tag
**after** the frame's last word, not before the first: a burst that ends early is found only mid-frame,
and the tag has to be able to say so. The tag still reaches `tx` long before that frame's `z`, which
comes out two FFT latencies later. The tag link forms no cycle, so a full one only slows `rx`; it cannot
deadlock.

Errors are fatal, as in [command-response](../../guide/systems/command_response.md):

- **`n = 0` (`BAD_N`).** A command with no frames has no data burst to send. `rx` sends a tag with the
  error, and `tx` answers `Resp(tx_id, 0)` alone, then the status. Both stop.
- **A burst that ends early (`TLAST_EARLY`).** The FFTs need whole frames, so `rx` fills the rest of the
  frame with zeros and tags it with the error. `tx` answers the frames received, the padded one last,
  closes `m_out` on it, and writes the status. Both stop, and `rx` takes nothing more from `s_in`.

## Exercise: a 128-bit link

*Your input carries the `x` frame, then the `y` frame, 128 bits a cycle. Show that one forward FFT is
enough, draw the new task diagram, and say what `mult` must now store.*

The shape of the answer: the link delivers a pair every `2L/R` cycles, which is two forward transforms
in that time. One FFT does both, `x` then `y`, so a second would idle. `mult` now has state: it holds the
`x` spectrum (256 words of 216 bits) and reads it back in index order while the `y` spectrum streams in.
