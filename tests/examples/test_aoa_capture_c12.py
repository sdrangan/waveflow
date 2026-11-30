"""The capture at C = 12, two sample words a cycle (``plans/aoa_site_c12_rtl.md``, Part A): the three-sector
site's front end, ``CaptureKernel(C=12, wpc=2)`` into two banks of 512 bits or four of 256.

* fast: on 24 blocks of the site (``timing_workload(mode="rt", C=12, n_sect=3, seed=5)``) the kernel's
  energies are the golden's bit for bit, its notifications (a controller answering at once as the golden
  decides) exactly the golden's jobs, and the ring holds every sample of the last ``R`` blocks and each
  slot's header -- at both bank counts, catch-up on and off; with one credit, never answered, a
  notification is dropped and counted; a bank is padded to a power of two;
* ``-m vitis`` / ``-m xsi``: the bodies under csim and at RTL, against it.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from examples.aoa_detect.capture import CaptureBench
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.ring import CInt16, RingLayout
from examples.aoa_detect.schemas import ChState, Kind, SlotHeader, Thresholds
from examples.aoa_detect.workload import Workload, timing_workload
from waveflow.hw.arrayutils import read_array

NB = 24
SITE = {"mode": "rt", "C": 12, "n_sect": 3}


def _blocks(seed=5, nb=NB):
    return list(Workload(timing_workload(seed=seed, **SITE)).blocks(nb))


def _thresholds(g):
    return Thresholds(arrival=math.ceil(g.tau_e), departure=math.ceil(g.tau_e_depart))


def _golden_answer(g):
    decided = {(d.block, d.channel): d.kind for d in g.decisions}

    def answer(m):
        d = decided.get((int(m.block), int(m.channel)))
        if m.kind == Kind.ARRIVAL:
            return ChState.ACTIVE if d == "arrival" else ChState.ABSENT
        return ChState.ABSENT if d == "departure" else ChState.ACTIVE
    return answer


def _kw(n_banks, **kw):
    return {"C": 12, "wpc": 2, "n_banks": n_banks, **kw}


@pytest.mark.parametrize("catch_up", [True, False])
@pytest.mark.parametrize("n_banks", [2, 4])
def test_energies_ring_and_notifications_equal_the_golden(n_banks, catch_up):
    blocks = _blocks()
    g = AoaGolden(GoldenConfig(C=12))
    g.run(blocks)
    b = CaptureBench(kernel_kw=_kw(n_banks, catch_up=catch_up), ring="window").run(
        blocks, _thresholds(g), _golden_answer(g))
    k = b.k
    assert k.block == NB and len(b.counters) == NB
    assert np.array_equal(np.array(k.energies), np.array([g.energy(re, im) for _, re, im in blocks]))
    want = sorted((n, j, {"search": Kind.ARRIVAL, "check": Kind.DEPARTURE}[t]) for n, j, t in g.jobs)
    got = sorted((n, j, kind) for n, j, kind, _ in b.notifications)
    assert got == want and len(got) > 5
    assert k.counts == {"blocks": NB, "notified": len(want), "dropped": 0}
    for n, re, im in blocks[-k.R:]:
        slot = n % k.R
        hdr = np.asarray(b.hdr.load(k.header_addr(slot)), dtype=np.uint64)
        assert int(SlotHeader().deserialize(hdr.reshape(1, -1), word_bw=k.bank_bits).block) == n
        for j in range(k.C):
            rows = b.banks[k.bank_of(j)].load_block(k.chan_addr(slot, j), k.chan_words)
            x = read_array(rows, elem_type=CInt16, word_bw=k.bank_bits, shape=k.B * k.n_rx).val
            assert np.array_equal(x["re"].reshape(k.B, k.n_rx), re[j])
            assert np.array_equal(x["im"].reshape(k.B, k.n_rx), im[j])


@pytest.mark.parametrize("n_banks", [2, 4])
def test_with_one_credit_never_answered_a_notification_is_dropped(n_banks):
    blocks = _blocks()
    g = AoaGolden(GoldenConfig(C=12))
    b = CaptureBench(kernel_kw=_kw(n_banks, n_cred=1)).run(blocks, _thresholds(g), lambda m: None)
    assert b.k.counts["notified"] == 1 and b.k.counts["dropped"] > 0
    assert b.k.counts["blocks"] == NB          # the sample path never waited


@pytest.mark.parametrize("R, mem", [(2, 4096), (4, 8192), (8, 16_384)])
@pytest.mark.parametrize("n_banks", [2, 4])
def test_a_bank_is_padded_to_a_power_of_two(n_banks, R, mem):
    lay = RingLayout(C=12, R=R, n_banks=n_banks, wpc=2)
    assert lay.bank_words == R * 1536 and lay.mem_words == mem
    assert max(lay.chan_addr(s, j) + lay.chan_words for s in range(R) for j in range(12)) == lay.bank_words


# -- with Vitis HLS 2025.1 (-m vitis): the bodies under csim, and csynth -----------------------------------

#: Each variant ``(n_banks, catch_up, n_cred, R, C)`` on its case: the site answered as the golden decides
#: (catch-up on and off, 16 credits and 4), and one credit never answered.
CSIM_RUNS = [((nb, cu, nc, 8, 12), "site_nocredit" if nc == 1 else "site")
             for nb in (2, 4) for cu, nc in ((True, 16), (False, 16), (True, 4), (True, 1))]


def _cid(run):
    (nb, cu, nc, _R, _C), c = run
    return f"{nb}b{'_cu' if cu else ''}{'' if nc == 16 else f'_c{nc}'}-{c}"


@pytest.mark.vitis
@pytest.mark.parametrize("run", CSIM_RUNS, ids=_cid)
def test_the_body_under_csim_equals_pysim(run):
    """Every notification, every counter, the whole ring (each bank's padded depth) and its headers,
    word for word against ``CaptureBench(C=12, wpc=2)``."""
    from examples.aoa_detect.capture_csim import run as csim
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    variant, name = run
    r = csim(variant, name)
    assert "CSim done with 0 errors" in r["log"], r["log"][-3000:]
    assert not r["errors"], r["errors"]
    assert r["notifications"] == (1 if variant[2] == 1 else 21) and r["counters"] > 0


@pytest.fixture(scope="module")
def synthesized():
    from examples.aoa_detect import capture_build as cb
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    out = {}
    for v in cb.VARIANTS_C12:
        rdir = cb.report_dir(*v, C=12)
        if not (rdir / f"{cb.top_of(*v, C=12)}_csynth.rpt").exists():
            cb.csynth(v[0], v[1], v[2], R=v[3], C=12)
        out[v] = rdir
    return out


@pytest.mark.vitis
@pytest.mark.parametrize("variant", [(2, True, 16, 8), (2, False, 16, 8), (4, True, 16, 8), (4, False, 16, 8),
                                     (2, True, 4, 8), (4, True, 4, 8), (2, True, 1, 8), (4, True, 1, 8)],
                         ids=lambda v: f"{v[0]}b{'_cu' if v[1] else ''}_c{v[2]}")
def test_csynth_closes_and_the_sample_loop_takes_a_beat_a_cycle(synthesized, variant):
    """The clock estimate under 4 ns (with the stages' link 1,024 bits wide, ``capture.blk_bits``) and the
    sample loop at II = 1: two sample words a cycle, ``C * B / 2`` beats (one more at four banks)."""
    from examples.aoa_detect import capture_build as cb
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops, synth_target

    rdir = synthesized[variant]
    t = synth_target(rdir)
    assert t["part"] == cb.PART and t["target_period_ns"] == cb.PERIOD_NS
    assert t["estimated_period_ns"] < cb.PERIOD_NS, t
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_csynth.xml")]
    holders = [m for m in mods if "samples" in module_loops(rdir, m)]
    assert len(holders) == 1, holders
    assert loop_pipeline_ii(rdir, holders[0], "samples") == 1


# -- at RTL (-m xsi): the front-end device's systems, xsim 2025.1 ------------------------------------------

@pytest.fixture(scope="module")
def runs():
    from examples.aoa_detect import capture_build as cb
    from examples.aoa_detect.capture_system_build import build_dag, work_of
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for nb in (2, 4):
        dag, prefixes = build_dag(nb, C=12)
        for run, p in prefixes.items():
            res = dag.run(BuildConfig(root_dir=cb.root_of(nb, 12), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}compare: {bad}")
            out[run] = work_of(*run)
    return out


def _bundle(work, name: str, k: int) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / name)
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, k) for b in bursts])
            if bursts else np.zeros((0, k), dtype=np.uint64))


def _cycles(work, name: str) -> np.ndarray:
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


def _rtl_check(runs, run):
    import json

    from examples.aoa_detect.capture_system import capture_system, check

    work = runs[run]
    sysm = capture_system(*run)
    kc = sysm.kernel.bank_bits // 64
    check(_bundle(work, "notif", 2), _bundle(work, "out", kc), sysm.plan, where="XSI: ")
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    return work, sysm


def _xid(run):
    from examples.aoa_detect.capture_system_build import top

    return top(*run)


def _runs_c12():
    from examples.aoa_detect.capture_system_build import RUNS_C12

    return list(RUNS_C12)


@pytest.mark.xsi
@pytest.mark.parametrize("run", [r for r in _runs_c12() if r[1] == "site"], ids=_xid)
def test_notifications_and_the_ring_equal_pysim(runs, run):
    """Every notification word for word (21, the golden's jobs), the counters, and the ring read back
    over the crossbar after the run: each channel's block of the last R blocks, their headers, the
    counters -- with catch-up and without."""
    work, sysm = _rtl_check(runs, run)
    k = sysm.kernel
    assert len(_cycles(work, "notif")) == len(sysm.plan.sent) == 21
    assert sysm.plan.bench.k.counts == {"blocks": NB, "notified": 21, "dropped": 0}
    assert _bundle(work, "out", k.bank_bits // 64).shape[0] == k.R * (1 + k.C * k.layout.chan_words) + 1


@pytest.mark.xsi
@pytest.mark.parametrize("run", [r for r in _runs_c12() if r[1] == "site_nocredit"], ids=_xid)
def test_with_one_credit_a_notification_is_dropped_and_counted(runs, run):
    work, sysm = _rtl_check(runs, run)
    assert len(_cycles(work, "notif")) == 1
    assert sysm.plan.bench.k.counts == {"blocks": NB, "notified": 1, "dropped": 111}   # read back too


#: Words of the first block taken a cycle late at RTL (as at C = 8, xsim 2025.1).
START_UP_STALLS = 1


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs_c12(), ids=_xid)
def test_the_sample_path_never_stalls(runs, run):
    """After the first block's start-up, every beat (two sample words) taken the cycle it is offered:
    beats a cycle apart within a block, blocks 2,083 cycles apart."""
    from examples.aoa_detect.capture_system import capture_system

    work = runs[run]
    sysm = capture_system(*run)
    nw = sysm.kernel.C * sysm.kernel.B // sysm.kernel.wpc
    acc = _cycles(work, "samp_acc").reshape(-1, nw)
    assert acc.shape[0] == len(sysm.plan.sc.blocks) == NB
    assert (np.diff(acc[1:], axis=1) == 1).all()
    assert (np.diff(acc[1:, 0]) == sysm.plan.sc.block_cycles).all()
    assert int((np.diff(acc[0]) != 1).sum()) <= START_UP_STALLS


#: The cycle each system's last notification reached its sink, and its reader's last word, xsim 2025.1
#: (Vitis HLS 2025.1, ``xczu48dr`` at 4 ns), recorded 2026-11-29.  Exact: a cycle that moves is a
#: behaviour change.
WANT_LAST: dict[str, tuple[int, int]] = {
    "cap_c12_2bcu_site": (32865, 82892), "cap_c12_2b_site": (32851, 82892),
    "cap_c12_2bcuc1_site_nocredit": (1621, 82892),
    "cap_c12_4bcu_site": (32866, 112076), "cap_c12_4b_site": (32852, 112076),
    "cap_c12_4bcuc1_site_nocredit": (1622, 112076),
}


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs_c12(), ids=_xid)
def test_the_end_of_block_cost_is_the_models(runs, run):
    """Each notification's cycle after its block's last beat, at RTL against pysim on the model refitted
    at C = 12 (``capture.END_CYCLES_C12``): within a cycle, every one; and the run's last cycles exact."""
    from examples.aoa_detect.capture_system import (capture_system, pysim_notif_latency,
                                                    rtl_notif_latency)

    work = runs[run]
    sysm = capture_system(*run)
    rtl = rtl_notif_latency(work, sysm)
    sysm.run()
    pys = pysim_notif_latency(sysm)
    assert len(rtl) == len(pys) == len(sysm.plan.sent)
    worst = max(abs(a - b) for a, b in zip(rtl, pys))
    assert worst <= 1, list(zip(rtl, pys))
    last = (int(_cycles(work, "notif")[-1]), int(_cycles(work, "out")[-1]))
    assert last == WANT_LAST[_xid(run)], last
