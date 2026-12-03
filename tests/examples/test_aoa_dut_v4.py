"""The whole DUT at C = 12, five v4 designs at RTL against pysim (``plans/aoa_site_c12_rtl.md``, Part D).

``examples/aoa_detect/dut_v4.py`` runs each design through the system flow (Vitis HLS / xsim 2025.1,
``xczu48dr`` at 4 ns) on 500 blocks of the gated site -- about an hour and a half of xsim a design, five side
by side -- so the RTL runs are by hand (``python -m examples.aoa_detect.dut_v4 run``) and their measures are
the record (``examples/aoa_detect/dut_v4.json``, the plan's Part D).  These tests need no toolchain: the
designs are the plan's, each system assembles, and the study's model gives the recorded counts.

Design 5 was the study's one miscount until 2026-11-30: its model charged a ``LATE`` search the whole search,
where the unit skips the scan (139 late reads against the RTL's 87).  The model now charges the RTL's measured
time (``units.SearchUnit.LATE_CYCLES``) and gives the RTL's counts.
"""
from __future__ import annotations

import warnings
from functools import cache

import pytest

from examples.aoa_detect import dut_v4 as V


@cache
def _model(k: int):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return V.model(k)


def test_the_designs_are_the_plans_table():
    want = {1: (2, 16, 2, 1, 8, 16, True), 2: (2, 16, 2, 2, 4, 4, True), 3: (4, 8, 4, 1, 4, 16, True),
            4: (2, 8, 2, 2, 8, 16, False), 5: (4, 16, 1, 1, 2, 4, False)}
    got = {k: (d.n_banks, d.A, d.n_search, d.n_check, d.R, d.n_cred, d.catch_up) for k, d in V.DESIGNS.items()}
    assert got == want
    assert all(d.wpc == 2 for d in V.DESIGNS.values())
    assert (V.WORKLOAD, V.SEED, V.N_BLOCKS, V.OPTS) == ("siteg", 1, 500, ())     # the RTL array, the default


@pytest.mark.parametrize("k", sorted(V.DESIGNS))
def test_each_design_assembles(k):
    """The DUT holds the capture's front, the controller, the units and the counters' reader and writer."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = V.dut_system(k)
    d = V.DESIGNS[k]
    assert (len(s.srch), len(s.chk)) == (d.n_search, d.n_check)
    assert s.kernel.bank_bits == 1024 // d.n_banks


#: The study's model on the workload (``AoaSystem``, ``oracle.system_kw(d, "pysim")``), recorded
#: 2026-11-30, with the late search's measured time: ``(notified, dropped, late, results)``.  At RTL (xsim
#: 2025.1, the ``no_store`` unit): 1 to 3 and 5 the same; 4 (444, 0, -, 439), the device's pysim parting from
#: the RTL under three concurrent readers.  Since the engine's array is RTL (``plans/systolic_core_v2.md``,
#: Phase 2a, 2026-12-03) the unit's times moved (a search +28 to +30 cycles, a late one +10 to +16): 1 to 4
#: the same, 5 (474, 3, 87, 383) -> (476, 5, 91, 383), its one search unit at R = 2 the most sensitive.  The
#: RTL runs (``dut_v4.py run``, by hand) are to be repeated on the new unit.
STUDY = {1: (498, 0, 0, 491), 2: (490, 3, 0, 483), 3: (468, 0, 1, 460), 4: (440, 0, 0, 435),
         5: (476, 5, 91, 383)}


@pytest.mark.parametrize("k", sorted(V.DESIGNS))
def test_the_studys_model_gives_the_record(k):
    s = _model(k)
    got = (int(s.cap.counts["notified"]), int(s.cap.counts["dropped"]), int(s.ctl.counts["late"]), len(s.results))
    assert got == STUDY[k]

