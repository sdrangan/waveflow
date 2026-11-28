"""The RTL gate of a kernel on port B of a BRAM window (``plans/bram_window_port_b.md``, Stage 3).

``examples/bram_ring`` through the system flow, at RTL: the ring writer (csynth'd by Vitis HLS 2025.1
for ``xczu48dr`` at 4 ns) writes blocks into ``n_banks`` BRAM windows through their **port B** -- its
``mode=bram`` ports wired by the system top to each window memory's port B -- while a ``MemRStream``
reads them back over AMD's ``axi_crossbar`` through **port A**, the windows' slave-adaptor leaf.  One
bank of 512 bits and four of 128 (the emitter example's banked ring); each with ``mm_bram_port`` and
with the full-rate ``mm_bram_port_pipe`` on port A.  Every run is traced (the device's sub-top).

* ``blocks``: every word read back over the bus equals what was written through port B, at RTL (the
  scenario's own words) and in pysim (``compare``: the RTL's recordings equal pysim's); the responses,
  a refusal among them; the last word's cycle pinned (xsim 2025.1);
* the hazard scan of the same run is empty, and the deliberate ``collision`` run's is not -- its
  collisions on the words it aimed at -- so the empty one means something;
* Vitis scales the ``bram`` ports' addresses by the shift the system top undoes, read from the RTL it
  emitted, and the write loop runs at II=1.

Run: ``pytest tests/examples/test_bram_ring_xsi.py -m xsi`` (Vivado's xsim, and Vitis HLS for the
writer's and the reader's csynth at 128 and 512 bits the first time).
"""
from __future__ import annotations

import json
import re

import numpy as np
import pytest

from examples.bram_ring.bram_ring import COLLISION_REGION, check_outputs, chunks
from examples.bram_ring.bram_ring import SCENARIOS as SCENARIO_FNS
from examples.bram_ring.bram_ring_build import (
    LEAVES,
    build_dag,
    root_of,
    trace_of,
    width,
    work_of,
)
from waveflow.build.build import BuildConfig

BANKS = (1, 4)
PAIRS = [(nb, leaf) for nb in BANKS for leaf in LEAVES]

#: The cycle the reader's last word reached its sink in ``blocks``, xsim 2025.1 (Vitis HLS 2025.1,
#: ``xczu48dr`` at 4 ns), recorded 2026-11-28.  Exact, not a bound: a cycle count that moves is a
#: behaviour change -- a regression or an improvement worth re-recording.  The first word arrives at the
#: same cycle with either leaf (45 at one bank, 287 at four); the full-rate leaf then reads a word a
#: cycle within a burst where ``mm_bram_port`` takes two.
WANT_LAST_CYCLE: dict[tuple[int, str], int] = {
    (1, "mm_bram_port"): 221, (1, "mm_bram_port_pipe"): 162,
    (4, "mm_bram_port"): 2683, (4, "mm_bram_port_pipe"): 1792,
}


@pytest.fixture(scope="module")
def runs():
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for nb in BANKS:
        dag, prefixes = build_dag(nb)
        for (leaf, scenario), p in prefixes.items():
            through = "compare" if scenario == "blocks" else "system_xsi"
            res = dag.run(BuildConfig(root_dir=root_of(nb), params={}), through=f"{p}{through}")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}{through}: {bad}")
            out[(nb, leaf, scenario)] = work_of(nb, leaf, scenario)
    return out


def _bundle(work, name: str, nb: int) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / name)
    k = chunks(nb)
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, k) for b in bursts])
            if bursts else np.zeros((0, k), dtype=np.uint64))


