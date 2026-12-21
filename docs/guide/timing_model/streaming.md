---
title: Pipelined bodies
parent: Timing Models
nav_order: 4
audience: python
snippets: run
api: [TimedPhase.pipeline, PipelineResult, StreamIFSlave.get_array, StreamIFMaster.write_array, LoadRequest, StoreRequest]
summary: "A pipelined body -- the loop that reads a word, computes, writes a word -- overlaps its input and output: the first output comes a latency after the first input, and later outputs are paced by the slower of input arrival and the loop's rate. Declared as two spans, latency (input first -> output first) and fill_time (output first -> output last), and run with `phase.pipeline(compute, load=ep.get_array(T, n), store=ep.write_array(T, n), **features)`, which waits exactly that race from real events and returns what it did. Run on a small module: 8 words, latency 5, fill 7."
---

# Pipelined bodies

A **pipelined** body does not wait for its whole input: the loop reads a word, computes, writes a word,
so the output starts while the input is still arriving.  That overlap is what makes it the harder shape
to time -- and what `phase.pipeline` does for you.

## The race

Let `L` be the loop's pipeline depth (its **latency**), `II` its initiation interval, and `m` the words.
Output word `k` cannot leave before input word `k` arrived and went through the pipeline, nor sooner
than `II` after the output before it:

```
t_out[k]    = max( t_in[k] + L ,  t_out[k-1] + II )

t_out_first = t_in_first + L
t_out_last  = max( t_in_last + L ,  t_out_first + II·(m − 1) )
                  └ input-limited ┘  └──── compute-limited ────┘
```

The output is paced by whichever is slower.  Collapsed to the first and last words -- the only two
events a [loosely-timed](./models.md) transfer has -- that is two spans:

- **`latency`**: from the input's **first** beat to the output's **first** beat (`L`);
- **`fill_time`**: from the output's **first** beat to its **last** (`II·(m − 1)`, the
  [loop model](./loops.md)'s second term),

and a tail no span has to state: the last output word cannot leave before the last input word plus `L`.

## The pattern

Declare the two spans, and in the body hand the phase the compute, what to load and where to store:

```python
from dataclasses import dataclass, field

import numpy as np

from waveflow.hw.clock import Clock
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.interface import StreamIF, StreamIFMaster, StreamIFSlave
from waveflow.hw.timed_phase import TimedPhase
from waveflow.simulation.simulation import Simulation

N = 8


@dataclass
class Double(FreeRunMod):
    clk: Clock = field(default_factory=lambda: Clock(freq=1.0))   # 1 Hz: times read as cycles

    def __post_init__(self):
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=64)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=64)
        for ep in (self.s_in, self.m_out):
            self.add_endpoint(ep)
        self.loop_phase = TimedPhase(
            "loop", spans={"latency": (self.s_in.first, self.m_out.first),
                           "fill_time": (self.m_out.first, self.m_out.last)},
            features=("nwords",),
            seed={"latency": {"intercept": 5.0, "nwords": 0.0},           # L = 5
                  "fill_time": {"intercept": -1.0, "nwords": 1.0}})       # II·(m − 1), II = 1
        self.add_timing_phase(self.loop_phase)
        self.results = []

    def run_iter(self):
        r = yield from self.loop_phase.pipeline(lambda w: w * 2,
                                                load=self.s_in.get(nwords_max=N),
                                                store=self.m_out.write(), nwords=N)
        self.results.append(r)
```

- **`load=` and `store=` are the same reads and writes a sequential body makes, deferred**: one
  vocabulary for both.  `x = yield from s_in.get_array(T, n)` reads now; `load=s_in.get_array(T, n)`
  hands the same read to `pipeline`, which drives its two halves itself and gives the compute that
  `DataArray` -- shorter if the burst ended early.  Likewise `get_schema(T)`, and `get(nwords_max=N)`
  for raw words, as here.  A write given its data runs now (`yield from m_out.write_array(T, n, y)`);
  given none it is deferred: `store=m_out.write_array(T, n)` (the compute's `DataArray` of `T`, at
  most `n` elements, checked), `write_schema(T)` (one `T`), `write()` (raw words, as here).
- **The compute is a pure function** from what the load returns to what the store writes.
- **The call is checked against the declaration**: the load must be on the endpoint whose `first`
  starts `latency`, the store on the one that ends it and carries `fill_time`.
- **`pipeline` is a `yield from`**: a sequence of waits, not one event.

## Running it

