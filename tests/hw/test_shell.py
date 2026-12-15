"""tests/hw/test_shell.py -- the calibration shell (``waveflow.hw.shell``, ``harness(..., context="internal")``).

A stage calibrated at its own top's ports is not timed as it runs inside a composite (internal FIFOs,
another word type): ``plans/ssr_fft_platform_ledger.md`` Stage 4.  These tests hold, without a toolchain:

* the shell has the module's ports (names, widths, framing), its build parameters and its scenario, and
  the system flow's rebuild (``type(m)(**build_params(m))``) makes it again;
* its generated top puts the module behind internal ``framed_word`` FIFOs, a ``StreamPass`` at each port;
* a harness in the shell runs the module's workload to the module's golden;
* a record says where it was measured (``phase_context``), a module loads the one measured where it sits
  and falls back to the other, and a cached calibration is not taken across contexts.
"""
from __future__ import annotations

import re

import numpy as np
import pytest

from examples.stream_kernel.stream_kernel import PolyKernel
from waveflow.build.build import BuildDag
from waveflow.build.composite_gen import composite_top_spec, render_top
from waveflow.build.phase_calib import PhaseCalibCachedStep, add_calib_steps, timed_modules
from waveflow.calib.phases import phase_context, phase_record, scenario_digest, stored_phases
from waveflow.calib.record_store import ModuleStore
from waveflow.hw.harness import harness
from waveflow.hw.hw_module import build_params, kernel_name
from waveflow.hw.shell import ModuleShell, shell_of
from waveflow.simulation.simulation import Simulation
from waveflow.streams.passthru import StreamPass


def _shell(**kw):
    S = shell_of(PolyKernel)
    return S(name=S.cpp_kernel_name, sim=Simulation(), **kw)


def test_the_shell_has_the_modules_ports_and_parameters():
    s = _shell()
    m = PolyKernel(name="poly", sim=Simulation())
    assert issubclass(type(s), ModuleShell) and type(s) is shell_of(PolyKernel)      # made once
    assert kernel_name(s) == f"{PolyKernel.cpp_kernel_name}_shell"
    assert [n for n, _ in s.boundary] == [n for n, _ in m.boundary]
    for (n, outer), (_n, ep) in zip(s.boundary, m.boundary):
        assert outer.bitwidth == ep.bitwidth and type(outer) is type(ep)
    assert set(build_params(s)) == set(build_params(m))
    again = type(s)(name="again", sim=Simulation(), **build_params(s))           # the system flow's rebuild
    assert [n for n, _ in again.boundary] == [n for n, _ in s.boundary]


def test_the_shells_top_puts_the_module_behind_internal_fifos():
    """The module's task reads and writes ``fifo_<port>`` channels of framed words; a pass at each port
    converts between them and the top's AXI-Stream ports."""
    s = _shell()
    src = render_top(composite_top_spec(s, width=64,
                                        port_widths={n: int(ep.bitwidth) for n, ep in s.boundary}))
    for n, _ep in s.boundary:
        assert f"fifo_{n}" in src
    assert len(re.findall(r"stream_pass(?:_raw)?_task<", src)) == len(s.boundary)
    assert all(isinstance(p, StreamPass) for p in s.passes.values())


def test_the_shell_runs_the_modules_workload_to_its_golden():
    sysm = harness(PolyKernel, workload="test", context="internal")
    assert type(sysm.dut()) is shell_of(PolyKernel) and sysm.context == "internal"
    sysm.run()
    gold = sysm.golden_outputs()
    assert gold
    for port, want in gold.items():
        got = [np.asarray(b, dtype=np.uint64).reshape(-1) for b in sysm.stand_ins[port].words]
        assert len(got) == len(want), port
        for g, w in zip(got, want):
            np.testing.assert_array_equal(g, np.asarray(w, dtype=np.uint64).reshape(-1))


def test_a_harness_takes_only_known_contexts():
    with pytest.raises(ValueError, match="context"):
        harness(PolyKernel, context="pins")


