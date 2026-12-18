"""Every generated system top of the repository's examples is byte-identical
(``plans/bram_window_port_b.md``, the first gate).

``system_top`` learns to wire a kernel's ``bram`` port to port B of a BRAM window of its device, and a
window with no kernel on it to keep port B tied idle.  Every design that has no such window must render
exactly as before: the same Verilog (each top and its sub-tops), the same instance parameters in the
inventory, the same trace scopes and hazard manifests -- so the same RTL, the same cycle counts at
every XSI gate, the same waveforms scanned.  The cases are every system an example's build DAG holds
(each ``SystemRtlStep``, as ``--through system_rtl`` would render it, probes included) and the BRAM
window fixtures' (``waveflow.calib.fixtures.bram_window`` / ``bram_window_contention``); the digests
were taken on ``origin/main`` (``f4c0c798``) before the change, in a worktree of its own.

A digest that moves is a change to generated RTL.  If that change is deliberate, re-record with
``python -m tests.build.test_system_top_unchanged --write`` and say why in the commit; never to make
this test pass.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest

DIGESTS = Path(__file__).resolve().parent / "golden" / "system_top_unchanged.json"

#: ``(module, build_dag kwargs)``: every example build DAG with systems in it that builds without
#: tools (``build_dag()`` constructs the steps; nothing runs).
EXAMPLE_DAGS = [
    ("examples.block_eq.block_eq_build", {}),
    ("examples.cg_pool.cg_pool_build", {}),
    ("examples.fir_block.fir_block_system_build", {}),
    ("examples.interleaver.interleaver_inband_system_build", {}),
    ("examples.markov.markov_build", {}),
    ("examples.markov.markov_build", {"probes": True}),
    ("examples.mem_copy.mem_copy_system_build", {}),
    ("examples.mm_fir.mm_fir_build", {}),
    ("examples.mm_fir.mm_fir_build", {"probes": True}),
    ("examples.os_filterbank.os_filterbank_build", {}),
    ("examples.rf_blk_delay.rf_blk_delay_system_build", {}),
    ("examples.rf_loopback.rf_dut_system_build", {}),
    ("examples.rf_loopback.rf_loopback_system_build", {}),
    ("tests.gates.rf_relayout.rf_relayout_system_build", {}),
    ("tests.gates.rf_repeat_play.rf_repeat_play_system_build", {}),
    ("tests.gates.rf_samp_buf_rx.rf_samp_buf_rx_system_build", {}),
    ("tests.gates.rf_samp_buf_tx.rf_samp_buf_tx_system_build", {}),
    ("examples.rf_shot_rx.rf_shot_rx_system_build", {}),
    ("examples.rf_shot_tx.rf_shot_tx_system_build", {}),
    ("examples.ring_stub.ring_stub_build", {}),
    ("examples.state_toy.state_toy_system_build", {}),
    ("examples.stream_kernel.stream_kernel_build", {}),
    ("examples.bram_access.bram_access_system_build", {"scenario": "zero"}),
    ("examples.bram_access.bram_access_system_build", {"scenario": "collision"}),
    ("examples.systolic.engine_harness", {}),
    ("examples.systolic.engine_mem_harness", {}),
]


def _fixture_dags():
    """The BRAM fixtures' systems: each window memory's calibration and check (both leaves, 128 and
    512 bits), and the contention runs (one reader on each leaf, two on the full-rate one)."""
    from waveflow.build.build import BuildDag
    from waveflow.calib.fixtures.bram_window import add_window_calibration
    from waveflow.calib.fixtures.bram_window_contention import add_contention

    out = {}
    for leaf in ("mm_bram_port", "mm_bram_port_pipe"):
        for dw in (128, 512):
            dag = BuildDag()
            add_window_calibration(dag, leaf, dw, work_dir="w", store_dir="s")
            out[f"bram_window/{leaf}/{dw}"] = dag
    for n, leaf in ((1, "mm_bram_port"), (1, "mm_bram_port_pipe"), (2, "mm_bram_port_pipe")):
        dag = BuildDag()
        add_contention(dag, n, leaf, 128, work_dir="w", store_dir=None)
        out[f"contention/{n}/{leaf}"] = dag
    return out


def _dags():
    out = {}
    for mod, kw in EXAMPLE_DAGS:
        key = ".".join(mod.split(".")[-2:]) + "".join(f"/{k}={v}" for k, v in sorted(kw.items()))
        out[key] = importlib.import_module(mod).build_dag(**kw)
    out.update(_fixture_dags())
    return out


def rendered() -> dict[str, str]:
    """``{case: text}``: each system's top, sub-tops, inventory parameters, trace scopes and hazard
    manifests."""
    from waveflow.build.system_dag import SystemRtlStep

    out: dict[str, str] = {}
    for key, dag in _dags().items():
        for step in dag._steps:
            if not isinstance(step, SystemRtlStep):
                continue
            spec, case = step.spec, f"{key}/{step.name}"
            out[f"{case}/top"] = spec.render_verilog(step.probes)
            for sub in spec.subs:
                out[f"{case}/sub/{sub.name}"] = spec.render_sub_verilog(sub.name, step.probes)
            out[f"{case}/inventory"] = json.dumps(
                [(i.path, i.module, i.kind, i.params, i.ties) for i in spec.instances()],
                sort_keys=True, default=str)
            out[f"{case}/trace"] = json.dumps([spec.trace_scopes(), spec.trace_scopes(bus=True)])
            out[f"{case}/hazards"] = json.dumps(spec.hazard_manifests(), sort_keys=True)
    return out


def digests() -> dict[str, str]:
    return {k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in sorted(rendered().items())}


def test_every_system_top_is_byte_identical():
    want = json.loads(DIGESTS.read_text(encoding="utf-8"))
    got = digests()
    assert sorted(got) == sorted(want), (
        f"the case list changed (missing {sorted(set(want) - set(got))[:5]}, new "
        f"{sorted(set(got) - set(want))[:5]}): re-record deliberately (see the docstring)")
    moved = [k for k in sorted(want) if got[k] != want[k]]
    assert not moved, f"generated system RTL moved: {moved}"


def test_the_cases_cover_the_shapes():
    """Enough systems, and among them every shape a window's lowering touches: a wrapped kernel with
    its hazard manifest, a memory slot with its port B tied, a device adaptor, a pipelined leaf."""
    r = rendered()
    tops = [k for k in r if k.endswith("/top")]
    assert len(tops) >= 60, len(tops)
    assert any('"memories"' in v and "bram_t2p" in v for k, v in r.items() if k.endswith("/hazards"))
    assert any("wire [31:0] mem_b_addr = 0" in v or "_b_addr = 0;" in v for v in r.values())
    assert any("axi_slave_front" in v and "mm_queue_in" in v for v in r.values())
    assert any("mm_bram_port_pipe" in v for v in r.values())


if __name__ == "__main__":
    if "--write" in sys.argv:
        DIGESTS.parent.mkdir(parents=True, exist_ok=True)
        DIGESTS.write_text(json.dumps(digests(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {DIGESTS} ({len(digests())} cases)")
    else:
        pytest.main([__file__, "-q"])
