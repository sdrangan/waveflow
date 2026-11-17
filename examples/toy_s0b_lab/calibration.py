"""calibration.py -- what the simulator arm of the toy experiment is charged for its calibration
(``plans/toy_shared_memory.md`` section 3, *Calibration charge*; measured by S0b's L5 on the lab
machine, Vitis HLS / Vivado 2025.1, xczu48dr, 2026-11-17).

The tool-seconds of the runs a real PySim of the toy's parts needs, run by run as
``examples/dse_cg/calibration.py`` lists them: the crossbar's arbitration probes (L2), the memory's own
harness, the traced masters' csynth and the 40 traced burst-timing points (L3), and the syntheses a
resource model is fitted on (a subset of L4).  ``CONSERVATIVE_EXTRA`` is the rest of L4, charged only
in the conservative variant.  Generated from ``~/sundeep/toy/lab/L5.json`` (``l5_charge.py``); Python
rather than JSON because the repository ignores ``*.json``.
"""

from __future__ import annotations

#: ``(unit, what, seconds, source)``: charged.
CHARGED: list[tuple[str, str, float, str]] = [
    ('crossbar', 'IP generation (create_ip), 2x1 SAMD 64-bit (L1; the L2 SAMD probes reuse it)',
     26.3, 'logs/l1_events.jsonl: vivado gen_xbar.tcl span'),
    ('crossbar', 'IP generation (create_ip), 2x1 SASD 64-bit (L2)',
     26.7, 'logs/l2_events.jsonl: vivado gen_xbar.tcl span'),
    ('crossbar', "IP generation (create_ip), 2x1 SAMD 64-bit, the L3 system's (L3)",
     26.4, 'logs/l3test_events.jsonl: vivado gen_xbar.tcl span'),
    ('crossbar', 'arbitration probes, SAMD/blk (13 probes, traced): XSI build + run',
     10.8, 'L2.json rows/SAMD/blk: build.wall_s + run.wall_s'),
    ('crossbar', 'arbitration probes, SAMD/pipe (13 probes, traced): XSI build + run',
     10.5, 'L2.json rows/SAMD/pipe: build.wall_s + run.wall_s'),
    ('crossbar', 'arbitration probes, SASD/blk (13 probes, traced): XSI build + run',
     9.2, 'L2.json rows/SASD/blk: build.wall_s + run.wall_s'),
    ('crossbar', 'arbitration probes, SASD/pipe (13 probes, traced): XSI build + run',
     9.0, 'L2.json rows/SASD/pipe: build.wall_s + run.wall_s'),
    ('memory', "its own harness at rate 2 (dse_cg's calib script): RTL + pysim + fit",
     6.24, 'L3.json rows/memcal/r2: wall_s'),
    ('memory', "its own harness at rate 1 (dse_cg's calib script): RTL + pysim + fit",
     6.55, 'L3.json rows/memcal/r1: wall_s'),
    ('memory', 'mem_copy csynth at max burst 4 (the traced masters)',
     16.72, 'L3.json rows/hls/b4: vitis_run_s'),
    ('memory', 'mem_copy csynth at max burst 8 (the traced masters)',
     17.21, 'L3.json rows/hls/b8: vitis_run_s'),
    ('memory', 'mem_copy csynth at max burst 16 (the traced masters)',
     16.37, 'L3.json rows/hls/b16: vitis_run_s'),
    ('memory', 'mem_copy csynth at max burst 32 (the traced masters)',
     16.54, 'L3.json rows/hls/b32: vitis_run_s'),
    ('memory', 'burst timing traced at 40 points (banks x rate x burst x mapping): system flow through system_xsi (2x2 and 2x4 crossbar IPs included)',
     536.9, 'L3.json rows/point/*: flow.wall_s'),
    ('crossbar', 'resources 2x1 SAMD 64-bit: IP + synth + impl',
     143.1, 'L4.json rows/xbar/2x1/SAMD/d64: wall_s'),
    ('crossbar', 'resources 2x2 SAMD 64-bit: IP + synth + impl',
     158.5, 'L4.json rows/xbar/2x2/SAMD/d64: wall_s'),
    ('crossbar', 'resources 3x1 SAMD 64-bit: IP + synth + impl',
     158.5, 'L4.json rows/xbar/3x1/SAMD/d64: wall_s'),
    ('sample buffer', 'resources at depth 256: codegen + csynth + system_rtl + OOC synthesis',
     93.9, 'L4.json rows/rf/d256: wall_s + 15.34 s csynth in the first attempt (logs/l4_events.jsonl)'),
    ('sample buffer', 'resources at depth 1024: codegen + csynth + system_rtl + OOC synthesis',
     93.2, 'L4.json rows/rf/d1024: wall_s'),
    ('sample buffer', 'resources at depth 8192: codegen + csynth + system_rtl + OOC synthesis',
     93.3, 'L4.json rows/rf/d8192: wall_s'),
    ('MemRStream/MemWStream', 'resources at burst 4: OOC synthesis',
     94.7, 'L4.json rows/mc/b4: wall_s (its csynth is charged under memory)'),
    ('MemRStream/MemWStream', 'resources at burst 32: OOC synthesis',
     95.7, 'L4.json rows/mc/b32: wall_s (its csynth is charged under memory)'),
]

