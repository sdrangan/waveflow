# Plan: SsrFft as one library block -- instance-safe, one call in a top -- and the FFT correlator example

**Status (2026-12-13):** Stage 0 done (Outcome A). Stages 1-2 built and committed. Stage 3 done: pysim
and RTL on four scenarios, recordings equal, timing pinned (results below). Stage 4 done (Outcome A).

## Why

A course agent (in `hwdesign-soln`) built a frequency-domain matched filter as a composite of hand-written
`rx` / `mult` / `tx` tasks and three `SsrFft` children: two forward, one inverse, `L = 1024`,
`reorder="pingpong"`. Using the FFT as a block inside another design ran into three problems. Each was
checked against the code on 2026-12-13:

1. **Two FFTs of one configuration share state.** Every stage body in
   `waveflow/dsp/ssr_fft/src/ssr_fft_tasks.h` keeps its state in function statics: the stage's `m`, the
   commutator's delay lines and pointers, the ping-pong buffer and counters. Wrapper names and template
   arguments depend only on `hls.config_key(geo)`. Two FFTs with the same `Geometry` therefore call the
   same functions and share the same statics. `composite_gen` has no check for this. The agent reports
   that csynth passed and the RTL deadlocked (`s_in` took all of `x` but only 9 words of `h`); pysim was
   fine. Not reproduced here. `StreamDispatch` documents the same sharing as a csynth *error*
   ("feedback dependence ... for static variable"), so the FFT passing silently is the worse case.
   `StreamArbiter` and `StreamDispatch` fix it with `hls_instance`; `SsrFft` has nothing equivalent.
   The agent's workaround was to build the second FFT as `direction="runtime"`, which has a different
   key and so different functions. That cost an extra port and link, and the example had to explain why.
2. **`write_sources` drops another geometry's widths.** `hls.write_sources` calls
   `gen_array_utils(elem, widths)` with only its own geometry's widths and overwrites the file. A second
   geometry that shares a sample format (for example `ap_fixed<27,13>`) therefore loses the first one's
   lane routines. csynth then fails with `unsupported_word_bw<54>`.
3. **An FFT is 16 tasks in the caller's top.** `composite_gen.kernel_tasks()` flattens every
   sub-composite to its leaves ("`hls::task` has no hierarchy"). `render_wrappers` emits one function per
   stage and nothing for the FFT as a whole. At `L = 1024` with the ping-pong reorder that is 16 tasks
   (`in_reg`, `tp0-3`, `st0-4`, `cm0-3`, `rc`, `rp`) and 15 channels per FFT. The matched filter's top
   has 51 tasks, 48 of them FFT stages. A hand-written HLS top has to declare all of them. The guide
   says nesting the FFT in a composite is "not yet exercised" (`docs/guide/dsp/ssr_fft/build.md`).

Problems 1 and 2 are bugs. Problem 3 is a feature whose feasibility depends on Vitis (Stage 0).

The vehicle is a new curated example, **`fft_corr`**: a circular cross-correlation by FFT. It is the
smallest design with two identical forward FFTs and an inverse, so it is the acceptance test for
Stages 1 to 4. It is also the guide's missing "FFT inside your own composite" example.

It follows the command-response protocol (`docs/guide/systems/command_response.md`), with the command
and data in-band on one input stream:

```text
            +--> x --> fft_x --xhat--+
s_in --> rx +                        +--> mult --zhat--> ifft --> tx --> m_out    Resp | z frames
            +--> y --> fft_y --yhat--+                             +--> m_status  Status, one per command
            +------------------- tag: the command, beside the datapath ---------^
```

## Where it lives

