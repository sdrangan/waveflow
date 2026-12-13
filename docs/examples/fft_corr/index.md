---
title: An FFT correlator from library FFTs
parent: Examples
nav_order: 14.5
example_dir: examples/fft_corr
summary: "The library FFT used as a block in your own design: a circular cross-correlation z = IFFT(FFT(x) conj(FFT(y))) at L = 1024, built from three SsrFft instances -- two identical forward FFTs and an inverse -- and three small stages of its own: rx splits a 256-bit input word into x and y, mult multiplies one spectrum by the other's conjugate at full precision and quantizes once, tx frames the answer. Command-response with command and data in-band; the FFTs frame by count, so rx sends tx one tag a frame beside the datapath; errors are fatal (n = 0, a burst that ends early). The two identical FFTs need nothing from the designer: the build gives the second its own copy of the generated functions, so each keeps its own state. Why the link's width sets the architecture -- three transforms against one 256-bit link -- with the one-FFT design for a 128-bit link as an exercise. Bit-exact end to end against the FFT's own model, close to the float correlation, each stage alone and the whole in pysim and at RTL."
---

# An FFT correlator from library FFTs

The circular cross-correlation of two frames `x`, `y` of `L = 1024` complex samples, by FFT:

$$
z = \mathrm{IFFT}\big(\mathrm{FFT}(x) \cdot \overline{\mathrm{FFT}(y)}\big), \qquad
z[k] = \sum_n x[n+k]\,\overline{y[n]} .
$$

A lagged copy, `y[n] = x[n - d]`, makes `|z|` peak at `k = -d`, index `L - d`. That is how a receiver
finds a known preamble's delay.

The example is about one thing: **using [Waveflow's FFT](../ssr_fft/index.md) as a block in a design of
your own.** Three `SsrFft` instances do the transforms, and three small stages written for the example
do the rest. Two of the FFTs are the same configuration, and you write nothing special for that.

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

## Learning Objectives

Only what this example adds to the [shared FFT](../os_filterbank/index.md) and
[the FFT itself](../ssr_fft/index.md):

1. **Count transforms against the link** to choose an architecture: how many FFTs a correlation needs at
   a given input width, and when a second one would idle.
2. Put **library `SsrFft`s in your own composite**: children, links at the FFT's edge widths, the
   inverse's formats.
3. **Scale a product into the next block's format** without wrapping: products at full precision, then
   one quantization with the binary point moved.
4. **Carry the command beside a datapath** that frames by count: a tag a frame, written after the frame so
   it can report the frame's error.
5. Write stages that **stream frames back to back**, because an idle cycle between frames costs a frame
   time in the FFT behind them.

## The tasks

| task | what it is | written by |
|---|---|---|
| `rx` | reads the command, splits each 256-bit word into an `x` word and a `y` word, writes a tag after each frame | this example (`src/corr_rx_task.h`) |
| `fft_x`, `fft_y` | forward `SsrFft(L=1024, reorder="pingpong")`, one configuration | the library |
| `mult` | `xhat * conj(yhat)`, four bins a word, scaled into the inverse's input format | this example (`src/conj_mult_task.h`) |
| `ifft` | `SsrFft(L=1024, inverse=True, reorder="pingpong")` | the library |
| `tx` | `Resp`, the frames of `z` in one burst, `Status`; stops after an error | this example (`src/corr_tx_task.h`) |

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

In Python the composite is its children and links (`examples/fft_corr/fft_corr.py`, `FftCorr`):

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

## The link sets the architecture

A correlation is three transforms of `L` samples, and one FFT takes `R = 4` samples a cycle (a 128-bit
word of `ap_fixed<16,2>`). How many FFTs to build depends on how fast the frames arrive:

| | input link | units | busy | a correlation every |
|---|---|---|---|---|
| **A** 2 FFT + 1 IFFT (this example) | 256-bit, `x` and `y` side by side | 3 | 100 / 100 / 100% | `L/R` = 256 cycles (within a command) |
| **B** 1 FFT + 1 IFFT (the exercise) | 128-bit, the `x` frame then the `y` frame | 2 | 100 / 50% | `2L/R` |
| **C** 2 shared runtime-direction units | 128-bit | 2 | 75 / 75% | `2L/R` |

The input here is 256 bits: each word carries four samples of `x` and the four of `y` at the same index.
Both forward FFTs and the inverse then work every cycle, and every unit is busy. Because the two branches
are the same FFT fed in lockstep, `xhat` and `yhat` arrive at `mult` aligned to the cycle, and depth 4 on
each is enough.

## Two identical FFTs

`fft_x` and `fft_y` are the same configuration. The generated C++ keeps an FFT's state (its ping-pong
buffers, its counters) in its functions. Two blocks calling the same functions would therefore share one
copy of that state. csynth accepts this without complaint, and the RTL then deadlocks. The build prevents
it: when a composite holds two blocks that would call the same stateful functions, it gives the second
its own copy (`_c1` in its names, [`waveflow/build/hls_copies.py`](../../guide/dsp/ssr_fft/build.md)).
You write nothing for this, and the generated top shows it:

