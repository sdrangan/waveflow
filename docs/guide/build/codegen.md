---
title: Code Generation Steps
parent: Build System
nav_order: 2
summary: "The four built-in steps that turn Python schema definitions into the C++ a Vitis kernel compiles against: the stream helpers, the memory-manager headers, a header pair per DataSchema, and packed-array helpers per element type (a scalar or a `DataList` record). The dependency wiring among them is automatic, but the stream helpers must be added first."
---

# Code Generation Steps

Waveflow ships five built-in build steps that generate the C++ headers and helpers a Vitis HLS kernel needs from Python schema definitions. All five are `Buildable` subclasses — the convenience base class for steps that write text-file outputs — and are imported from their respective modules:

| Step | Purpose | Module |
|---|---|---|
| `StreamUtilsStep` | Copy synthesizable + testbench stream helpers into the include directory | `waveflow.build.streamutils` |
| `MemMgrStep` | Copy memory-manager headers into the include directory | `waveflow.build.streamutils` |
| `ArithUtilsStep` | Copy the fixed-point and complex arithmetic headers into the include directory | `waveflow.build.streamutils` |
| `DataSchemaStep` | Generate the C++ header pair for one `DataSchema` class | `waveflow.hw.dataschema` |
| `ArrayUtilsStep` | Generate packed-array helpers for one element type (scalar or record) | `waveflow.hw.arrayutils` |

Each step is typically added once per design (or once per schema, in the case of `DataSchemaStep`), and the dependency wiring among them is automatic.

A second family copies the framework's hand-written `hls::task` bodies (`MemStreamStep`, the RF
buffer steps, `MemLockStep`); see [Framework task-body headers](#framework-task-body-headers).

---

## StreamUtilsStep

Copies the stream-helper C++ files into a chosen include directory. Every `DataSchemaStep` and `ArrayUtilsStep` depends on these headers, so `StreamUtilsStep` must be added to the DAG first.

```python
from waveflow.build.streamutils import StreamUtilsStep

dag.add(StreamUtilsStep(output_dir="include"))
```

| Parameter | Description |
|---|---|
| `output_dir` | Directory relative to `config.root_dir` where the headers are written. Defaults to `"."`. |

Outputs:
- `<output_dir>/streamutils_hls.h` — synthesizable AXI-stream types and serialization primitives.
- `<output_dir>/streamutils_tb.h` — testbench file I/O and JSON helpers.
- `<output_dir>/streamutils.cpp` — companion implementation file. Written **only** when `config.vitis_version_tuple() < (2025, 1)` or `config.vitis_version is None`. If a stale `streamutils.cpp` exists from an older build and the current Vitis version is ≥ 2025.1, the step deletes it.

---

## MemMgrStep

Copies the memory-manager helper headers. Use when a design needs the `memmgr` primitives. Independent of `StreamUtilsStep` — no auto-wiring between them.

```python
from waveflow.build.streamutils import MemMgrStep

dag.add(MemMgrStep(output_dir="include"))
```

| Parameter | Description |
|---|---|
| `output_dir` | Directory relative to `config.root_dir` where the headers are written. Defaults to `"."`. |

Outputs:
- `<output_dir>/memmgr.hpp`
- `<output_dir>/memmgr_tb.hpp`

---

## ArithUtilsStep

Copies the C++ twins of Waveflow's arithmetic toolkit (`waveflow.utils.fixputils`,
`waveflow.utils.complexutils`) into the include directory, so a kernel body that computes on fixed-point or
complex values gets the same headers in every design. Add a `StreamUtilsStep` to the same directory: the
headers include `streamutils_hls.h`.

```python
from waveflow.build.streamutils import ArithUtilsStep, StreamUtilsStep

dag.add(StreamUtilsStep(output_dir="include"))
dag.add(ArithUtilsStep(output_dir="include"))                                  # all three headers
dag.add(ArithUtilsStep(output_dir="include", headers=("complex_utils", "wf_cint")))  # complex only
```

| Parameter | Description |
|---|---|
| `output_dir` | Directory relative to `config.root_dir` where the headers are written. Defaults to `"."`. |
| `headers` | The headers to copy, by key: `"fixed_utils"`, `"complex_utils"`, `"wf_cint"`. Defaults to all three. `"complex_utils"` needs `"wf_cint"`, which it includes. |

Outputs (those named in `headers`):
- `<output_dir>/fixed_utils.hpp` — `fixed_utils::shift<N>(x)`, a scale of an `ap_fixed` / `ap_ufixed` by
  `2^N` that moves the binary point and keeps the bits (the twin of `fixputils.shift`).
- `<output_dir>/complex_utils.hpp` — `cmult`, `cmult3`, `cmult_sign`, `conj`, `cadd`, `csub`, `cshift<N>`,
  `cx_requantize<CXO, REQ>` (see [Complex arithmetic in HLS](../vectorization/hls/complex.md)).
- `<output_dir>/wf_cint.h` — the integer-inner complex struct.

---

## Framework task-body headers

