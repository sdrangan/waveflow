"""The NCO blocks' RTL gates (``-m xsi``; ``plans/nco_cordic.md``, Stage 6a).

Each configuration of ``tests/gates/nco/gates.py`` in its own harness through the system flow: the
golden step checks pysim against the bit-exact model, and the RTL's recordings must equal pysim's,
burst for burst and word for word -- so a dropped word, a missing status or a deadlock fails.  Every
count is asserted against the golden, and the cycle the last word leaves is pinned.  The gates never
synthesize: build first with ``python -m waveflow.scripts.xsi_prereqs --only nco``.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tests.examples._system_run import WORK, compared_clean, recorded_names, system_run
from tests.gates.nco.gates import GATES, dag_of, root_of
from waveflow.dsp.nco.rtl import make

#: The cycle the last word leaves at RTL -- the last status for the ``Nco`` gates, the last (cos, sin)
#: word for ``SinCos`` -- on the ``test`` workload (xsim; Vitis HLS / Vivado 2025.1, xczu48dr-ffvg1517-2-e
#: at 4 ns, 2026-12-20).  A change to a body, a pipeline's depth or a FIFO moves it.  Every sample loop is
#: at II = 1 (csynth), its depth 10, 8, 12, 12 and 9 in this order (the reports of 2026-12-21; 6a's row
#: had said 13 for ``mix_cordic_s1``).  ``src_cordic_s4`` was 102 until the source took a phase register
#: a lane (plans/nco_cordic.md, 6c): its tone loop went a cycle shorter, so each of the four answered
#: commands ends a cycle sooner (first status 24 -> 23, last tone word
#: 96 -> 92), and the BAD_N status after them 102 -> 98.
END_CYCLE = {
    "sincos_cordic_s1": 35,
    "sincos_lut_s4": 27,
    "mix_cordic_s1": 133,
    "mix_multiply_lut_s4": 123,
    "src_cordic_s4": 98,
}


def _trace(work: Path, port: str) -> tuple[np.ndarray, np.ndarray]:
    """A recording's ``(cycle of each word, end of each burst)``."""
    d = work / "traces" / port
    return (np.fromfile(d / "cycles.bin", dtype="<u8").astype(np.int64),
            np.fromfile(d / "bounds.bin", dtype="<u8").astype(np.int64))


@pytest.mark.xsi
@pytest.mark.parametrize("name", sorted(GATES))
def test_rtl_matches_pysim(name):
    dag, top = dag_of(name, WORK)
    work = system_run(dag, root_of(name), top)
    kind, kw = GATES[name]
    want = ["m_out"] if kind == "sincos" else ["m_out", "m_status"]
    assert recorded_names(work) == want
    assert compared_clean(work), f"{top}: RTL recordings differ from pysim's ({work / 'compare.json'})"
    gold = make(kind, **kw)[0].golden("test")
    for port in want:                      # every word and burst the model expects, nothing after a fatal one
        cyc, bounds = _trace(work, port)
        assert (len(cyc), len(bounds)) == (sum(len(b) for b in gold[port]), len(gold[port])), port
    cyc, _ = _trace(work, want[-1])
    assert int(cyc[-1]) == END_CYCLE[name], (name, int(cyc[-1]))
