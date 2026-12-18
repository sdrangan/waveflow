"""Step C6 of the Get started example (``plans/chest_kr_rtl.md``): the channel estimator at RTL.

The two HLS bodies (``examples/chest_kr/src/``) in the estimator's generated top, run through the system
flow (``examples/chest_kr/chest_build.py``).  At RTL (``-m xsi``): every recording equal to pysim's on three
scenarios -- two street-canyon slots, three with another user's table last (``BAD_TABLE``, fatal), four
Munich slots -- and the timing pinned, a status per slot at an exact cycle; on the traced run the latency
the brief asks about, and the DMRS symbol's pilots leaving as the symbol ends.  Without vendor tools: pysim,
each stage timed by its own calibration, against the cycles the RTL gives (Vitis HLS / xsim 2025.1).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from examples.chest_kr import chest as ch
from examples.chest_kr import timeline as tl
from examples.chest_kr.chest_build import HERE, TOP, TRACE_PREFIX, build_dag
from tests.examples._system_run import WORK, compared_clean, recorded_names, system_run
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.utils.activity import ActivityTrace

#: The scenarios gated at RTL, by their DAG prefix.
GATED = {"": "test", "bad_table_": "bad_table", "stream_": "stream"}

#: The cycle each slot's status leaves at RTL, as the recordings count them (from the testbench's start;
#: Vitis HLS / xsim 2025.1, xczu48dr, 250 MHz, P = 8): a slot every 124,996 cycles, the scenario's slot
#: period.  ``bad_table``'s third is its ``BAD_TABLE``, a Resp and the status right after its pilots.  (3
#: cycles earlier than C6's: LS by the pilots' signs, ``cmult_sign``, takes no multiplier pipeline.)
RTL_STATUS = {"test": [135_012, 260_008],
              "bad_table": [135_012, 260_008, 276_885],
              "stream": [135_012, 260_008, 385_004, 510_000]}

#: The traced ``test`` run, its RTL lanes aligned to pysim on the first input (``trace_activity``): per slot
#: the last pilot out of ``rx``, the estimate's last word, and the status.
RTL_PILOTS_END = [26_888, 151_884]
RTL_H_END = [135_010, 260_006]
RTL_LATENCY = 108_122                       # the last pilot to the estimate's last word
#: pysim, each stage calibrated alone, is this many cycles early end to end, every slot: the composite's
#: register slices on rx's input and on fir's output (one cycle each) and the pilot link's FIFO (a cycle from
#: rx's write to fir's read) -- RTL a pysim interface does not carry.  The stages' own spans are exact.
PYSIM_EARLY = 3


@pytest.fixture(scope="module")
def dag():
    return build_dag(work_dir=WORK)


def _cycles(work: Path, port: str) -> np.ndarray:
    return np.fromfile(work / "traces" / port / "cycles.bin", dtype="<u8").astype(np.int64)


@pytest.mark.xsi
@pytest.mark.parametrize("prefix", list(GATED), ids=list(GATED.values()))
def test_rtl_recordings_match_pysim(dag, prefix):
    """THE gate: the estimator at RTL on each scenario, every recording equal to pysim's, word for word and
    TLAST for TLAST -- the data symbols passed on, the estimate, the statuses; ``bad_table`` included, so a
    FIR that answered after its fatal error, or hung before it, fails.  Then the timing, pinned."""
    kind = GATED[prefix]
    work = system_run(dag, HERE, f"{prefix}{TOP}", through=f"{prefix}compare")
    assert recorded_names(work) == ["m_d", "m_out", "m_status"]
    assert compared_clean(work)
    st = _cycles(work, "m_status")
    assert st.tolist() == RTL_STATUS[kind], (kind, st.tolist())
    n_slots = len(ch.scenario(kind))
    assert len(_cycles(work, "m_d")) == n_slots * len(ch.data_symbols()) * ch.N_SC


@pytest.mark.xsi
def test_rtl_latency_and_the_pilots_leave_with_their_symbol(dag):
    """The traced ``test`` run (its activity, pysim beside RTL): the estimate's last word 108,122 cycles
    after the last pilot, every slot -- inside the brief's one slot (125,000) -- and the DMRS symbol's last
    pilot out of ``rx`` 1 cycle after the symbol's last word in (4 with C6's ``cmult``).  (With one loop over
    the slot's 14 symbols, its pipeline held that pilot until the next symbol's first word pushed it out: a
    symbol time late.)"""
    work = system_run(dag, HERE, f"{TRACE_PREFIX}{TOP}", through=f"{TRACE_PREFIX}activity")
    _pysim, rtl = tl.rtl_traces(work)
    rows = tl.summary(rtl)
    assert [r["latency"] for r in rows] == [RTL_LATENCY] * 2
    assert [r["h_end"] for r in rows] == RTL_H_END
    assert [r["dmrs_end"] for r in rows] == RTL_PILOTS_END
    ends = [s[1] for s in rtl.lane("rx.s_in").spans]                  # a slot: its command, its 14 symbols
    dmrs_end = [ends[i * (1 + ch.wl.N_SYM) + 1 + ch.wl.DMRS_SYM] for i in range(2)]
    assert [p - d for p, d in zip(RTL_PILOTS_END, dmrs_end)] == [1, 1]


def _pysim(kind: str = "test") -> ActivityTrace:
    sysm = harness(ch.ChestEst(name="chest_est", sim=Simulation()), workload=kind)
    sysm.sim.record_activity()
    sysm.run()
    return ActivityTrace.from_sim(sysm.sim)


def test_pysim_is_three_cycles_early_of_the_rtl():
    """The composition check: the estimator in pysim, each stage timed by its record (fitted alone in its
    shell at RTL, nothing read off the estimator), against the traced RTL run's lanes: the pilots out and
    the estimate's last word each :data:`PYSIM_EARLY` cycles early or less, every slot; the latency the
    brief asks about within 2.  No vendor tools: the RTL cycles are the XSI gate's."""
    rows = tl.summary(_pysim())
    assert [RTL_H_END[i] - r["h_end"] for i, r in enumerate(rows)] == [PYSIM_EARLY] * 2
    assert [RTL_PILOTS_END[i] - r["dmrs_end"] for i, r in enumerate(rows)] == [1, 1]
    assert [RTL_LATENCY - r["latency"] for r in rows] == [2, 2]
