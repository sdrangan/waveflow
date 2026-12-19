---
title: VitisResourceModel
parent: Resource Models
nav_order: 5
audience: python
api: [VitisResourceModel, DesignStructure, MultGroup, PerLane, Crossbar, Counter, ReductionTree, LutFfBasis, dsp_count, dsp_per_mult, bram_estimate, fifo_blocks, lutram_luts, device_for, require_same_device]
summary: "The default model kind for an AMD/Xilinx target, field by field. A design declares what it contains as a DesignStructure: multiplier groups, which a device rule prices, the block RAM, UltraRAM and LUTRAM it counts itself with plain calls to the device rules (bram_estimate, fifo_blocks, lutram_luts), and a LutFfBasis naming the quantities LUT and FF are allowed to grow in. Includes a table of basis terms to start from, how to choose among them, and how the fit holds out the counted part."
---

# `VitisResourceModel`

The default kind on a Vitis target. It encodes the split the [section index](./index.md) opens with —
hard primitives are countable, fabric is not — so a design states its structure once and both halves
follow.

## What you declare

`resource_structure()` is an ordinary method on the **module**, declared beside `kernel_task()` —
because it is a fact about the *design* rather than about any model of it. The multiplies and the
buffers are true whether or not anyone ever estimates resources, and keeping the declaration next to
the body it describes is what stops the two drifting.

`FirCompute`, the fitted module of [`fir_block`](../../examples/firblock/resource_model.md):

```python
def resource_structure(self):
    ntap, samp_w = int(self.ntap), int(self.samp_w)
    n_mult = n_multipliers(ntap, samp_w, int(self.mem_dwidth), bool(self.unroll_lane))
    acc_bits = 2 * samp_w + math.ceil(math.log2(max(2, ntap)))
    delay_entries = ntap + (lw - 1 if self.unroll_lane else 0)
    return DesignStructure(
        multipliers=[MultGroup(count=n_mult, operand_bits=samp_w)],          # -> dsp
        # no bram: the taps and the delay line are partitioned into registers
        lut_ff_basis=LutFfBasis(                                              # -> lut, ff
            bases=[n_mult, samp_w * (ntap + delay_entries), n_mult * acc_bits],
            names=("n_mult", "store_bits", "mac_bits")),
    )
```

A design with memory counts it in the same declaration, with plain calls to the device rules:

```python
from waveflow.calib.device_rules import bram_estimate, fifo_blocks, lutram_luts

def resource_structure(self):
    part = self.PART
    buf = bram_estimate(self.lw, math.ceil(self.depth / self.lw), 24, part)   # a partitioned buffer
    return DesignStructure(
        multipliers=[MultGroup(count=self.lw, operand_bits=18)],
        bram=buf.blocks + fifo_blocks(512, 64, part),                          # + one deep FIFO
        lutram_luts=lutram_luts(self.lw, math.ceil(self.depth / self.lw), 24, part)
                    if buf.binding == "lutram" else 0,
        lut_ff_basis=LutFfBasis(bases=[self.lw, math.log2(self.depth)],
                                names=("lanes", "addr_bits")),
    )
```

Two groups of fields: the **counted** ones (`multipliers`, `bram`, `uram`, `lutram_luts`) carry no free
parameters, and `lut_ff_basis` states the **shape** of what is left over so it can be regressed.
Nothing else is required, and a module that never overrides `resource_structure` fails loudly rather
than deriving nothing.

## The counted half

### `MultGroup(count, operand_bits)` → `dsp`

| field | what it is | where you get it |
|---|---|---|
| `count` | how many signed multiplies exist in the hardware | multiply expressions in the body × the unroll factor of the loop containing them |
| `operand_bits` | width of the **operands** | the operand type — *not* the product's width, which the rule derives |

A *group* rather than a single multiplier, because a datapath replicates one shape. A design with two
different widths — a coefficient multiply and an address multiply, say — declares **two groups**
rather than averaging them, since the DSP cost per multiply is a step function of width and an average
lands between steps.

