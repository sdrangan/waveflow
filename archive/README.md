# Archive

Retired examples and the code, tests and guide pages only they used, kept for reference. Nothing
here is maintained:

- pytest does not collect it (`testpaths = ["tests"]`), the wheel does not ship it, the site does not
  build it (`_config.yml` excludes `archive/`), and the knowledge tools do not index it;
- the code still names its old import paths (`waveflow.simdcore`, `examples.regmap`, ...), which no
  longer exist, so it does not run as it stands.

Each file sits at its original path under `archive/`: `archive/waveflow/simdcore/` was
`waveflow/simdcore/`. To bring one back, `git mv` it to that path and make its tests pass again.
Why each was retired, and what replaced it, is in `plans/guide_example_map.md`.

| archived | on | what replaced it |
|---|---|---|
| the SIMD core: `waveflow/simdcore/`, `waveflow/build/simdcore_core.h`, `examples/simdcore*`, its tests and the guide's `dsp/simdcore/` | 2026-12-19 | the vector unit (`waveflow/vecunit/`, `docs/guide/dsp/vecunit/`) |
| the Vitis BLAS `gemv` model: `waveflow/vitis_l1/gemv.py`, `fixed.py` and `tests/vitis_l1/gemv/` | 2026-12-19 | nothing: no module was ever built on it; the systolic engine is the library's matrix product |
| the vector multiply resource-model template: `examples/vecmult/`, its pages `docs/examples/vecmult/` and `tests/examples/test_vecmult.py`; and `MemArray` with it | 2026-12-19 | `fir_block` as the resource chapter's worked case; memory counted with plain calls to the device rules (`bram_estimate`, `fifo_blocks`, `lutram_luts`) in `DesignStructure`. Its 16 records are kept as data in `tests/fixtures/calib/zynq7020_vecmult/` for the integration-record tests |