```python
def run(bursts):
    sim = Simulation()
    env = sim.env
    dut = Double(name="dbl", sim=sim)
    drv = StreamIFMaster(name="drv", sim=sim, bitwidth=64)
    snk = StreamIFSlave(name="snk", sim=sim, bitwidth=64, queue_size=64)
    for name, master, slave in (("a", drv, dut.s_in), ("b", dut.m_out, snk)):
        link = StreamIF(name=name, sim=sim, bitwidth=64, clk=Clock(freq=1.0), depth=16)
        link.bind("master", master)
        link.bind("slave", slave)
    out = []

    def driver():
        for b in bursts:
            yield from drv.write(np.asarray(b, dtype=np.uint64))

    def sink():
        for _ in bursts:
            w = yield from snk.get()
            out.append((env.now, [int(v) for v in w]))

    env.process(driver())
    env.process(sink())
    env.process(dut._run_iter_forever())
    env.run(until=200)
    return dut, out


dut, out = run([list(range(8))])
print(out)
r = dut.results[0]
print(r.load.first, r.load.last, r.store.first, r.store.last)
for rec in dut.loop_phase.records:
    print(rec.span, rec.predicted, rec.actual)
```

```text
[(13.0, [0, 2, 4, 6, 8, 10, 12, 14])]
1.0 8.0 6.0 13.0
latency 5.0 5.0
fill_time 7.0 7.0
```

The input's beats run 1 .. 8 and the output's 6 .. 13: the results start `latency = 5` after the first
input word, **while the input is still arriving** -- overlap, not a sequence -- and fill in
`II·(m − 1) = 7`.

## What `pipeline` does

Every wait is a real event plus a prediction; nothing is computed backwards from a later time:

```
L.first            the words are in hand; y = fn(words)
L.first + latency  the store begins -- its first beat lands there (S.first)
L.last             the load ends when its last word was read: delivered, and a word a cycle after
                   the first, so a burst that waited in the buffer is still read at the loop's rate
max(S.first + fill_time, L.last + latency)
                   the fill, and the tail
S.last             the store is delivered, waiting for room if the reader is behind
```

That is the race above, from events: the first output is input-limited, the last the later of the
input-limited and compute-limited bounds.  Because the store holds its wire from `S.first` to `S.last`,
a shared bus is held when it is really used.

## What it returns

`pipeline` returns a `PipelineResult`: `r.y` is the compute's result (what was written), and `r.load`
and `r.store` are the two transfers -- how many words arrived, when, and whether the other side held
them up.  A body that decides from its input reads the result or `r.load`, so the compute stays a pure function.
Poly halts when a sample burst ends early, at TLAST -- its compute received fewer samples, so it
returned fewer results:

<!-- snippet: skip -->
```python
load = self.s_in.get_array(Float32, cmd_hdr.nsamp)
store = self.m_out.write_array(Float32, cmd_hdr.nsamp)
r = yield from self.samp_phase.pipeline(compute, load=load, store=store, nwords=load.nwords())
if len(r.y.val) < cmd_hdr.nsamp:    # TLAST came early: halt, read nothing more
    ...
```

Such an occurrence is marked **short** on its records -- the features describe the request, not what
moved -- and a [calibration](./fit.md) leaves it out. Its fill is not the fitted one either: that was
priced on the words asked for, so a short occurrence's store takes its own words, a word a cycle, as an
HLS loop that exits at the TLAST does:

```python
dut, out = run([list(range(5))])
print(dut.results[0].load.nwords, [rec.short for rec in dut.loop_phase.records])
```

```text
5 [True, True]
```

## Several inputs, free-running

An **element stage** reads a word of each of several inputs that arrive aligned and writes a word: the
multiply between two FFTs, say. Its HLS body is one `while (1)` loop with no message between frames
(`loop_optimization.md`, *A free-running element stage*). Two things change from the pattern above:

- **One load an input.** Pass a tuple, `load=(ep_a.get(...), ep_b.get(...))`. `compute` takes one
  argument a load. The phase declares a latency span from each load's `first` to the store's `first`,
  plus the fill. The store starts when every input allows, so each latency is a **lower bound**: it
  shares its end event with the others, and the fit takes the lower envelope of its rows.
- **`overlap=k`.** With nothing between frames, the next frame is read while this one's store is still
  leaving: the latency is paid once, not once a frame. The body returns as soon as its loads are read.
  The store finishes in the background, in order, with up to `k` in flight (`k = 2`: a frame written
  while the next is read). `r.store` is then `None`.

<!-- snippet: skip -->
```python
# examples/fft_corr/fft_corr.py, ConjMult: lat_x, lat_y and fill, fitted alone in its harness at RTL
yield from self.elem_phase.pipeline(compute, load=(self.s_x.get(nwords_max=NW),
                                                   self.s_y.get(nwords_max=NW)),
                                    store=self.m_z.write(), overlap=2)
```