### `bram`, `uram`, `lutram_luts` → counted by you, with the rules {#counting-memory}

Memory is counted by the author, not declared to a wrapper: you wrote the buffers, so you know how many
there are, how they are partitioned and which are FIFOs, and a call per buffer says it in the module's
own words. The rules (below) supply what you should not have to know: the block shapes, the rounding,
and where HLS stops using a block at all.

| field | what it is | count it with |
|---|---|---|
| `bram` | 18K blocks (a BRAM36 is two) | `bram_estimate(banks, depth, elem_bits, part).blocks` per array; `fifo_blocks(depth, bits, part)` per `hls::stream` |
| `uram` | UltraRAM blocks | your own count, only where a `BIND_STORAGE` pragma asks for URAM |
| `lutram_luts` | LUTs spent on storage HLS put in distributed RAM | `lutram_luts(banks, depth, elem_bits, part)` for an array whose `bram_estimate(...).binding` is `"lutram"` |

The arguments are facts whoever wrote the body already knows:

| argument | what it is | where you get it |
|---|---|---|
| `banks` | the `ARRAY_PARTITION` factor | the pragma, directly. An unpartitioned array is `banks=1` |
| `depth` | entries **per bank** | `ceil(extent / banks)` — every bank is allocated to the deepest. A stream-of-blocks buffer is its halves × its words |
| `elem_bits` | width of one element | the array's element type |
| `depth, bits` of a FIFO | the stream's `DEPTH` pragma and its word width | the declaration |

A fully partitioned array is in registers, and counts nothing here: its bits are a fabric term
(`store_bits` above). Declaring no `bram` is then the **assertion** that the design holds none — a
configuration that spilled into a block shows up as a failure rather than passing unnoticed.

