"""The NCO blocks' RTL gates (``-m xsi``; ``plans/nco_cordic.md``, Stage 6a).

Each configuration of ``tests/gates/nco/gates.py`` in its own harness through the system flow: the
golden step checks pysim against the bit-exact model, and the RTL's recordings must equal pysim's,
burst for burst and word for word -- so a dropped word, a missing status or a deadlock fails.  The
gates never synthesize: build first with ``python -m waveflow.scripts.xsi_prereqs --only nco``.
"""
from __future__ import annotations

import pytest

from tests.examples._system_run import WORK, compared_clean, recorded_names, system_run
from tests.gates.nco.gates import GATES, dag_of, root_of


@pytest.mark.xsi
@pytest.mark.parametrize("name", sorted(GATES))
def test_rtl_matches_pysim(name):
    dag, top = dag_of(name, WORK)
    work = system_run(dag, root_of(name), top)
    kind = GATES[name][0]
    want = ["m_out"] if kind == "sincos" else ["m_out", "m_status"]
    assert recorded_names(work) == want
    assert compared_clean(work), f"{top}: RTL recordings differ from pysim's ({work / 'compare.json'})"
