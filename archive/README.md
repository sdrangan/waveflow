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
| the emitter detector's earlier-study gates (C = 8): `tests/examples/test_aoa_{capture,check,controller,dut,dut_real}_xsi.py` (57 XSI gates) and `test_aoa_{capture,check,controller}_hls.py` (the C = 8 bodies under csim and csynth) | 2026-12-19 | the paper's C = 12 gates on the same bodies (`test_aoa_capture_c12`, `_capture_pool`, `_controller_c12`, `_readers_c12`, `_units_pool`, `_dut_pool`, `_dut_core_v2`); the earlier study's pages stay as a record. The code is shared and stays (`C` a parameter) |
| the studies' own RTL runs: `tests/examples/test_ltbf_cg_mem_dse_xsi.py` (9 gates) and `tests/examples/test_dse_cg_live.py` (1) | 2026-12-20 | each study's own command (`python -m studies.ltbf_cg_mem_dse.hw.build`, its DAG ending in `ltbf_compare`; `python -m studies.dse_cg.points`): a measurement is run by hand and recorded, not re-run on every check-in. The studies' tool-free tests stay |
