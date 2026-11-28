"""The wide ring in pysim (``examples/bram_ring/wide_ring.py``; ``plans/stream_width_and_views.md``).

A 512-bit sample input written across four 128-bit banks, read back over a 128-bit crossbar with the
register view and the adaptor's hole: every word the reader returns is checked against the scenario
(``HwSystem.run`` -> ``check_outputs``).  The RTL gate is ``tests/examples/test_wide_ring_xsi.py``.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.bram_ring.wide_ring import (
    N_BANKS,
    WideStat,
    edges_scenario,
    lane,
    payload,
    wide_ring_system,
    wide_ring_writer,
)

LEAVES = ("mm_bram_port", "mm_bram_port_pipe")
BANKS = (256, 4096, 16384)          # 4 KB, 64 KB and 256 KB banks


@pytest.mark.parametrize("leaf", LEAVES)
@pytest.mark.parametrize("bank_words", BANKS)
def test_every_word_read_back(bank_words, leaf):
    sysm = wide_ring_system(bank_words, leaf)
    sysm.run()                                     # check_outputs: responses and every word
    sc, lay = sysm.scenario, wide_ring_writer(bank_words, leaf).layout()
    got = np.concatenate(sysm.out_snk.words)
    assert got.shape == sc.want_out.shape
    # the bank's last word was written and read: lane b of the second block's last sample word
    last = payload(1, 32)[-1:]
    for b in range(N_BANKS):
        assert (np.asarray(sysm.device.views[f"ring{b}"].load(bank_words - 1))
                == lane(last, b)[0]).all()
    # the hole: both reads missed every view, and say where
    used = max(v.base + v.window for v in lay.views.values())
    assert [a for _t, _k, a in sysm.device.adaptor.errors] == [used, lay.span - 16]
    assert int(sysm.device.views["regs"].status().words) == 64


def test_the_scenario_reads_the_layout():
    """Its reads are where the layout puts the views: the status at the register view's status
    offset, the hole past the last view."""
    sc = edges_scenario(256)
    lay = wide_ring_writer(256).layout()
    stat = next(c for c in sc.cmds if int(c.rcount) == 1)
    assert int(stat.raddr) * 16 == lay["regs"].status_addr
    assert int(stat.rlen) == WideStat.nwords_per_inst(128)
    holes = [int(c.raddr) * 16 for c in sc.cmds if int(c.rcount) == 1][1:]
    assert holes == [max(v.base + v.window for v in lay.views.values()), lay.span - 16]