| what | where | new or changed |
|---|---|---|
| per-instance copy | `waveflow/dsp/ssr_fft/hw.py` (`SsrFft.hls_instance`), `hls.py` (`config_key`, `task_instances`, `render_*`, `write_sources`) | changed |
| automatic numbering of duplicates | elaboration of a composite (`waveflow/build/elaborate.py` or `composite_gen.py`); `StreamArbiter`, `StreamDispatch` move to it | new |
| width merge | `waveflow/dsp/ssr_fft/hls.py::write_sources` (or `gen_array_utils` itself, if the merge belongs there) | changed |
| Vitis nesting experiment | `tests/dsp/ssr_fft/test_nesting_vitis.py` (`-m vitis`) | new |
| FFT as one function | `hls.py` (`render_block`), `composite_gen.py` (sub-composite as one call) | new, if Stage 0 allows |
| the example | `examples/fft_corr/` | new |
| its page | `docs/examples/fft_corr/index.md`, listed in `docs/examples/index.md` | new |
| FFT guide | `docs/guide/dsp/ssr_fft/build.md` ("The FFT as your top, or inside it") | changed |
| tests | `tests/dsp/ssr_fft/`, `tests/build/test_composite_flattening.py`, `tests/examples/test_fft_corr*.py` | new / changed |

## Stages

### Stage 0 -- Does Vitis 2025.1 allow a task region inside a function? (experiment, can run first)

The question: a function holds its own `hls_thread_local` streams and `hls::task`s and is called from a
top that is itself a free-running (`ap_ctrl_none`) task region. Does that synthesize, and does it keep
II = 1 across the boundary?

- Hand-write one `L = 64` FFT behind such a wrapper (generated later, by hand for now), with the top as
  `pass -> wrapper -> pass`. Run csynth and the existing RTL compare against the flat build.
- Record: csynth messages, the module hierarchy, II, latency, resources, and the RTL compare result.
  Record the Vitis version next to every number.
- **Outcome A (works):** Stage 4 generates it.
  **Outcome B (refused or II lost):** Stage 4 shrinks to the source-level fallback: a generated
  `SSR_FFT_<cfg>_TASKS(prefix, s_in, m_out)` declaration, one line in the caller's source, with the
  netlist still flat. The acceptance criterion "one task per FFT in the top" is then dropped and the
  plan says so.

**Result (2026-12-13, Vitis 2025.1, xczu48dr at 4 ns, `L = 64`, `reorder="pingpong"`, 8 frames): Outcome
A.** Three builds through csynth and the FFT's own XSI flow, all bit-exact against the model:

| build | frame interval (cycles) | latency | slack (ns) | BRAM_18K | DSP | FF | LUT |
|---|---|---|---|---|---|---|---|
| flat (the generated top) | 16 | 109 | 0.06 | 6 | 24 | 8,306 | 10,402 |
| flatpass (a free-running pass task before and after) | 16 | 113 | 0.06 | 6 | 24 | 8,826 | 10,642 |
| nested (the same, FFT tasks inside `ssr_fft_block()`) | 16 | 113 | 0.06 | 6 | 24 | 8,826 | 10,642 |

csynth accepts the nested region without a message and reports `ssr_fft_block` as its own dataflow
sub-region; nesting changes nothing measurable. (A first run with single-firing pass tasks gave an
interval of 32 for *both* pass variants: that was the pass task -- a single-firing relay moves a word
every other cycle -- not the nesting.)

### Stage 1 -- Instance-distinct state (Problem 1)

The user writes two `SsrFft` and nothing else; the generator keeps their state apart. The mechanism:

- **A per-instance copy.** `SsrFft.hls_instance` (default 0) names which copy of the generated
  functions an instance uses. A nonzero value adds `_i<k>` to `config_key`. That gives the instance its
  own namespace, so its edge and stage structs are distinct types, every template instantiation is
  distinct and has its own statics, and every wrapper has its own name. The task bodies in
  `ssr_fft_tasks.h` do not change. Copy 0 keeps today's names, so every existing build keeps its
  identity.
- **Automatic numbering.** When a composite is elaborated, leaves that would resolve to the same task
  function with the same template arguments are numbered 0, 1, 2, ... in `add_comp` order, and each
  gets its own copy. This is generic: `StreamArbiter` and `StreamDispatch` move to it too. Their manual
  `hls_instance` stays as an override, and existing designs that set it must still build unchanged.
  Numbering happens before any source is written, so each block's sources are generated under its own
  copy's names.