def test_the_context_is_where_the_module_sits():
    assert phase_context(harness(PolyKernel).dut()) == "ports"
    inner = harness(PolyKernel, context="internal").dut().inner
    assert phase_context(inner) == "internal"


#: A fit as fit_phase reports it, with the number to tell the records apart.
def _fits(n: float) -> dict:
    return {"samples": {"latency": {"params": {"intercept": n, "nwords": 0.0},
                                    "train": [({"nwords": 8}, n, n)], "holdout": []},
                        "fill_time": {"params": {"intercept": -1.0, "nwords": 1.0},
                                      "train": [({"nwords": 8}, 7.0, 7.0)], "holdout": []}},
            "status": {"status_time": {"params": {"intercept": 4.0}, "train": [({}, 4.0, 4.0)],
                                       "holdout": []}}}


def _file(store, module, n: float, context: str, workload: str = "w"):
    rec, ident = phase_record(module, _fits(n), workload=workload, context=context)
    store.append(rec, identity=ident)


def _latency(module, store_dir) -> float:
    ph = module.samp_phase
    ph.calib_dir, ph._models = store_dir, None
    return ph.predict(nwords=8)["latency"]


def test_a_module_loads_the_record_measured_where_it_sits(tmp_path):
    """Two records of one module, one per context: the kernel alone loads the ports one, the module in a
    shell the internal one -- whichever is newer."""
    store = ModuleStore(tmp_path)
    alone = harness(PolyKernel).dut()
    _file(store, alone, 30.0, "internal")
    _file(store, alone, 20.0, "ports")
    assert _latency(alone, tmp_path) == 20.0
    assert _latency(harness(PolyKernel, context="internal").dut().inner, tmp_path) == 30.0
    assert stored_phases(store, alone, context="internal").payload["context"] == "internal"


def test_with_only_one_context_measured_a_module_takes_that_one(tmp_path):
    """Calibrated one way only (every record before contexts was at ports): still loaded, as before."""
    store = ModuleStore(tmp_path)
    _file(store, harness(PolyKernel).dut(), 20.0, "ports")
    assert _latency(harness(PolyKernel, context="internal").dut().inner, tmp_path) == 20.0


def test_a_cached_calibration_is_not_taken_across_contexts(tmp_path):
    """The shell plays the module's scenario byte for byte, so its digest is the module's: a record of
    the module at its own ports must not stand in for the shell's calibration."""
    store = ModuleStore(tmp_path / "s")
    sysm = harness(PolyKernel, workload="calib", context="internal")
    wl = sysm.calibration_workload().system
    digest = scenario_digest(wl)
    (inner,) = timed_modules(wl)
    _file(store, harness(PolyKernel).dut(), 20.0, "ports", workload=digest)
    dag = BuildDag()
    step = add_calib_steps(dag, harness(PolyKernel, workload="calib", context="internal"),
                           work_dir=tmp_path / "w", store=store)
    assert not isinstance(step, PhaseCalibCachedStep)
    _file(store, inner, 30.0, "internal", workload=digest)
    dag2 = BuildDag()
    step2 = add_calib_steps(dag2, harness(PolyKernel, workload="calib", context="internal"),
                            work_dir=tmp_path / "w", store=store)
    assert isinstance(step2, PhaseCalibCachedStep)


def test_passes_of_one_function_take_copies_of_their_own():
    """Two inbound ports of one width would be one ``stream_pass_task`` instance twice: the shell numbers
    them, so the trace manifest names every pass (no ``_U0`` / ``_U1`` guess)."""
    from waveflow.build.composite_gen import composite_top_spec
    from examples.os_filterbank.os_filterbank import OsFront

    sh = shell_of(OsFront)(name="os_front_shell", sim=Simulation(), ch=0)
    spec = composite_top_spec(sh, width=128)
    keys = [(t.task_fn, t.template_args) for t in spec.tasks]
    assert len(set(keys)) == len(keys)
    assert any(t.template_args[1] == 1 for t in spec.tasks if t.task_fn.startswith("stream_pass"))
    spec.trace_manifest()             # raises on two tasks of one body