```text
ssr_fft_L1024_16_2_18_2_block(x, xhat);       fft_x   (copy 0)
ssr_fft_L1024_16_2_18_2_c1_block(y, yhat);    fft_y   (copy 1: its own functions, its own state)
ssr_fft_L1024_16_2_18_2_inv_block(zhat, zo);  ifft    (another configuration)
```

Each FFT is **one call** in the top: a generated function holding its own channels and its 16 tasks
([Building the FFT](../../guide/dsp/ssr_fft/build.md)). The top itself has six entries: three tasks of the
example's own, three FFT calls.

## The command beside the datapath

The FFTs frame by count and carry nothing through them, so the command cannot ride along with the data.
`rx` sends `tx` **one tag a frame** on its own link: `Tag(tx_id, n, frame, err)`. It writes the tag
**after** the frame's last word, not before the first. A burst that ends early is found only mid-frame,
and the tag has to be able to say so. The tag still reaches `tx` long before that frame's `z`, which
arrives two FFT latencies later. The tag link forms no cycle, so a full one only slows `rx`; it cannot
deadlock.

Errors are fatal, as in [command-response](../../guide/systems/command_response.md):

- **`n = 0` (`BAD_N`).** A command with no frames has no data burst to send. `rx` sends a tag with the
  error, and `tx` answers `Resp(tx_id, 0)` alone, then the status. Both stop.
- **A burst that ends early (`TLAST_EARLY`).** The FFTs need whole frames, so `rx` fills the rest of the
  frame with zeros and tags it with the error. `tx` answers the frames received, the padded one last,
  closes `m_out` on it, and writes the status. Both stop, and `rx` takes nothing more from `s_in`.

## Streaming frames back to back

Each stage moves a word every cycle **across frame boundaries**, not just within a frame. An `SsrFft`
that sees even one idle cycle between two input frames starts the second frame later: no earlier than
`max(2L/R, L/R + gap)` after the first. A stage written as "one frame per firing" loses that cycle at
every frame and halves the correlator's rate.

The stages avoid it two ways. `rx` and `tx` run one flat loop over a command's `n * 256` words, with the
frame number derived from the count. `mult`, like the FFT's own tasks, runs free, a word whenever both
inputs have one, with no frame loop at all:

```cpp
while (1) {
#pragma HLS PIPELINE II=1
    if (!s_x.empty() && !s_y.empty()) {
        spec_c a[4], b[4];
        in_c z[4];
        EO::read(s_x, a);                     // the generated lane routines: never packed by hand
        EO::read(s_y, b);
        for (int q = 0; q < 4; ++q) {
            const prod_t rr = prod_t(a[q].real()) * prod_t(b[q].real());
            const prod_t ii = prod_t(a[q].imag()) * prod_t(b[q].imag());
            const prod_t ir = prod_t(a[q].imag()) * prod_t(b[q].real());
            const prod_t ri = prod_t(a[q].real()) * prod_t(b[q].imag());
            const sum_t re = sum_t(rr) + sum_t(ii);
            const sum_t im = sum_t(ir) - sum_t(ri);
            const out_t ore = re >> CORR_SH;
            const out_t oim = im >> CORR_SH;
            z[q] = in_c(in_t(ore), in_t(oim));
        }
        EZ::write(m_z, z);
    }
}
```

## The scale

A spectrum is `ap_fixed<27,13>`, and a product of two of them can be far outside the inverse's input,
`ap_fixed<16,2>` (range ±2). `mult` computes each product exactly (`ap_fixed<54,26>`) and each sum
exactly (`ap_fixed<55,27>`). It then quantizes **once**: it divides by `2^SH` (`SH = 9`), a move of the
binary point that costs no hardware, and truncates, **saturating** rather than wrapping. The library's
`ssr_cmul` cannot be used here: it rounds each partial product into its first operand's type, and a
product of two spectra wraps that.