A second family of steps copies **hand-written `hls::task` bodies** that ship with the framework. They
work like `MemMgrStep`: each copies fixed headers from `waveflow/build/` verbatim into the example's
include directory, because each example builds in its own tree and Vitis compiles against the files
beside its top. All of them live in `waveflow.build.streamutils`, take only `output_dir`, and have no
auto-wiring. Add the one whose module your design instantiates.

| Step | Writes | For | Documented with |
|---|---|---|---|
| `MemStreamStep` | `mem_r_stream_task.h`, `mem_w_stream_task.h`, their framed / done variants, `mem_seq_framed_task.h`, the `il_*` interleaver bodies | `MemRStream` / `MemWStream` and the generated load-compute-store | [Concurrent flow steps](../systems/rtl.md) |
| `RfSampBufStep` | `rf_samp_buf_{ingress,capture,loader,player}_task.h` | `RfSampBufRx` / `RfSampBufTx` (`waveflow/hw/rf_samp_buf.py`). Both directions ship together, because they share a geometry and a status vocabulary | [RF: choosing a buffer](../rf/choosing.md) |
| `RfTxStreamStep` | `rf_tx_loader_task.h`, `rf_tx_player_task.h`, `rf_circ_play_task.h` | `RfTxStream` (`waveflow/hw/rf_tx_stream.py`). This is a separate step from `RfSampBufStep` because the two designs' "too late" status codes deliberately differ | [Continuous sample buffer](../rf/rfstreambuf/index.md) |
| `RfShotBufStep`, `RfShotTxStep`, `RfPingPongStep` | the shot buffer's relayout, loader / player and ping-pong bodies | the RF shot buffer | [Shot buffer TX internals](../rf/rfshotbuf/tx_internal.md) |
| `MemLockStep` | `mem_lock.h` | the C++ half of `waveflow.hw.locked_mem`: the request / await / poll-and-grant moves of a memory lock. It carries no task body, and it includes the generated `mem_lock_cmd.h` / `mem_lock_resp.h` by plain name, so add a `DataSchemaStep` for `LOCK_SCHEMA_CLASSES` writing to the **same** `output_dir` | [Shot buffer TX internals](../rf/rfshotbuf/tx_internal.md) |

```python
from waveflow.build.streamutils import MemLockStep, RfTxStreamStep

dag.add(RfTxStreamStep(output_dir="include"))
dag.add(MemLockStep(output_dir="include"))
```

---

## DataSchemaStep

Generates a pair of C++ headers for one `DataSchema` class:

- `<include_dir>/<schema_name>.h` — synthesizable struct definition + serialization methods.
- `<include_dir>/<schema_name>_tb.h` — testbench file I/O and JSON helpers.

```python
from waveflow.hw.dataschema import DataSchemaStep

dag.add(DataSchemaStep(
    PolyCmdHdr,
    word_bw_supported=[32, 64],
    include_dir="include",
))
```

| Parameter | Description |
|---|---|
| `schema_cls` | The `DataSchema` subclass to generate headers for. |
| `word_bw_supported` | List of word widths (e.g. `[32, 64]`) to generate serialization methods for. |
| `include_dir` | Directory relative to `config.root_dir` where the headers are written. |
| `include_filename` | Override the default output filename (optional). |

### Dependency wiring

When added to a `BuildDag`, `DataSchemaStep` automatically:

1. Wires itself to the `StreamUtilsStep` already in the DAG (required — raises `ValueError` if none is found).
2. Wires itself to any `DataSchemaStep` instances for schema types it depends on (e.g. if `PolyCmdHdr` contains a `CoeffArray` field, it wires to the `DataSchemaStep` for `CoeffArray`).

The `#include` paths in the generated headers automatically point to the correct relative locations based on this wiring.

### Adding steps in dependency order

Schema dependencies must be added before the schemas that reference them. For the poly example:

```python
dag.add(StreamUtilsStep(output_dir="include"))

# Leaves first (no schema dependencies):
dag.add(DataSchemaStep(PolyErrorField,   word_bw_supported=[32, 64], include_dir="include"))
dag.add(DataSchemaStep(PolyCmdTypeField, word_bw_supported=[32, 64], include_dir="include"))
dag.add(DataSchemaStep(CoeffArray,       word_bw_supported=[32, 64], include_dir="include"))

# Containers next (PolyCmdHdr carries the CoeffArray):
dag.add(DataSchemaStep(PolyCmdHdr,  word_bw_supported=[32, 64], include_dir="include"))
dag.add(DataSchemaStep(PolyRespHdr, word_bw_supported=[32, 64], include_dir="include"))
```

If a `SCHEMA_CLASSES` list is already ordered correctly (leaf types first), the list-comprehension form is concise:

```python
schema_steps = [
    dag.add(DataSchemaStep(cls, word_bw_supported=WORD_BW_SUPPORTED, include_dir="include"))
    for cls in SCHEMA_CLASSES
]
```

### include_dir vs. class-level include_dir

The step-level `include_dir` takes precedence over any `include_dir` class attribute on the schema. The recommended pattern is to **not** set `include_dir` on the schema class — keep the schema free of build-system concerns and specify the location per-step:

```python
# Preferred: schema class has no include_dir
class PolyCmdHdr(DataList):
    elements = { ... }

# include_dir is specified at the step level
dag.add(DataSchemaStep(PolyCmdHdr, word_bw_supported=[32, 64], include_dir="include"))
```

---

## ArrayUtilsStep

Generates packed-array helper headers for one element type: a scalar, a `ComplexField`, or a `DataList` record. The output provides C++ functions for reading and writing arrays of that type across AXI streams and arrays at every supported word width.

```python
from waveflow.hw.arrayutils import ArrayUtilsStep

dag.add(ArrayUtilsStep(Float32, [32, 64]))
```

| Parameter | Description |
|---|---|
| `elem_type` | A `DataSchema` subclass for the element type (e.g. `Float32`, `PixelField`, a `DataList`). |
| `word_bw_supported` | List of word widths to generate helpers for. |

Outputs:
- `<elem_type.include_dir>/<name>_array_utils.h` — synthesizable helpers.
- `<elem_type.include_dir>/<name>_array_utils_tb.h` — testbench helpers.

The output directory comes from `elem_type.include_dir`, so the element-type specialization should include `include_dir` (unset, the headers land in the build root, which is not on csynth's include path):

```python
Float32 = FloatField.specialize(bitwidth=32, include_dir="include")
dag.add(ArrayUtilsStep(Float32, [32, 64]))
# writes to include/float32_array_utils.h
```

`ArrayUtilsStep` automatically wires itself to the `StreamUtilsStep` in the DAG.

### A `DataList` element

A record is an element like any other: `pf = word_bw // record_bw` records share a word, record 0 in
the low bits, each packed flat in its lane in `pack_to_uint`'s layout (the rule on
[Serialization](../schema/hls/serialization.md)), and the lane routines move `value_type` records.
The record's own header comes from its [`DataSchemaStep`](#dataschemastep) in the same DAG:

```python
dag.add(DataSchemaStep(Pair, word_bw_supported=[32, 64], include_dir="include"))
dag.add(ArrayUtilsStep(Pair, [32, 64]))      # include/pair_array_utils.h, value_type = Pair
```

A record wider than one of the word widths (`pf = 0`, one record over several words) moves through
the record's own stream methods, and its framed lane routines call the framed ones, so its
`DataSchemaStep` takes `framed=True`; without it, `ArrayUtilsStep` raises when it is added to the DAG.
The lane routines on records are checked against `write_array` by
[`tests/hw/test_arrayutils_datalist_elem.py`](../../../tests/hw/test_arrayutils_datalist_elem.py).

---

## A note on `Buildable` and rebuild semantics

All four steps above subclass `Buildable` rather than `BuildStep` directly. `Buildable` is the convenience base for steps whose output is "a fixed set of named text files written from string-valued generators." Practical implications for users:

- The DAG cannot mtime-skip Buildable steps — they re-run on every `dag.run()`. This is normally fine because writing a few small text files is cheap and deterministic, and downstream Vitis steps are still skipped on freshness if these outputs land unchanged. If you need finer control, force a single step with `force=["StreamUtilsStep"]` to trigger downstream cascade.
- Buildable steps wire their dependencies via a `resolve_deps()` hook rather than declared `consumes` lists. `DataSchemaStep` and `ArrayUtilsStep` use this to find the `StreamUtilsStep` in the DAG; you don't need to set anything up.

When to subclass `Buildable` vs `BuildStep`:

- `Buildable` is the right choice when the step writes a fixed set of text files generated as strings, has no in-memory artifacts to pass downstream, and doesn't depend on artifact values from prior steps.
- `BuildStep` (with explicit `consumes` / `produces`) is the right choice for anything else — steps that read upstream artifact values, produce in-memory results, mix file and object outputs, or want proper mtime-based freshness. See [Core Components](./corecomp.md#buildstep) for the API.

---

## Complete example

The full codegen sub-DAG for the poly accelerator:

```python
from waveflow.build.build import BuildConfig, BuildDag
from waveflow.build.streamutils import StreamUtilsStep
from waveflow.hw.arrayutils import ArrayUtilsStep
from waveflow.hw.dataschema import DataSchemaStep

def gen_vitis_code(example_dir, include_dir="include"):
    config = BuildConfig(root_dir=example_dir)
    dag = BuildDag()

    dag.add(StreamUtilsStep(output_dir=include_dir))

    schema_steps = [
        dag.add(DataSchemaStep(cls, word_bw_supported=[32, 64], include_dir=include_dir))
        for cls in [PolyErrorField, PolyCmdTypeField, CoeffArray, PolyCmdHdr, PolyRespHdr]
    ]

    dag.add(ArrayUtilsStep(Float32, [32, 64]))

    results = dag.run(config)
    return [results[step.name].artifacts["include"] for step in schema_steps]
```

In a larger build that also runs Vitis, this would typically be wrapped in a single `HlsGenIncludeStep(BuildStep)` so the codegen sub-DAG is one node in the outer pipeline — see the [Python Simulation Pattern](./python.md) and [Vitis Pattern](./vitis.md) pages for how that wrapping is done in practice.