`lutram_luts` is subtracted from a `lut` measurement before the fit and added back to its prediction,
so a design that straddles the threshold needs no points excluded (see
[how the fit works](#how-the-fit-works)).

## The fitted half: `LutFfBasis`

LUT and FF have no device rule, and the reason decides the whole design of this class:

> **Hard primitives are allocated, so they are countable. Soft fabric is not.**
> A DSP or a block RAM is *requested* — count what you need, look up what the device charges. LUTs and
> flip-flops are what everything else *decomposes into*, and how much a given structure decomposes
> into depends on how the tool shares, retimes and packs. There is no table.

So you state the **shape** rather than the cost:

```python
lut_ff_basis = LutFfBasis(bases=[n_mult, store_bits, mac_bits],
                          names=("n_mult", "store_bits", "mac_bits"))
```

| field | what it is |
|---|---|
| `bases` | the term **values** at this configuration, evaluated by the module that knows its own parameters. Any Python expression |
| `names` | optional labels, so a fitted formula reads `c1·store_bits` rather than `c1·b1`. Defaults to `b0`, `b1`, … |

The model fits `c0 + c1·bases[0] + c2·bases[1] + …` per counter and finds the coefficients itself.
**Do not declare a constant term**: every regression carries an intercept already, and a column of
ones would be collinear with it. A counter may use a subset of the terms (`fit_basis` in
[binding](./getrm.md)); `FirCompute`'s FF uses two of its three.

### Choosing the terms {#choosing-terms}

This is the only genuinely open decision in the declaration, so it is worth doing deliberately. Each
term stands for a structure with a known growth law. Start from the rows that describe your body:

| term | the structure it stands for | declare it when |
|---|---|---|
| *(intercept)* | control that does not scale — an FSM, a command decode, handshakes | **never** — it is automatic |
| `lanes` (`LW`) | anything replicated **once per lane**: adders, comparators, enables, per-lane registers | a loop is unrolled `LW` times — almost every vectorized design |
| `n_mult` | the registers and glue around each multiplier | the design multiplies; often the same as `lanes` |
| `mac_bits` = `n_mult × acc_bits` | accumulator and pipeline registers, at their width | multiply-accumulates, where the accumulator width moves with a parameter |
| `store_bits` | an array partitioned into **registers**, in bits | an array is fully partitioned (it counts no `bram`) |
| `addr_bits` = `log2(depth)` | a counter or address register over `depth` items | the design indexes a buffer or counts to a parameterized bound |
| `fifo_bits` | FIFOs too small for a block: shift registers and flip-flops | `fifo_blocks` returns 0 for streams whose depth × width moves with a parameter |
| `LW²` | **any-to-any routing** — a lane's data can reach any position | an index into the lanes is a **runtime** value |
| `LW²·log2(LW)` | the *select depth* of that same routing | you already have `LW²` and it is not enough |

`fir_block` uses `n_mult`, `store_bits` and `mac_bits`: partitioned taps and a delay line, and a MAC
per multiplier. Three notes on the lane terms, in order of how often it is wrong to omit them:

**`LW` — the default.** If a loop is unrolled `LW` times there are `LW` copies of whatever is inside
it. A design needing *only* this term is one whose cost is linear in throughput — the comfortable
case.

**`LW²` — the one people miss.** Ask whether any index into your lanes is decided at runtime. If a
beat can place a variable number of lanes at variable positions, the hardware contains a
variable-position mux, and an `LW`-input `LW`-output routing network has `~LW²` switch points. This is
why a design offering a runtime length costs *quadratically* in lane count while an otherwise
identical fixed-length design costs linearly. Omitting it does not give a slightly-off model: a
quadratic cost cannot be approximated by a line across an 8× range of `LW`.

**`LW²·log2(LW)` — the refinement.** Each of those `LW`-way muxes needs `log2(LW)` select bits, so the
network has depth as well as width. This is the second-order correction to `LW²` rather than an
independent structure — **so reach for it only after `LW²` alone proves insufficient** on held-out
points.

{: .warning }
> **The two quadratic terms are nearly collinear** over any small range of `LW`, with a consequence
> you must not trip over: their fitted coefficients are **not individually meaningful**, and may
> alternate in sign while the model still predicts well. Read the prediction, not the coefficients —
> and never conclude from a negative coefficient that a structure has negative cost.

### How the fit works {#how-the-fit-works}

Ordinary linear least squares in the declared terms, per counter, with three refinements that matter:

**The counted part is held out.** Where the declaration already accounts for part of a counter,
`derived_offset` subtracts it from the measurement before fitting and adds it back when predicting —
so the regression only ever models the fabric it is actually responsible for. The one case today is
`lutram_luts`: storage that landed in distributed RAM contributes a usable `lut` measurement instead of
a contaminating one.

**Rows are chosen per counter, not per corpus.** `fit_rows(df, counter)` decides which measurements a
given counter learns from. Where a corpus records `lutram_luts`, the rows that hold some are dropped
from every fitted counter *except* `lut`, because those counters have no rule for what moved and the
row therefore describes hardware their basis cannot express. It is a **no-op** for a corpus that does
not straddle the boundary.

**Validation is held out, always.** Fitted on all your points, even a wrong basis looks good — a model
with as many terms as measurements interpolates them exactly and predicts nothing. Leave-one-out is
the honest number; [`fir_block`'s fit](../../examples/firblock/resource_fit.md) quotes it.

{: .note }
> **Terms are not free.** Each is another coefficient to determine, so it needs more measurements to
> pin down, and it must be *excited* by your grid: four terms fitted across four distinct lane counts
> is already marginal. If adding a term improves the in-sample fit but not the held-out error, it is
> memorising your grid rather than describing your hardware — take it back out.

### Which parameters to declare {#which-parameters}

This decides whether the model generalizes, and it has one rule:

> **Declare the quantity the hardware is built from, not the one the caller passes in.**

`FirCompute` has two lengths and only one of them is hardware:

| | | declared? |
|---|---|---|
| `ntap` | a `HwParam` — the **compile-time** tap count, which sizes the arrays and the multipliers | **yes** |
| `n` | a field in the runtime command (`FirCmd`) — the block length | **no** — it costs nothing in area |

A design fed only short blocks still pays for the hardware it was built with. Declaring `n` would model
a *workload*; declaring `ntap` models the *circuit*.

Equally, a **derived** quantity usually beats a raw parameter. `FirCompute` bases its terms on
`n_mult` and `store_bits` rather than on `mem_dwidth` and `unroll_lane`, because those are what
replicate — and one basis then spans both of its kernel bodies.

## The device rules

The geometry lives in `waveflow.calib.device_rules`, keyed on the **part** — because that is what it
is a property of. A DSP48E1 is 25×18 and a DSP48E2 is 27×18, and a model written against one is
simply wrong on the other.

### DSP

```python
dsp_count(n_mult, operand_bits, part) -> int
dsp_per_mult(operand_bits, part) -> float
```

Three regimes, from the port geometry alone:

| operand width | DSPs per multiply | why |
|---|---|---|
| `<= 8` | **0.5** | two narrow multiplies pack into one DSP — a packing *win* |
| `<= 18` | **1** | fits the ports directly |
| `<= 25` (E1) / `27` (E2) | **2** | one operand exceeds the narrow port, so the product splits |
| beyond | `ceil(w/18) × ceil(w/25)` | both operands split — a documented extrapolation, unmeasured here |

Rounds up once at the end, so a lone packed multiply still costs a whole DSP.

### BRAM

```python
bram_estimate(n_banks, depth, elem_bits, part) -> BramEstimate(blocks, binding, ...)
fifo_blocks(depth, bits, part) -> int
```

Three things the rules know and a design should not have to:

**A block has legal port shapes, not a bit budget.** 16-bit elements use the ×18 shape, so one BRAM18
holds **1024** entries — not `18432/16 = 1152`. On UltraScale+ the tool takes whichever legal shape
costs fewest blocks: a bank of 4,096 × 24 bits is three columns of 2K × 9, **6** blocks, not two of
1K × 18 (8) — Vitis HLS 2025.1 on xczu48dr, the systolic engine's buffers
([`waveflow/linalg/cost.py`](../dsp/systolic/index.md), exact on its 23 calibration points). On
7-series the narrowest port that holds an element is used, with columns of the widest beyond it.

**Each bank rounds up independently.** That ceiling is the whole law:

```text
BRAM18 = banks × ceil(depth / entries_per_block)
```

Drop it and `banks` cancels unconditionally. Two regimes fall out of the one formula — *partition-bound*
below the knee (`BRAM = banks`, the data size irrelevant) and *data-bound* above it (`banks` cancels,
partitioning free). A grid that samples only one of them will validate a law it never tested.

**Below a threshold HLS declines block RAM entirely.** Measured on xc7z020: a bank of **1008 bits goes
to LUTRAM, 1024 goes to block RAM**. So the rule returns `blocks=0` with `binding="lutram"` — a
*predicted regime*, not an unmodelled corner. A FIFO of 1,024 bits or less, or two deep, goes to shift
registers and flip-flops: `fifo_blocks` returns 0 (2025.1, xczu48dr).

{: .warning }
> The rule reports a **binding**, not just a number, and says `uncertain` in a band between two
> measured points rather than picking a side. Read it when you count: an array in that band is a guess
> either way, and the module's comment is the place to say which side you took.

### LUTRAM

```python
lutram_luts(n_banks, depth, elem_bits, part) -> int
```

`bram_estimate` returning `blocks=0` is only half an answer: the storage did not disappear, it moved
into fabric. This prices it, from the **same three numbers** and with zero fitted parameters:

```text
LUTs = n_banks × depth × elem_bits / 64
```

A SLICEM LUT6 is a 64×1 RAM, so distributed RAM is as countable as a block. Note there is **no
per-bank ceiling** here, and that asymmetry with `bram_estimate` is measured rather than assumed — a
LUT6 splits into two 32×1 RAMs, so shallow banks share one instead of each claiming their own.
Rounding per bank would cost 256 at a 16-bank, 32-deep, 16-bit array where the measured truth is 128
(xc7z020, 2025.1; the table is in the rule's docstring).

{: .warning }
> **Flip-flops are deliberately not modelled here.** Measured at that corner, the FF cost is *flat in
> depth* — the same at 8192 bits and at 4096 — so it is per-lane registering rather than storage. A
> design straddling the threshold should expect LUT to be exact and FF to carry the regime error.

### URAM and SRL

`uram` predicts 0 unless the declaration counts some — because URAM binding is a design decision
(`BIND_STORAGE`), not a device choice. Predicting zero is different from omitting the counter, and the
difference matters: an omitted counter contributes silently.

`srl` is *subsumed*. It is not a separate primitive — it is a LUT in a `SLICEM` spent as a shift
register — so the LUT figures the model is fitted against already account for it.

## Guarding the part

```python
require_same_device(part, measured_on, what="…")   # raises DeviceMismatchError
```

Checking that a part is merely **known** is not enough, and the failure looks like success: an
UltraScale+ part *has* a rule — a different one — so a weak guard accepts it and then prices the
design with 25×18 geometry using coefficients measured on 7-series fabric. Both halves wrong, both
silent.

`DeviceMismatchError` is deliberately distinct from `UnknownPartError`: *"there is a rule and it is
the wrong one"* is the subtler case, and it invalidates the fitted half as well as the derived one.

## What the model covers

| counter | from | free parameters |
|---|---|---|
| `dsp` | `MultGroup`s and the DSP rule | **0** |
| `bram`, `uram` | the author's count, with the BRAM rules | **0** |
| `srl` | subsumed into `lut` | — |
| `lut` | `lutram_luts` as counted, **plus** a regression for the rest | yes, for the fabric part |
| `ff` | regression on the declared fabric terms | yes |

Anything outside that — an ASIC platform's `cell_area`, say — is reported by name in the confidence
and downgrades the whole prediction, rather than defaulting to zero.

## Appendix: naming structures instead of terms {#named-structures}

`DesignStructure` also accepts four *named structures*, which infer a basis instead of taking one:

| declare | contributes |
|---|---|
| `PerLane(lanes)` | `n_lane` |
| `Crossbar(lanes)` | `xbar_sw`, `xbar_depth` |
| `Counter(over)` | `addr_bits` |
| `ReductionTree(lanes)` | `reduce_ops` |

Terms accumulate across instances under fixed names, so two crossbars of different widths sum. It is
the same arithmetic `LutFfBasis` expresses directly — `Crossbar(lanes=lw)` *is* `[lw², lw²·log2(lw)]`
— reached by naming the structure and letting a fixed dictionary supply its form.

Declaring both raises. Two sources for one basis is two things to keep in step, and the failure mode
is a silently double-counted term.

**Prefer `LutFfBasis`.** The named form reads well when a design happens to be in the dictionary and
badly when it is not, and it asks an author to learn a taxonomy in order to say something they can say
in arithmetic. It remains supported because the mapping above is genuinely the right *reasoning* —
[choosing the terms](#choosing-terms) is that dictionary, applied by hand.

## Next

- [Binding a model to a design](./getrm.md) — where `resource_structure` and `get_rm` live.
- [Fitting](./fit.md) — how the fabric half gets its coefficients.

## See also

- [FPGA resources](../resource/xilinx.md) — what these primitives are, and the DSP48E1 geometry the
  rules rest on.
- [The `fir_block` resource model](../../examples/firblock/resource_model.md) — this page's contents on
  a real design: where each declared number is read off the kernel body, and how a composite sums its
  children. Its [fit page](../../examples/firblock/resource_fit.md) has the measured numbers.