Without `overlap`, the same three frames pay the latency every frame. Latency 5, 8 words a frame:
results at 13, 25 and 37 sequential, against 13, 21 and 29 overlapped (`tests/hw/test_timed_phase.py`,
`TestSeveralLoads`).

## An element stage: the fill is not fitted

A body that **operates on individual elements, with the processing of successive elements
overlapping, at II = 1** -- a word in, a word out, one `while (1)` loop with no message and no length
(the NCO's `SinCos`: an angle in, a (cos, sin) word out) -- gets three things that a loop per message
does not:

- **The fill is fixed at 0, not fitted.** Its input paces its output: the tail rule above,
  `L.last + latency`, already ends the store when the last word is through. The measured fill is just
  the burst's length, so a fit of it is the mean length of the calibration bursts (49 cycles on the
  NCO's), and every shorter burst is then held for that long. Declare it fixed,
  `TimedPhase(..., seed={"fill_time": {"intercept": 0.0}}, fixed=("fill_time",))`. A fixed span is
  reported against its rows and kept at its seed.
- **The latency is fitted, one constant per configuration.** It does not depend on the data. It does
  depend on the hardware parameters: it is the loop's depth, which csynth chooses (the CORDIC's
  iterations, the table's read). Seed it from the structure, label the seed a placeholder, and let the
  record of each configuration replace it. On the NCO's 16 `SinCos` configurations the fit equals
  csynth's loop depth, 7 to 11 cycles, on every one (Vitis HLS / Vivado xsim 2025.1, xczu48dr at 4 ns).
- **`overlap` at least the latency.** At RTL a one-word burst occupies the loop for its latency, so up
  to that many bursts are in it at once. `overlap=2` held the gate's 1- and 2-word bursts back 7 cycles;
  `max(2, depth)` matches the RTL within a cycle. Compute such a value in a method, not an attribute
  set in `__post_init__`: an attribute is part of the module's identity, so it moves the key its
  records are filed under.

A body that knows its length (a loop per message, `n` from its command) is the pattern above: its fill
is its own, `ii·(nwords − 1)` with `nwords` a feature.

## Two things the first output waits for

A body whose first output needs two inputs -- a command and its data, say -- waits for whichever comes
later. Declare a span from each to the store's first beat. Spans that share an end event are
**lower bounds**: the prediction is their maximum, and each is fitted to the lower envelope of its
rows. `pipeline` takes the load's latency as one of them. Any other span ending at the store's first
beat is a **lead** ([Timing a composite](./composites.md), *Every task timed*): it starts at the
latest transfer on its endpoint since the phase last ran.

<!-- snippet: skip -->
```python
# waveflow/dsp/nco/hw.py, the mixer: the data's latency and the command's start, both lower bounds
self.samp_phase = TimedPhase(
    "samples", features=("nwords",),
    spans={"latency": (self.s_data.first, self.m_out.first),
           "start": (self.s_cmd.last, self.m_out.first),
           "fill_time": (self.m_out.first, self.m_out.last)}, ...)
...
r = yield from self.samp_phase.pipeline(compute, load=self.s_data.get_array(T, n),
                                        store=self.m_out.write_array(T, n), nwords=nw)
```

Both are needed even when one of them looks enough. Each AXI-Stream input of an HLS top has a two-word
register slice. With commands back to back, the slice takes the next command's first data words while
the body is still on the previous command. Measured from the data's first word, the latency then
stretches with that wait: 21 cycles on the first command, 34 on the rest. The command's span is 18
throughout.

**The calibration workload needs rows where each bound holds.** Back-to-back commands give the
command's rows. Commands whose data comes late give the data's: delay the data burst with
`gap_before` long enough that the body is idle when it arrives (the NCO's `calib` adds three, 512
cycles after the data before). Each bound is then exact where it holds. The mixer's latency fits
csynth's depth + 1 and its start depth + 4 to 7, at all 17 configurations. A record scores a bound only
on the rows where it held, and a fixed span only where the RTL ran shorter than its floor.

## Streaming versus block is one event

A [sequential body](./block.md) is the same idea with the span starting at the input's **last** beat:
the compute waits for the whole input.  A pipelined one starts at the **first**.  Which one a module is
is a fact about its HLS body -- a straight-line loop per message is pipelined
(`docs/guide/vectorization/hls/loop_optimization.md`).

## See also

- [What a timed phase is](./timed_phases.md) -- poly's `latency` and `fill_time` on a real trace.
- [The form of a span's model](./loops.md) -- why `fill_time` is `II·(m − 1)`.
- [Calibrating a timed phase](./fit.md) -- fitting both spans from an RTL trace.
- [The NCO](../dsp/nco.md) -- the element stage and the two bounds above, calibrated at 39 configurations.