#: ``(unit, what, seconds, source)``: charged only in the conservative variant (the rest of L4).
CONSERVATIVE_EXTRA: list[tuple[str, str, float, str]] = [
    ('crossbar', 'resources 2x1 SASD 64-bit: IP + synth + impl',
     144.6, 'L4.json rows/xbar/2x1/SASD/d64: wall_s'),
    ('crossbar', 'resources 2x1 SAMD 128-bit: IP + synth + impl',
     177.9, 'L4.json rows/xbar/2x1/SAMD/d128: wall_s'),
    ('crossbar', 'resources 2x1 SASD 128-bit: IP + synth + impl',
     162.6, 'L4.json rows/xbar/2x1/SASD/d128: wall_s'),
    ('crossbar', 'resources 2x2 SASD 64-bit: IP + synth + impl',
     154.9, 'L4.json rows/xbar/2x2/SASD/d64: wall_s'),
    ('crossbar', 'resources 2x2 SAMD 128-bit: IP + synth + impl',
     159.9, 'L4.json rows/xbar/2x2/SAMD/d128: wall_s'),
    ('crossbar', 'resources 2x2 SASD 128-bit: IP + synth + impl',
     156.1, 'L4.json rows/xbar/2x2/SASD/d128: wall_s'),
    ('crossbar', 'resources 3x1 SASD 64-bit: IP + synth + impl',
     155.0, 'L4.json rows/xbar/3x1/SASD/d64: wall_s'),
    ('crossbar', 'resources 3x1 SAMD 128-bit: IP + synth + impl',
     160.8, 'L4.json rows/xbar/3x1/SAMD/d128: wall_s'),
    ('crossbar', 'resources 3x1 SASD 128-bit: IP + synth + impl',
     155.9, 'L4.json rows/xbar/3x1/SASD/d128: wall_s'),
    ('sample buffer', 'resources at depth 512: codegen + csynth + system_rtl + OOC synthesis',
     93.0, 'L4.json rows/rf/d512: wall_s'),
    ('sample buffer', 'resources at depth 2048: codegen + csynth + system_rtl + OOC synthesis',
     93.4, 'L4.json rows/rf/d2048: wall_s'),
    ('sample buffer', 'resources at depth 4096: codegen + csynth + system_rtl + OOC synthesis',
     93.3, 'L4.json rows/rf/d4096: wall_s'),
    ('MemRStream/MemWStream', 'resources at burst 8: OOC synthesis',
     95.9, 'L4.json rows/mc/b8: wall_s (its csynth is charged under memory)'),
    ('MemRStream/MemWStream', 'resources at burst 16: OOC synthesis',
     96.0, 'L4.json rows/mc/b16: wall_s (its csynth is charged under memory)'),
]

#: ``(unit, what, seconds or None, source)``: not charged, listed for the reader.
NOT_CHARGED: list[tuple[str, str, float | None, str]] = [
    ('traffic generator', 'not hardware: made up in S1, nothing to measure',
     None, ''),
    ('data-dependent stage', 'not hardware: made up in S1 (a sweep of the DUT stage would go here)',
     None, ''),
    ('tool rates', "L1's speed runs: they set the harness's charges, not a model's input",
     1232.0, 'L1.json rows/*/run/*, */build: wall_s'),
    ('development', 'the first memcal (failed: span too small), the L3 test point, the probes of the system flows before VIV was set',
     None, 'logs/l3.out, l3test.out, probe_*.log'),
]

#: The headline charge, tool-seconds (about 0.46 h).
CALIBRATION_S: float = round(sum(s for _, _, s, _ in CHARGED), 1)
#: Charging all of L4 (about 0.99 h).
CALIBRATION_S_CONSERVATIVE: float = round(CALIBRATION_S + sum(s for _, _, s, _ in CONSERVATIVE_EXTRA), 1)
