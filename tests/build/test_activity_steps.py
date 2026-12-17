"""tests/build/test_activity_steps.py -- RTL activity lanes named from the kernel's own structure
(``plans/activity_trace.md`` Stage 2).

The mem_copy system runs in pysim with activity recorded; its kernel's real trace manifest is bound to a
stand-in waveform whose beats are written here channel by channel (a word a cycle, 100 cycles late, as
an RTL run after reset would be).  What is checked is the wiring the step derives with nothing named by
hand: each task endpoint to its internal channel or boundary port, framed into the messages pysim
logged; each task's firings; the RTL aligned to pysim; a word total that differs drawn but not framed.
No toolchain: the real waveform is the xsi-gated part.
"""
from __future__ import annotations

import numpy as np
import pytest

from waveflow.build.activity_steps import add_activity_step, kernel_rows
from waveflow.build.build import BuildDag
from waveflow.build.composite_gen import composite_top_spec
from waveflow.utils.activity import ActivityTrace
from waveflow.utils.trace import Firing

LATE = 100


@pytest.fixture(scope="module")
def run():
    from examples.mem_copy.mem_copy_system_build import system

    sysm = system()
    sysm.sim.record_activity()
    sysm.run()
    kernel = sysm.dut().sub_comps["tb_copier"]
    return sysm, kernel, composite_top_spec(kernel, width=64)


def _cyc(ep, t) -> int:
    """pysim time (seconds) in cycles of the kernel's clock."""
    return round(t * ep.comp.clk.freq)


def _beats(ep) -> np.ndarray:
    """A word a cycle from each logged transfer's first beat, LATE cycles later."""
    return np.concatenate([np.arange(_cyc(ep, f), _cyc(ep, f) + int(n)) + LATE
                           for _i, f, _l, n, _s in ep.xfer_log])


class _Bound:
    """The kernel's real manifest, its handshakes answered from the pysim logs of the endpoint that
    owns each end -- named here, independently of the step's own mapping."""

    def __init__(self, kernel, top, drop_one=False):
        self.manifest = top.trace_manifest()
        seq, r, w = (kernel.sub_comps[n] for n in ("tb_copier_seq", "tb_copier_r", "tb_copier_w"))
        self.fifo = {("cmd", "write"): seq.cmd_out, ("cmd", "read"): r.s_cmd,
                     ("copy_data", "write"): r.m_out, ("copy_data", "read"): w.s_in}
        self.port = {"s_cmd_TVALID": seq.s_cmd, "s_done_TVALID": w.m_done}
        self.tasks = {t.inst_name: sub for t, sub in zip(top.tasks, (seq, r, w))}
        self.drop_one = drop_one

    def fifo_beats(self, ch, side):
        b = _beats(self.fifo[(ch, side)])
        return b[:-1] if self.drop_one and (ch, side) == ("copy_data", "read") else b

    def _handshakes(self, valid, ready):
        return _beats(self.port[valid])

    def component_firings(self, inst):
        sub = self.tasks[inst]
        ends = [round(t * sub.clk.freq) + LATE for t, _s in sub._firing_ends]
        return tuple(Firing(j, e - 1, e) for j, e in enumerate(ends))


def test_every_task_endpoint_is_read_from_its_own_channel_or_port(run):
    _sysm, kernel, top = run
    rows, unframed, firings = kernel_rows(_Bound(kernel, top), kernel, top)
    assert not unframed
    names = {"tb_copier_seq_s_cmd", "tb_copier_seq_cmd_out", "tb_copier_r_s_cmd", "tb_copier_r_m_out",
             "tb_copier_w_s_in", "tb_copier_w_m_done"}
    assert set(rows) == names                      # the m_axi ports are not message streams
    for name in names:
        ep = next(e for m in kernel.sub_comps.values() for e in m.endpoints.values() if e.name == name)
        assert [r[3] for r in rows[name]] == [r[3] for r in ep.xfer_log]          # framed as pysim
        assert [r[1] for r in rows[name]] == [_cyc(ep, f) + LATE for _i, f, _l, _n, _s in ep.xfer_log]
    assert set(firings) == {"mem_copy_dut.tb_copier.seq.firing", "mem_copy_dut.tb_copier.r.firing",
                            "mem_copy_dut.tb_copier.w.firing"}


def test_the_rtl_trace_lines_up_with_pysim(run):
    sysm, kernel, top = run
    rows, _u, firings = kernel_rows(_Bound(kernel, top), kernel, top)
    py = ActivityTrace.from_sim(sysm.sim)
    modules = [o for o in sysm.sim._sim_objs if hasattr(o, "endpoints")]
    rtl = ActivityTrace.from_rtl_rows(modules, rows, clock_hz=py.clock_hz, firings=firings)
    assert "mem_copy_dut.tb_copier.r.m_out" in rtl.paths
    aligned = rtl.aligned_to(py)
    lane = "mem_copy_dut.tb_copier.seq.s_cmd"
    assert aligned.lane(lane).spans[0][0] == py.lane(lane).spans[0][0]
    # every RTL lane has its pysim twin under the same path
    assert set(rtl.paths) <= set(py.paths)


def test_a_word_total_that_differs_is_not_framed(run):
    _sysm, kernel, top = run
    rows, unframed, _f = kernel_rows(_Bound(kernel, top, drop_one=True), kernel, top)
    assert "tb_copier_w_s_in" in unframed and "tb_copier_w_s_in" not in rows


def test_the_step_needs_a_traced_run():
    class Xsi:
        trace = False

    with pytest.raises(ValueError, match="trace=True"):
        add_activity_step(BuildDag(), Xsi())