@pytest.mark.xsi
@pytest.mark.parametrize("nb,leaf", PAIRS)
def test_what_port_b_wrote_port_a_reads_back_bit_exact(runs, nb, leaf):
    """Every word, in RTL against the scenario, and pysim's recordings against the RTL's."""
    work = runs[(nb, leaf, "blocks")]
    sc = SCENARIO_FNS["blocks"](nb)
    check_outputs(_bundle(work, "resp", nb), _bundle(work, "out", nb), sc, nb, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    last = int(np.fromfile(work / "xsi_run" / "vectors" / "out" / "cycles.bin", dtype="<u8")[-1])
    print(f"{nb} bank(s), {leaf}: the last word read at cycle {last} (xsim 2025.1)")
    assert last == WANT_LAST_CYCLE[(nb, leaf)], (
        f"the last word read landed at cycle {last}, the gate expects "
        f"{WANT_LAST_CYCLE[(nb, leaf)]}: a behaviour change, a regression or an improvement")


@pytest.mark.xsi
@pytest.mark.parametrize("nb,leaf", PAIRS)
def test_the_normal_run_has_no_hazard(runs, nb, leaf):
    """Each block is read only after it is written (the read is forwarded after the block): no cycle
    in which port A touches the word port B is writing."""
    from waveflow.utils.bram_trace import describe, find_read_during_write

    vcd, manifest = trace_of(nb, leaf, "blocks")
    assert len(manifest["memories"]) == nb
    hz = find_read_during_write(vcd, manifest)
    assert not hz, f"the normal scenario collided: {describe(hz)}"


@pytest.mark.xsi
@pytest.mark.parametrize("nb,leaf", PAIRS)
def test_a_deliberate_collision_is_seen(runs, nb, leaf):
    """**The positive control** for the clean scan above: reads forwarded before their block, into the
    words being written, at a moving offset.  Collisions found, and only in the region aimed at
    (the first ``COLLISION_REGION`` words of each bank)."""
    from waveflow.utils.bram_trace import describe, find_read_during_write

    vcd, manifest = trace_of(nb, leaf, "collision")
    hz = find_read_during_write(vcd, manifest)
    print(f"{nb} bank(s), {leaf}: {describe(hz)}")
    assert hz, ("the deliberate collision produced no detected hazard: either the read stopped "
                "meeting the write, or the scan is bound to nets that no longer carry the condition. "
                "Until this fails when it should, the clean scan is not evidence.")
    assert all(0 <= h.addr < COLLISION_REGION for h in hz), (
        f"{describe(hz)} -- but the scenario collides in words 0..{COLLISION_REGION - 1}: a hazard "
        f"elsewhere is the scan mis-binding an address, not the design colliding.")
    # ...and the collision run's responses are all there (it ran to the end)
    sc = SCENARIO_FNS["collision"](nb)
    check_outputs(_bundle(runs[(nb, leaf, "collision")], "resp", nb), None, sc, nb, where="XSI: ")


@pytest.mark.xsi
@pytest.mark.parametrize("nb", BANKS)
def test_vitis_scales_the_bram_address_by_the_shift_the_top_undoes(runs, nb):
    """``Addr_A`` is a byte address: the RTL Vitis emitted shifts the word index by ``log2(W/8)``, and
    the system top's ``>> shift`` must be that number."""
    from waveflow.build.wrapper_gen import _bram_addr_shift

    vdir = root_of(nb) / f"bram_ring_{nb}b_proj" / "solution1" / "syn" / "verilog"
    shifts = set()
    for p in vdir.glob("*.v"):
        shifts.update(int(m) for m in re.findall(r"Addr_A_local = \w+_Addr_A_orig << 32'd(\d+);",
                                                 p.read_text(encoding="utf-8")))
    assert shifts == {_bram_addr_shift(width(nb))}, (vdir, shifts)


@pytest.mark.xsi
@pytest.mark.parametrize("nb", BANKS)
def test_the_write_loop_runs_a_word_a_cycle(runs, nb):
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops

    rdir = root_of(nb) / f"bram_ring_{nb}b_proj" / "solution1" / "syn" / "report"
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_Pipeline_write_block_csynth.xml")]
    assert len(mods) == 1, mods
    assert module_loops(rdir, mods[0]) == ["write_block"]
    assert loop_pipeline_ii(rdir, mods[0], "write_block") == 1
