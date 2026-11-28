"""The front-end device at RTL (``plans/aoa_capture_rtl.md``, Stage 3).

``examples/aoa_detect`` through the system flow: the capture kernel -- its sample and decide stages,
csynth'd by Vitis HLS 2025.1 for ``xczu48dr`` at 4 ns -- with its ring windows, header window and
register bank in one adaptor, the threshold writer and the read-back reader on AMD's crossbar, xsim
2025.1, every scenario paced at 2,083 cycles a block (``examples/aoa_detect/capture_system.py``).

* **Notifications equal pysim's**: 24 blocks of seed 5, the golden's thresholds, the controller
  answering at once as the golden decides -- every notification word for word, at 1 and 4 banks;
* **catch-up both ways**: the catch-up scenario with the flag on (the golden's four jobs) and off (the
  later edges late), RTL equal to pysim in both;
* **no credit, a drop**: one credit, never answered -- one notification, ten drops counted;
* **the ring read back** over the crossbar after the run, every word of the last ``R`` blocks and their
  headers, and the counters: equal to the samples (``compare``: the RTL's recordings equal pysim's);
* **the sample path never stalls**: every sample word after the first block's start-up taken the cycle
  it is offered, a block every 2,083 cycles;
* **the end of the block's cost**: each notification's cycle after its block's last word, against the
  model fitted to it (``capture.END_CYCLES``, a cycle a drained answer and a cycle a send slot);
* **readers of two banks**: two readers of different banks of four take as long as two of one bank --
  the adaptor's one front, shared -- against pysim's shared front and its per-bank ports.

Run: ``pytest tests/examples/test_aoa_capture_xsi.py -m xsi``.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect import capture_build as cb
from examples.aoa_detect.capture_system import (
    capture_system,
    check,
    pysim_read_times,
    readers_system,
    rtl_read_times,
)
from examples.aoa_detect.capture_system_build import (
    READER_RUNS,
    RUNS,
    build_dag,
    reader_work_of,
    top,
    work_of,
)
from waveflow.build.build import BuildConfig


@pytest.fixture(scope="module")
def runs():
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for nb in (1, 4):
        dag, prefixes = build_dag(nb)
        for run, p in prefixes.items():
            res = dag.run(BuildConfig(root_dir=cb.root_of(nb), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}compare: {bad}")
            out[run] = reader_work_of(run) if isinstance(run, str) else work_of(*run)
    return out


def _bundle(work, name: str, k: int) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / name)
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, k) for b in bursts])
            if bursts else np.zeros((0, k), dtype=np.uint64))


def _cycles(work, name: str) -> np.ndarray:
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


def _rtl_check(runs, run):
    """The run's RTL recordings against the scenario (``check``) and pysim's (``compare``)."""
    work = runs[run]
    sysm = capture_system(*run)
    kc = sysm.kernel.bank_bits // 64
    check(_bundle(work, "notif", 2), _bundle(work, "out", kc), sysm.plan, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    return work, sysm


GOLDEN = [r for r in RUNS if r[1] == "golden"]


@pytest.mark.xsi
@pytest.mark.parametrize("run", GOLDEN, ids=lambda r: top(*r))
def test_notifications_equal_pysim_and_the_golden(runs, run):
    work, sysm = _rtl_check(runs, run)
    assert len(_cycles(work, "notif")) == len(sysm.plan.sent) == 46


@pytest.mark.xsi
@pytest.mark.parametrize("catch_up", [True, False])
def test_catch_up_both_ways(runs, catch_up):
    work, sysm = _rtl_check(runs, ((1, catch_up, 16), "catchup"))
    got = [(int(m.block), int(m.kind)) for m in sysm.plan.sent]
    if catch_up:
        assert got == [(1, 0), (3, 1), (4, 0), (6, 1)]            # the golden's jobs
    else:
        assert len(got) == 3 and got[:2] == [(1, 0), (3, 1)]      # the later edges seen late


@pytest.mark.xsi
def test_with_no_credit_a_notification_is_dropped_and_counted(runs):
    work, sysm = _rtl_check(runs, ((1, True, 1), "nocredit"))
    assert len(_cycles(work, "notif")) == 1
    assert sysm.plan.bench.k.counts == {"blocks": 10, "notified": 1, "dropped": 10}   # read back too


@pytest.mark.xsi
@pytest.mark.parametrize("run", GOLDEN, ids=lambda r: top(*r))
def test_the_ring_read_back_over_the_crossbar(runs, run):
    """Every word of the last R blocks (each channel's block, a read a block and channel) and their
    headers, and the counters, read over the crossbar after the run: the samples, word for word."""
    work, sysm = _rtl_check(runs, run)
    lay, k = sysm.kernel.layout, sysm.kernel
    assert _bundle(work, "out", lay.bank_bits // 64).shape[0] == k.R * (1 + k.C * lay.chan_words) + 1


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=lambda r: top(*r))
def test_the_sample_path_never_stalls(runs, run):
    """After the first block's start-up, every sample word is taken the cycle it is offered: words a
    cycle apart within a block, blocks 2,083 cycles apart."""
    work = runs[run]
    sysm = capture_system(*run)
    nw = sysm.kernel.C * sysm.kernel.B
    acc = _cycles(work, "samp_acc").reshape(-1, nw)
    assert acc.shape[0] == len(sysm.plan.sc.blocks)
    assert (np.diff(acc[1:], axis=1) == 1).all()
    assert (np.diff(acc[1:, 0]) == sysm.plan.sc.block_cycles).all()
    late = int((np.diff(acc[0]) != 1).sum())
    assert late <= START_UP_STALLS, f"block 0: {late} words taken late"


#: Words of the first block taken a cycle late at RTL: the sample stage's first firing after reset
#: meets a source that starts at once (xsim 2025.1).
START_UP_STALLS = 1


#: The cycle each system's last notification reached its sink, and its reader's last word, xsim 2025.1
#: (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), recorded 2026-11-28.  Exact, not bounds: a cycle that
#: moves is a behaviour change, a regression or an improvement worth re-recording.
WANT_LAST: dict[str, tuple[int, int]] = {
    "cap1bcu_golden": (50011, 72652), "cap4bcu_golden": (50014, 131020),
    "cap1bcu_catchup": (16675, 46690), "cap1b_catchup": (12517, 46690),
    "cap1bcuc1_nocredit": (4187, 43490), "cap1bcu_endcost": (6272, 14518),
}


@pytest.mark.xsi
@pytest.mark.parametrize("run", RUNS, ids=lambda r: top(*r))
def test_the_end_of_block_cost_is_the_models(runs, run):
    """Each notification's cycle after its block's last word, at RTL against pysim on the model fitted
    to it (``capture.END_CYCLES``: a base by variant, a cycle a drained answer, a cycle a send slot):
    within a cycle, every one; and the run's last cycles exact."""
    from examples.aoa_detect.capture_system import pysim_notif_latency, rtl_notif_latency

    work = runs[run]
    sysm = capture_system(*run)
    rtl = rtl_notif_latency(work, sysm)
    sysm.run()
    pys = pysim_notif_latency(sysm)
    assert len(rtl) == len(pys) == len(sysm.plan.sent)
    worst = max(abs(a - b) for a, b in zip(rtl, pys))
    print(f"{top(*run)}: RTL {rtl[:6]}..., pysim {pys[:6]}...; worst {worst} (xsim 2025.1)")
    assert worst <= 1, list(zip(rtl, pys))
    last = (int(_cycles(work, "notif")[-1]), int(_cycles(work, "out")[-1]))
    assert last == WANT_LAST[top(*run)], (
        f"last notification / read-back word at {last}, the gate expects {WANT_LAST[top(*run)]}: a "
        f"behaviour change, a regression or an improvement")


#: Each readers pair's two read times at RTL (``READERS_START`` to the block's last word), xsim 2025.1.
WANT_READS = {"diff4": [2430, 2449], "same4": [2430, 2449], "pair1": [606, 625]}


@pytest.mark.xsi
@pytest.mark.parametrize("pair", READER_RUNS)
def test_readers_of_two_banks_share_the_front(runs, pair):
    """Two readers, one channel's block each, at once: at four banks, of different banks (``diff4``)
    exactly as long as of one bank (``same4``) -- the adaptor's one front serves them in turn -- each
    about twice a read alone; one 512-bit bank (``pair1``) four times faster.  pysim's shared front
    leads each by 4-5 cycles, at either width (the crossbar's settings are the 128-bit ones); its
    per-bank ports (``UnitBench``, ``tests/examples/test_aoa_units.py``) give
    half the RTL's for ``diff4``."""
    from tests.examples.test_aoa_units import READ_ALONE

    work = runs[pair]
    sysm = readers_system(pair)
    for i, want in enumerate(sysm.want):
        got = _bundle(work, f"out{i}", sysm.kernel.bank_bits // 64)
        assert got.shape == want.shape and np.array_equal(got, want), f"reader {i}'s words"
    rtl = rtl_read_times(work, sysm)
    sysm.run()
    pys = pysim_read_times(sysm)
    print(f"{pair}: RTL {rtl}, pysim {[round(t) for t in pys]} (xsim 2025.1)")
    assert rtl == WANT_READS[pair]
    assert all(4 <= r - round(p) <= 5 for r, p in zip(rtl, pys))   # pysim leads by 4-5 cycles
    if pair == "diff4":
        assert rtl == WANT_READS["same4"]                     # different banks, one front
        assert min(rtl) > 1.9 * READ_ALONE                    # per-bank ports would give READ_ALONE
    if pair == "pair1":
        assert max(rtl) < max(WANT_READS["same4"]) / 3.5