- **Stateless blocks are left alone.** A block whose body keeps no state (the `pass` task, a
  combinational stage) gains nothing from a copy. Decide in the stage how a block declares that its body
  has state: a ClassVar, or "every task body has state" as the safe default.
- **A last-line check in `composite_gen`.** If two leaves of one top still resolve to the same stateful
  function (a manual override that collides, say), raise a `LoweringError` naming both blocks, rather
  than letting csynth pass and the RTL deadlock.
- **Tests (fast):**
  - two same-config FFTs in a composite generate sources with distinct namespaces and wrapper names;
  - a single FFT generates byte-identical sources to today;
  - `os_filterbank` and the existing `StreamDispatch` / `StreamArbiter` tests still pass;
  - a forced collision raises.
- **Gate (`-m vitis`, then `-m xsi`):** two identical forward FFTs at `L = 64` pass csynth and the RTL
  compare. If this adds an XSI gate, update the `WANT_XSI_GATES` list in `tests/conftest.py`.

**As built** (`waveflow/build/hls_copies.py`): a block that owns its generated functions mixes in
`HlsCopy` (`SsrFft`, `StreamArbiter`, `StreamDispatch`); `assign_hls_copies(comp)` runs at the start of
`composite_top_spec`, groups leaves by (task function, template arguments, header, port widths), and
gives the second and later owners in a group the smallest unused copy. Copy `k > 0` of an `SsrFft`
appends `_c<k>` to `config_key`. A leaf declares a stateless body with `hls_stateless: ClassVar[bool] =
True` (the safe default is "stateful"); a stateful duplicate with no `HlsCopy` owner raises
`LoweringError`. `hls_instance` is a context attribute (`elaborate._CONTEXT_ATTRS`), so a copy keeps
its calibration key. The `fft_corr` gate (Stage 3) is the RTL proof: its two forward FFTs are copies
0 and 1.

### Stage 2 -- `write_sources` merges widths (Problem 2)

- Writing a second geometry into the same include directory keeps every width the first one needed.
  Either merge with the widths already generated there, or take several geometries in one call; pick
  whichever keeps `gen_array_utils`'s contract simplest.
