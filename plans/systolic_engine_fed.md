# Plan: `SystolicEngine` fed at its compute rate -- wide input words, a Gram matrix read once, long panels

**Status: READY for the lab machine, 2026-11-29**, after `plans/aoa_devices_rtl.md` (its Part F), before
`plans/aoa_wide_ring_calib.md`. Written in the cloud planning session from Part D's Record.

**For the agent picking this up:** the same rules as `plans/bram_window_port_b.md`: a new branch from
`origin/main` (`lab/engine-fed`), commit and push after each stage, no merge or PR unless asked, the venv,
the tool version (2025.1) next to every number, at most two hypotheses before stopping, never loosen a
tolerance. This extends a framework block: follow `AGENTS.md` (a bit-exact model, the pysim module, the HLS
bodies, tests, the guide page) and the engine's own plan, `plans/systolic_characterization.md`.

## Why

Part D measured the engine on the emitter's search -- the Gram matrix (`MUL_AH`, 16 x 16 from 256 samples)
and the scan (`MUL`, 16 x 256) -- at **5,160 cycles a search** back to back at 16 x 16, against the 598 its
array's tiles need. The engine is **bound by its input**:

1. **words of at most 128 bits**: the Gram matrix's two 256 x 16 operands are 2,048 words before its last
   panel can finish;
2. **both operands of the Gram matrix streamed**, though they are the same block (`Aᴴ A`);
3. **16-row panels** (`Kmax = 16`), each with its fixed handoffs: 16 panels for the Gram matrix, about 265
   cycles each.

What it costs the design (`docs/examples/aoa_detect/results.md`, pysim, the timing workload, one 512-bit
bank, catch-up):

- at half the part, two 16 x 16 units lose **0%** of the emitters with the engine fed at its compute rate;
  with the engine as built they lose **68%**;
- even four 16 x 16 units, the whole part, lose 2.5 to 3.5%, with a p99 of 9 to 17 blocks.

## What to build

Three extensions, each optional (a parameter), each keeping today's engine unchanged by default:

1. **Wide input words**: `word_bits` 256 and 512, the loaders taking `word_bits / lane_bits` elements a
   word into their banks. The ring delivers a block at 512 bits (256 words for 16 antennas).
2. **The Gram matrix read once**: `MUL_AH` with `B = A` (a flag on the command, or an op `GRAM`; say
   which), one operand burst on `s_in` feeding both loaders. The bit-exact model is `matmul(A, A,
   adjoint=True)`.
3. **Long panels**: `Kmax` up to 256, so the Gram matrix is one panel, and its buffers sized for it.
   State the buffers' BRAM.

Each with: the bit-exact model (`waveflow/linalg/matmul.py`, unchanged in substance), the pysim module
(`systolic_engine.py`'s loaders and core), the HLS bodies (`waveflow/build/systolic_engine_*_task.h`), the
tests (`tests/linalg/`), the guide page (`docs/guide/dsp/systolic/systolic_engine.md`), and the cost
model's points.

## Gates

| Gate | What | Marker |
|---|---|---|
| Unchanged by default | every existing engine test, csim and XSI gate; every generated top byte-identical | fast, `-m vitis`, `-m xsi` |
| Each extension bit-exact | csim and RTL against `matmul`, at 8 x 8 and 16 x 16 | `-m vitis`, `-m xsi` |
| The search, fed | Part D's `aoa_pair` (Gram, scan, twice) at 16 x 16 with all three: each command's end at RTL; **target a search in about 600 to 1,200 cycles** (the tiles' 598, the fill, the input at 512 bits); pysim within a few percent | `-m xsi` |
| Timing closure | csynth at 4 ns with each extension, 16 x 16; DSP, LUT, FF, BRAM | `-m vitis` |
| Calibrated | the engine's cost model and timing records at the new points, filed | `-m vitis` |

If the target is missed, record where the cycles go (the input, the panel handoffs, the drain) and stop
there with the measurement: that is what the design needs to know.

## Then

Part D's unit (`plans/aoa_devices_rtl.md`, *Then the unit itself*) on the fed engine, and Part E's
stand-in replaced by it; `units.ENGINE_AS_BUILT_CYCLES` gains the fed engine's measured search.

## Read first

- `plans/aoa_devices_rtl.md`, Part D's Record; `examples/systolic/aoa_points.py` and `.json`
- `waveflow/linalg/systolic_engine.py`, `waveflow/linalg/matmul.py`, `waveflow/build/systolic_engine_*_task.h`
- `plans/systolic_characterization.md`, `docs/guide/dsp/systolic/systolic_engine.md`
- `tests/examples/test_aoa_engine_map.py` (the search's mapping onto the engine)