`SH = 9` is chosen for inputs up to 0.25 a component. The largest product is then a few hundred, so it
lands under 1 with its step at `2^-5`. `z` is the correlation divided by `2^9`. Measured against
`np.fft.ifft(np.fft.fft(x) * np.conj(np.fft.fft(y)))` in floating point, a lagged copy is within 0.1% of
its peak and independent noise within 1% (`float_check`). The test scenario's loud command (inputs to
1.9) saturates the multiply on purpose: the answer is bit-exact with the golden, and the golden saturates
too.

## Running it

```bash
python -m pytest tests/examples/test_fft_corr.py -m "not xsi"     # pysim: each stage alone, then the whole
python -m examples.fft_corr.fft_corr_build --through compare     # codegen, csynth, RTL, compared to pysim
python -m pytest tests/examples/test_fft_corr.py -m xsi           # the RTL gates, four scenarios
```

The scenarios are `test` (a lagged copy, two noise pairs, the loud pair, a three-pair command), `long`
(twelve pairs in one command, then one), `early`
(a burst that ends mid-way through a command's second frame, with a command after it that must never be
answered), and `bad_n` (an `n = 0` between two good commands). The tests count the bursts on both
outputs, because a stage that hangs after an error looks like a run that ended.

### At RTL

Every scenario's recordings at RTL equal pysim's, word for word and TLAST for TLAST. Measured with Vitis
2025.1 on the xczu48dr at 250 MHz (4 ns):

| | |
|---|---|
| resources | 150 BRAM_18K, 224 DSP, 81,061 FF, 69,036 LUT (the three FFTs are nearly all of it) |
| timing | +0.02 ns slack at 4 ns |
| the top | 6 entries: `rx`, `mult`, `tx` and one call per FFT (each FFT 16 tasks inside its call); flattened, the same design is 51 tasks with identical resources, timing and cycle counts |
| first word in to first `z` out | ~2,050 cycles: about 8 frames, through two FFTs |
| a command of `n` frames | `(n + 1) * 256` cycles at the output |
| last status (`test`, `long`, `early`, `bad_n`) | cycle 4,614, 5,638, 3,078, 2,316 |

Within a command the frames stream: `long`'s twelve frames come out as 3,072 words on 3,072 consecutive
cycles. **Each command costs one frame more.** Its `CorrCmd` header takes one cycle of the input link,
so the FFTs see a one-cycle gap between two commands' data. An `SsrFft` that sees a gap between frames
starts the next frame no earlier than `max(2L/R, L/R + gap)` after the last, so that one cycle costs a
whole frame time. Long commands amortize it; a stream of one-frame commands runs at half rate. (Sending
the command on a stream of its own would remove it, at the price of a second input.)

The tag link is 8 deep. The chain holds about 8 frames, so 6 to 7 tags are in flight at full rate;
`long` shows 8 is enough. A depth of 16 times exactly the same and moves the FIFO into BRAM (+4
BRAM_18K).

Two timing fixes in `tx` were needed to close 4 ns: the end-of-burst decision is made at a frame's first
word and used at its last, and the frame's error is kept as one bit, so no iteration reads a tag,
compares it and drives TLAST or the next read from it ([*do not decide, compute and commit in one
iteration*](../../guide/vectorization/hls/loop_optimization.md)).

## Exercise: a 128-bit link

*Your input carries the `x` frame, then the `y` frame, 128 bits a cycle. Show that one forward FFT is
enough, draw the new task diagram, and say what `mult` must now store.*

The shape of the answer: the link delivers a pair every `2L/R` cycles, which is two forward transforms
in that time. One FFT does both, `x` then `y`, so a second would idle. The inverse runs half the time.
`mult` now has state: it holds the `x` spectrum (256 words of 216 bits) and reads it back in index order
while the `y` spectrum streams in. One buffer suffices, with no ping-pong, because `x`'s next frame
arrives only after `y`'s.

## Why not schedule two shared units

Two units whose direction changes per frame (design C) give the same rate as B, and add an arbiter, a
dispatcher, a feedback loop and credits. They cannot reach A's rate either, since that would take three
transforms per `L/R` cycles from two units. Sharing an FFT pays when the FFT is the scarce resource and
the work is uneven: that is [One FFT shared by every channel](../os_filterbank/index.md).

## Where next

- [One FFT shared by every channel](../os_filterbank/index.md): one FFT shared by several channels,
  forward and inverse, with an arbiter, tags and credits.
- [Waveflow's FFT, at full rate](../ssr_fft/index.md): the FFT itself, its stages and formats.
- [Building the FFT](../../guide/dsp/ssr_fft/build.md): its sources, in your own top.