- **Test:** write a forward and an inverse geometry that share a format, and check that both widths'
  lane routines are present. This is exactly the case `fft_corr` hits (`fft_x.out_fmt` is also
  `mult`'s input).

### Stage 3 -- The `fft_corr` example (on Stages 1-2; flat top)

**What it computes.** For frames `x`, `y` of `L = 1024` complex samples (`ap_fixed<16,2>`, `R = 4`):
`z = IFFT(FFT(x) * conj(FFT(y)))`, the circular cross-correlation, requantized. A command asks for `n`
frame pairs; the kernel answers with `n` frames of `z`, back to back at II = 1 (a pair every
`L/R = 256` cycles).

**The interface: command-response, command and data in-band.**

```text
s_in     : CorrCmd(tx_id, n)  | n * L/R words, each R samples of x and the R samples of y at the same index
m_out    : Resp(tx_id, n)     | n * L/R words, each R samples of z
m_status : Status(tx_id, code)                     one per command, after its results
```

**The architecture is chosen by counting transforms against the link.** A correlation is 3 transforms
of `L` samples, and one FFT takes `R` samples a cycle (a 128-bit `RadixWord` at `ap_fixed<16,2>`).
Decided 2026-12-13: the example is the simple pipeline, **A**; the page presents **B** as an exercise
and **C** as a short remark.

| | input link | units | utilization | a correlation every |
|---|---|---|---|---|
| **A** 2 FFT + 1 IFFT (the example) | 256-bit, x and y side by side | 3, fixed direction | 100 / 100 / 100% | `L/R` cycles |
| **B** 1 FFT + 1 IFFT (the exercise) | 128-bit, the x frame then the y frame | 2, fixed direction | 100 / 50% | `2L/R` |
| **C** 2 shared runtime units (a remark) | 128-bit | 2, runtime direction | 75 / 75% | `2L/R` |

- **A** keeps every unit busy, and the `xhat` and `yhat` branches stay aligned with shallow links.
- **B** is the right design when the link is 128 bits. The link sets the rate at `2L/R`, so one
  forward FFT running on x, y, x, y is enough, and a second would idle. `mult` becomes stateful: it
  holds the x frame's spectrum (256 x 216 bits) and reads it back in index order during the y frame. One
  buffer suffices, with no ping-pong.
- **C** buys nothing over B: the same two units, the same rate, plus an arbiter, a dispatcher, a
  feedback loop and credits. It cannot reach A's rate either, since that would need 3 transforms per
  `L/R` cycles from 2 units. Scheduling a shared FFT pays off when the FFT is the scarce resource, which
  is `os_filterbank`'s case.

A's data word is a schema: a `DataList` of two `RadixWord`s, `x` and `y`. The sender interleaves x and
y, which is natural because both have the same length. The command is a header word of its own, its
own burst, as the protocol requires.

**The tasks and channels** (A; the flat top in Stage 3, six blocks once Stage 4 lands):

| channel | from -> to | carries | width (bits) | depth |
|---|---|---|---|---|
| `s_in` | boundary -> `rx` | `CorrCmd`, then `n * L/R` `XYWord`s | 256 | -- |
| `x`, `y` | `rx` -> `fft_x`, `fft_y` | `RadixWord`, `ap_fixed<16,2>` | 128 | 4 |
| `xhat`, `yhat` | `fft_x`, `fft_y` -> `mult` | `RadixWord`, `ap_fixed<27,13>` | 216 | 4 (equal branch latency) |
| `zhat` | `mult` -> `ifft` | `RadixWord`, the inverse's input format | 128 | 4 |
| `zo` | `ifft` -> `tx` | `RadixWord`, the inverse's output | 216 | 4 |
| `tag` | `rx` -> `tx` | `Tag(tx_id, n, first, last, err)`, one a frame | <= 64 | frames in flight (~4-8) |
| `m_out` | `tx` -> boundary | `Resp`, then `n * L/R` z words | 216 | -- |
| `m_status` | `tx` -> boundary | `Status`, one a command | 32 | -- |

Check every width against the generated `geo.out_fmt` and `inv_out_fmt` at build time; the numbers here
are `L = 1024` with the default formats.

**Why it cannot deadlock.**
- **The fork at `rx` and the join at `mult`:** both branches are identical FFTs, so their lead is ~0
  and depth 4 covers it. A design whose branches differed in latency would need the difference
  buffered on the shorter branch.
- **The tag link beside the datapath** forms no cycle, so a full `tag` only throttles `rx`; `SsrFft`
  flushes an isolated frame on its own.
- **The cycle count checks it.** The exact count for back-to-back commands shows whether the tag depth
  costs throughput.

**The command travels beside the datapath.** The FFTs frame by count and carry nothing through, so `rx`
sends **one tag per frame** to `tx` on its own link: `Tag(tx_id, n, first, last, err)`, as
`os_filterbank`'s `pre` / `post` do.

- **`rx` writes a frame's tag after the frame's last word, not before its first.** A burst that ends
  early is found only mid-frame, so the tag must come after to carry `err`. The tag still reaches `tx`
  well before that frame's `z` words, which come out two FFTs' latency later.
- **`tx`** writes `Resp` on a frame tagged `first`, then the frame's `z` words, then `Status` after the
  frame tagged `last`.

- **Tag link depth.** Size it to cover the frames in flight between `rx` and `tx` (the chain's latency
  in frames, from the measured `SsrFft` latency). There is no cycle, so a shallow tag link cannot
  deadlock; it only throttles `rx`. The exact cycle count for back-to-back pairs checks that the chosen
  depth does not.
- **Errors are fatal**, as `command_response.md` defines them:
  - *A bad parameter* (`n = 0`; there is no maximum, since the kernel streams and never stores a
    command's frames): `rx` sends a tag with `err` and no data.
    `tx` writes `Resp(n = 0)` alone, with no data burst, and the error `Status`. Both stop.
  - *A short burst* (TLAST before `n * L/R` data words): the FFTs need whole frames to flush, so `rx`
    zero-fills the rest of the current frame and tags it `err`. `tx` answers the frames received, the
    padded one last, closes `m_out` on it, writes the error `Status`, and stops. `rx` stops taking
    `s_in`. (As built: answering the padded frame keeps `tx` a straight count loop -- every frame that
    enters the FFTs leaves them -- and the zero-filled tail is still a correlation of what arrived.)

**Files** (follow `examples/os_filterbank` for layout and build):

- `fft_corr.py`:
  - **Formats and the scale**: the forward output `GEO.out_fmt`; `mult`'s output equals the inverse
    FFT's input format; the inverse output is read through its `out_fmt`.
  - **`conj_mult`**, the bit-exact model: full-precision products and sums, one quantize (see
    *Decided*; `complex_multiply` / `ssr_cmul` would wrap).
  - **The golden**: `model.pipeline` forward twice, `conj_mult`, the model inverse. Plus a float check
    against `np.fft.ifft(np.fft.fft(x) * np.conj(np.fft.fft(y)))`, with a tolerance stated relative to
    the peak.
  - **The schemas**: `CorrCmd`, `XYWord` (two `RadixWord`s), `Tag`, `Resp`, `Status`.
  - **Three leaf `FreeRunMod`s**, each with a `run_iter` that does one firing per message:
    - **`CorrRx`**: reads `CorrCmd` and checks it. Per frame: `L/R` words at II = 1, splitting each
      `XYWord` onto `m_x` and `m_y`, then the frame's tag.
    - **`ConjMult`**: `s_x`, `s_y` (`RadixWord` in `GEO.out_fmt`) to `m_z` (`RadixWord` in the
      inverse input format); one word from each input, one word out.
    - **`CorrTx`**: reads a tag; on `first` writes `Resp`; forwards the frame's `L/R` words; on `last`
      writes `Status`; handles `err` as above.
  - **`FftCorr`**:
    - children: `rx`; two `SsrFft(L=1024, reorder="pingpong")`, with no tag or option for their
      state, since Stage 1 numbers them; `mult`; `SsrFft(..., inverse=True)`; `tx`;
    - links: `x`, `y`, `xhat`, `yhat`, `zhat`, `zo` (`framed=False`), and `tag`;
    - boundary `s_in`, `m_out`, `m_status`; `endpoint_port_widths = True`.
  - **`workload` / `golden`** (stimuli as in `os_filterbank`). Include at least:
    - `y = x` shifted by a known lag (the peak must land on it);
    - independent noise;
    - a full-scale case for the scale;
    - several commands of different `n` back to back;
    - one error scenario of each kind.
- `src/corr_rx_task.h`, `src/conj_mult_task.h`, `src/corr_tx_task.h`: the HLS bodies.
  - Each is a straight-line loop per message, using the generated schema readers and writers and the
    lane routines, with no hand packing.
  - `ConjMult` is one pipelined loop over a frame's words: read both, `R` complex multiplies, quantize,
    write. It keeps no state.
  - Follow `docs/guide/vectorization/hls/loop_optimization.md` and the `waveflow-kernel-hls` skill.
  - `rx` and `tx` follow the closest in-band command-response example (`stream_kernel`, and
    `os_filterbank`'s `pre` / `post` for the tag).
- `fft_corr_build.py`: the build DAG (`add_system_steps`, `run_dag_cli`), as `os_filterbank_build.py`.

**The one design decision: the scale.** The forward output (`ap_fixed<27,13>` at `L = 1024`) times
itself is far outside the inverse's `ap_fixed<16,2>` input. Apply the scale as a binary-point move (free
in hardware, as `os_filterbank`'s `H_SCALE`). Choose it so the worst case of the full-scale stimulus
fits without saturating. Alternatively widen the inverse's `in_w` if that is supported and costs less
than the precision lost. The page states the choice and its consequence (how many bits the output
carries, and the float-check tolerance that follows).

**Tests** (`tests/examples/test_fft_corr.py`, plus an `-m xsi` gate):
- `CorrRx`, `ConjMult` and `CorrTx` each alone in a harness, with counts asserted (`ConjMult` against
  `conj_mult`).
- `FftCorr` in pysim against the golden, bit for bit, asserting:
  - the number of `Resp`s, output words and `Status`es;
  - each `tx_id` echoed;
  - each error scenario's truncated output and error code.
- The float check, and the lag case's peak position.
- `-m vitis`: csynth of the top. `-m xsi`: the RTL compare, recordings equal to pysim, and an exact
  cycle count for N back-to-back frame pairs. Record the top's II and resources (Vitis 2025.1) as the
  reference for Stage 4.

**The page** (`docs/examples/fft_corr/index.md`, front matter with `example_dir: examples/fft_corr`
and a `summary`):
1. *What it computes*: the correlation, the formats, the scale and its consequence.
2. *The tasks*: a **Mermaid diagram** of the tasks and channels, in the style of
   `docs/examples/block_eq/index.md` (`flowchart LR`, the composite as a `subgraph`, the source and
   sinks as stadium nodes, each edge labelled with its channel name and width). Roughly:

   ````text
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
       rx -. "tag (one a frame)" .-> tx
     end
     src -- "s_in (256): CorrCmd, x|y" --> rx
     tx -- "m_out: Resp, z" --> out
     tx -- "m_status" --> st
   ```
   ````

   It is followed by the channel table above, and by a table of the six tasks with what each is and
   who wrote it: three are library FFTs, three are the design's own leaves.
3. *The interface and the link width*: the three streams, and the A / B / C comparison, ending on why
   A's link is 256 bits.
4. *Two identical FFTs*: one short paragraph. The generated C++ keeps each block's state in its
   function, so two identical FFTs would share it; the generator gives the second its own copy, and the
   user writes nothing for it.
5. *The command beside the datapath*: the per-frame tag, its depth, and the two error cases.
6. *The multiply's HLS body*, excerpted with a snippet marker, and the lane routines it uses.
7. *Running it*: pysim, the build DAG, the RTL compare, and the measured numbers with their version.
8. *Exercise: a 128-bit link* (design B). "Your input carries the x frame then the y frame, 128 bits a
   cycle. Show that one forward FFT is enough, draw the new task diagram, and write what `mult` must now
   store." The page gives the answer's shape, not its code: the transform count, the idle second FFT,
   and the one-frame buffer.
9. *Why not schedule two shared units* (design C): two or three lines, pointing to `os_filterbank` for
   where sharing an FFT pays.
10. *Where next*: `os_filterbank` (one FFT shared, command-response), `ssr_fft` (the FFT itself).

Also: change `build.md`'s "Inside your own composite" section from "not yet exercised" to a link to
this example. Add the example to `docs/examples/index.md`, and update the curated-example count in
`CLAUDE.md` ("the thirty").

**Result (2026-12-13, Vitis 2025.1, xczu48dr at 4 ns), the reference for Stage 4:** 51 tasks; +0.02 ns
slack; 150 BRAM_18K, 224 DSP, 81,061 FF, 69,036 LUT; first word in to first `z` out ~2,050 cycles; last
status at cycle 4,614 / 5,638 / 3,078 / 2,316 (`test` / `long` / `early` / `bad_n`).  Within a command
the frames stream; a command of `n` frames takes `(n + 1) * L/R` cycles -- the header's input cycle is a
gap the FFT's gap rule turns into a frame (the page says so).  Tag depth 8 holds the ~7 frames in
flight (16 times the same, +4 BRAM).  `tx` needed two timing fixes (register the TLAST decision and the
error bit) to close 4 ns.

### Stage 4 -- The FFT as one function (Problem 3; on Stage 0's outcome)

**Outcome A:**
- `hls.render_block(geo, ...)` generates `ssr_fft_<cfg>(s_in, m_out)` (plus `s_dir` for a runtime
  build). The function owns its stage tasks and internal `hls_thread_local` streams, at the widths and
  depths the composite uses today.
- **`composite_gen` emits a sub-composite as one call.** This applies to any composite that offers a
  generated block function, not only `SsrFft`; flattening stays the fallback for those that do not.
  `kernel_tasks`, `_all_interfaces` and `tests/build/test_composite_flattening.py` change with it, and
  the docstrings' "`hls::task` has no hierarchy" is corrected to what Stage 0 found.
- Using it from a hand-written HLS top takes one include and one call, and `build.md` shows that.

**Outcome B:** the generated one-line declaration macro from Stage 0, shown in `build.md`. The netlist
stays flat.

**Acceptance on `fft_corr`:**
- **Outcome A:** the generated top has 6 calls or tasks, against 3 x 16 + 3 = 51 in Stage 3.
- **Both outcomes:**
  - csynth and the RTL compare pass;
  - II, latency, the cycle count and resources match Stage 3's numbers within noise;
  - the page's excerpt of the top is updated.

**Result (2026-12-13, Vitis 2025.1, xczu48dr at 4 ns): Outcome A met.** A composite that offers
`kernel_block()` is one entry of `kernel_tasks` and one call in the top (`composite_gen.hls_block`,
`render_block`: the body of its own top, its ports parameters); its channels stay inside
(`_all_interfaces`, `FreeRunMod.internal_edges` skip it); `trace_manifest` declines a top with a block
call. `SsrFft.kernel_block()` names `ssr_fft_<config>[_c<k>]_block`, written by `write_sources_for`
(rendered from a fresh copy, so the parent's links do not leak in). `fft_corr`'s top: 6 entries against
51, and csynth and RTL **identical** to Stage 3 -- 150 BRAM_18K / 224 DSP / 81,061 FF / 69,036 LUT,
+0.02 ns, last status 4,614 / 5,638 / 3,078 / 2,316, recordings equal on all four scenarios.

**After the docs split (2026-12-13, Vitis 2025.1):** the multiply on `complex_utils.hpp` (`conj`,
`cmult`, the new `cshift`, `cx_requantize`) with `PF` from `lane_capacity`: bit-identical to the
hand-written arithmetic (the model checked on 400,000 random products, saturated ones included; all
five RTL runs compare clean), **48 DSP fewer** (176; `mult` 32), 80,070 FF, 67,761 LUT, the same
2.901 ns estimate, and one cycle more latency (`mult` 6 cycles, not 5): last status 4,615 / 5,639 /
3,079 / 2,317.
`os_filterbank` (a runtime FFT, `s_dir` a third parameter) moved to the block too: its six RTL gates pass,
its pinned cycles unchanged. Not done: the matched-filter external check below (outside this repo).

**External check:** the matched filter in `hwdesign-work-test/example_projects/matched_filter/`. With
`GEO_H = Geometry(N)` restored and the `hdir` workaround dropped, it should pass csynth and its RTL
compare. Its own reference (workaround in place, 2025.1, xczu48dr): 2.901 ns estimated at a 4 ns target;
162 BRAM_18K, 176 DSP, 81,055 FF, 70,579 LUT.

## Order and dependencies

Stage 0 is independent and can run first or alongside. Stages 1 and 2 are small and come before
Stage 3. Stage 3 needs 1 and 2 but not 0, because a flat top works once the state is distinct. Stage 4
needs 0 and uses Stage 3 as its test.

## Open questions

- The tag link's depth (Stage 3, from the measured latency; 8 for now).

Decided 2026-12-13:
- A stateless leaf says so with `hls_stateless: ClassVar[bool] = True`; every other body is stateful.
- No maximum `n`; only `n = 0` is `BAD_N`. A command's data is one burst of `n * L/R` words.
- `mult` multiplies at full precision (`ap_fixed<54,26>` products, `<55,27>` sums) and quantizes once,
  truncating and saturating, to the inverse's input format with the binary point moved by `SH = 9`.
  `ssr_cmul` is not used: it truncates its partial products into the input format, which wraps here.
- `fft_corr` is the simple pipeline (A: 2 FFT + 1 IFFT). The single-FFT design (B) is an exercise on
  the page, and the scheduled shared units (C) a remark.
- `fft_corr` is command-response, with the command and data in-band on one 256-bit input stream (x and
  y side by side), and one tag per frame, written after the frame.
- The page has a Mermaid diagram of the tasks and channels.
- Copies for identical blocks are numbered automatically; the user writes nothing.
- `ConjMult` stays in the example.
