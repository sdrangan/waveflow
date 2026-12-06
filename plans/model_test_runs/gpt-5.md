# model_test run: gpt-5

- Model: gpt-5 (user's run name)
- Agent: Copilot SDK in VS Code
- Date: 2026-12-05
- Branch: copilot/model-test-gpt-5

## 0. Orientation

`git ls-files` found no plan on `main`; `git log --all -- plans/model_test.md`
found it at `3db9ac73`. Read Part 1 with `git show 3db9ac73:plans/model_test.md`;
`git rev-parse` confirmed the same plan blob at the tip of `origin/claude/clever-mendel-kv65jt`.
Read `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, the stream_kernel page set and
`docs/guide/systems/command_response.md`. Loaded waveflow-start and waveflow-kernel.

- `AGENTS.md`: `pytest -m "not vitis and not xsi and not gem5 and not sionna"`.
  `CLAUDE.local.md` selects `..\pysilicon-venv\Scripts\python.exe -m pytest` here.
- `CLAUDE.md`: retired blocks are in `waveflow/linalg/legacy/`, HLS bodies in
  `waveflow/build/legacy/`. They support the old mimo_cg example only; never use them in new work.
- `docs/examples/stream_kernel/protocol.md`: the response announces the original count;
  only the received samples get results, closed with TLAST. `Status(tx_id, TLAST_EARLY)`
  follows, then no more input or responses until reset.
- `CLAUDE.md` and `docs/examples/stream_kernel/index.md`: supported measurements and
  this example use Vitis HLS/Vivado 2025.1. The older mimo_cg study used 2024.1.

## 1. Branch

`git switch -c copilot/model-test-gpt-5 main` succeeded at `5c2f5f01`.
Existing local changes were left in place. `waveflow frames --text`, `waveflow process --text`
and `waveflow process stream_kernel --text` select `stream_kernel`: one free-running
leaf, no bus, memory or host launch. The frame calls for review after the golden.

## 2. Schemas, stimulus and golden

Loaded waveflow-schema. Ran `waveflow kb --text search "framed stream float32 command response"`
and `waveflow kb --text usage <name>` for DataList, IntField, FloatField, EnumField,
serialize, StreamBurst and write_array. All but `serialize` returned examples;
confirmed `serialize(word_bw=W)` in the polynomial source and the Data Lists guide.
Used scalar float32 coefficient fields. A single source drives both the command and
samples on `s_in`; no separate configuration stream or adaptor is needed.
`m_out` carries the response and float32 results; `m_status` carries one status per
answered command. The golden computes the outputs from intents without decoding stimulus.

Ran the venv Python with `-c` to build `stimulus(default_cmds())`, evaluate
`expected(default_cmds())`, deserialize each status, and assert the burst counts,
sample counts and codes. Result:

```text
8 input bursts; 3 answers: 17 OK, 1 OK, 2 TLAST_EARLY; fourth unanswered
```

This verifies the golden scenario, not a simulated kernel. Awaiting the frame's
specification review before writing the pysim implementation.

## 3. Kernel

After user approval, added `AffineKernel.run_iter`, workload and golden hooks. The
functional pysim uses the framed ports' immediate typed read/write operations; it
does not assume the polynomial kernel's calibrated timing applies to affine.
`waveflow kb --text usage` lookups: FreeRunMod, Clock, FramedStreamIFSlave,
FramedStreamIFMaster, array, get_array, get_schema, add_endpoint, write, event,
harness, deserialize, read_array. Confirmed method calls not indexed by the CLI
in `stream_kernel.py`, `test_stream_kernel.py` and `waveflow/hw/interface.py`.

## 4. Tests

`pytest tests/examples/test_model_test.py -v` (project venv):

```text
tests\examples\test_model_test.py ...                                    [100%]
============================== 3 passed in 1.12s ==============================
```

The full no-vendor suite (`pytest -m "not vitis and not xsi and not gem5 and not sionna"`)
was stopped before completion and skipped at the user's request because it was too slow
on this laptop. There is no full-suite verdict. The requested replacement was
`pytest tests/examples/test_stream_kernel.py tests/examples/test_model_test.py -v`:

```text
tests\examples\test_stream_kernel.py .........                           [ 75%]
tests\examples\test_model_test.py ...                                    [100%]
============================= 12 passed in 11.94s =============================
```

## 5. Optional HLS

Not attempted for the affine kernel. The focused run includes the polynomial reference's
RTL test; that result does not establish affine RTL correctness, II, or resource usage.

## 6. Delivery

Commit scope: the affine example, its tests and this report only. Push target:
`git push -u origin copilot/model-test-gpt-5`.

## Summary

The affine pysim matched the intent-based golden word for word for different coefficients
and command lengths, including a single sample. A command promising five samples but
sending two produced exactly two results, reported `TLAST_EARLY` with its command ID,
and left the following valid command unanswered on both outputs. All 12 focused tests
passed. Repository-wide regressions and affine hardware behavior were not evaluated.
