"""The buffer pool's capture at RTL (``plans/aoa_buffer_pool.md``, *At RTL*): ``CaptureKernel(store="pool")`` at
C = 12, two sample words a cycle, into two banks of 512 bits or four of 256 -- the ring's memories used as
single-channel buffers, a notified block's buffer held until its answer, no header, no catch-up, no
credits but the free buffers.

* fast: the device (no header window, its own tasks), the pool in pysim -- every stream crossing every
  block with answers at once wraps the free lists and drops nothing; at ``R = 1``, two channels never
  answered, it runs out and drops -- and at ``R`` = 2 and 4 it cannot run out (a channel holds one buffer,
  so at most ``C`` are held); the end of the block's model;
* ``-m vitis``: the bodies under csim against pysim -- every notification, counter, bank word and
  ``BufAlloc`` -- and csynth at 4 ns;
* ``-m xsi``: the systems of ``capture_system_build.RUNS_POOL_C12`` (xsim 2025.1, traced): every
  notification word for word (its buffer in ``slot``) and its cycle, the counters, the buffers read back
  (the last block's and every one still held), every block's buffers off the waveform's bank writes (each
  ``BufAlloc`` as the sample stage took it), no ``BufAlloc`` after the next block's first word at the
  design's pacing, and with the blocks back to back the wait for it at the model's cycle.

**With catch-up** (``store="pool", catch_up=True``; the plan's *Decisions after step 1*, *At RTL*, *The pool's
catch-up*): the same gates on ``capture_system_build.RUNS_POOL_CU_C12`` -- the site (nothing held: answered at
once), ``hold12`` (holds made, then notified from the held buffer or freed; R = 2, 4, 8), ``nohold12``
(R = 1: holds refused) and ``pulse12`` (R = 2: the catch-up fix, a channel caught up and holding in the same
block, both kinds; *Why the pool with catch-up misses about 2%*) -- csim on every notification, BufAlloc and
counter, csynth at R = 1, 2, 4, 8, and each notification's cycle on the catch-up's end-of-block model
(``capture.POOL_CU_C12_CYCLES``).
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from examples.aoa_detect.capture import (
    CaptureBench,
    ChanState,
    capture_kernel,
    end_cycles_of,
)
from examples.aoa_detect.capture_build import gating
from examples.aoa_detect.schemas import Thresholds

C = 12


def _bench(nb, R, scenario):
    from examples.aoa_detect.capture_system import scenario as scen

    sc = scen(scenario)
    b = CaptureBench(kernel_kw=dict(C=C, wpc=2, n_banks=nb, R=R, catch_up=False, store="pool", **gating(C)),
                     ring="window")
    return b.run(sc.blocks, sc.thresholds, sc.answer, block_cycles=sc.block_cycles), sc


@pytest.mark.parametrize("nb", [2, 4])
def test_the_pools_device_has_no_header_and_its_own_tasks(nb):
    cls = capture_kernel(nb, False, 16, R=4, C=C, store="pool", **gating(C))
    assert cls.cpp_kernel_name == f"aoa_capture_c12_{nb}b_pool_r4_g1"
    assert [v.name for v in cls.mm_views] == [*(f"ring{b}" for b in range(nb)), "regs"]
    from waveflow.simulation.simulation import Simulation

    k = cls(name="k", sim=Simulation())
    assert k.ring_hdr is None and "ring_hdr" not in k.boundary
    assert k.samples.kernel_task().task_fn == f"aoa_capture_samples_{nb}b_w2_pool_task"
    t = k.decide.kernel_task()
    assert t.task_fn == "aoa_capture_decide_pool_task"
    assert t.template_args == (C, nb, 64, 1024 // nb, 3, 1)          # 64 buffers at R = 4, the site's gate
    assert t.signature[-1] == "m_alloc"


@pytest.mark.parametrize("nb", [2, 4])
def test_the_pool_wraps_its_free_lists_and_drops_only_when_it_runs_out(nb):
    """``churn12`` (R = 4): every stream every block, answered at once -- 144 notifications, the free lists
    wrapped (more than a bank's never-used buffers), none dropped, no BufAlloc late.  ``full12`` (R = 1): two
    channels never answered hold their buffers for good -- 26 notified, 96 dropped -- and a held buffer still
    holds its block at the end."""
    b, sc = _bench(nb, 4, "churn12")
    assert b.k.counts == {"blocks": 12, "notified": 144, "dropped": 0}
    assert b.k.samples.alloc_late == 0
    used = {int(g) for a in b.k.decide.allocs for g in a}
    assert len(used) == b.k.layout.n_bufs                             # every buffer used
    b, sc = _bench(nb, 1, "full12")
    assert b.k.counts == {"blocks": 12, "notified": 26, "dropped": 96}
    lay, d = b.k.layout, b.k.decide
    for j in (0, 3):                                                  # never answered: held since block 0
        assert d.state[j] == ChanState.PENDING and d.blk_of[j] == 0
        _n, re, im = sc.blocks[0]
        got = b.banks[lay.bank_of(j)].load_block(lay.chan_addr(int(d.buf_of[j]), j), lay.chan_words)
        assert np.array_equal(np.asarray(got, np.uint64).reshape(lay.chan_words, -1),
                              np.asarray(lay.block_words(re[j], im[j]), np.uint64).reshape(lay.chan_words, -1))


@pytest.mark.parametrize("nb", [2, 4])
@pytest.mark.parametrize("R", [2, 4])
def test_at_r_2_and_4_the_pool_cannot_run_out(nb, R):
    """A channel holds one buffer (a pending channel is not notified again), so at most C = 12 are held
    beside the C written: every stream crossing every block and none ever answered drops nothing at
    R = 2 and 4 -- the pool's drops come only at R = 1."""
    rng = np.random.default_rng(3)
    blocks = [(n, rng.integers(-40, 41, size=(C, 256, 16)), rng.integers(-40, 41, size=(C, 256, 16)))
              for n in range(4)]
    b = CaptureBench(kernel_kw=dict(C=C, wpc=2, n_banks=nb, R=R, catch_up=False, store="pool", **gating(C)),
                     ring="window")
    b.run(blocks, Thresholds(arrival=1, departure=0), lambda m: None, block_cycles=2083)
    assert b.k.counts["notified"] == C and b.k.counts["dropped"] == 0


def test_the_end_of_block_model_is_the_pools():
    """Measured at RTL (xsim 2025.1): the ring's model without catch-up less 9 cycles, +1 at 4 x 256, no
    credit term; with catch-up, 14 to 17 cycles more by the bank count and R (re-measured after the catch-up
    fix: 17 at 2 x 512 from R = 4 and at 4 x 256 from R = 2).  Every value one cycle more from 2026-12-03, the
    sample loop's registered energy tree (``plans/aoa_buffer_pool.md``, *The capture's word energy at 4 ns*)."""
    assert end_cycles_of(False, 2, 16, C, "pool") == 45
    assert end_cycles_of(False, 4, 1, C, "pool") == 46
    assert end_cycles_of(False, 2, 16, C) == 54                      # the ring's, as it was
    assert [end_cycles_of(True, nb, 16, C, "pool", R) for nb in (2, 4) for R in (1, 2, 4, 8)] == \
        [60, 60, 62, 62, 60, 63, 63, 63]


@pytest.mark.parametrize("nb", [2, 4])
def test_the_pools_catch_up_device_and_task(nb):
    cls = capture_kernel(nb, True, 16, R=4, C=C, store="pool", **gating(C))
    assert cls.cpp_kernel_name == f"aoa_capture_c12_{nb}b_cu_pool_r4_g1"
    from waveflow.simulation.simulation import Simulation

    k = cls(name="k", sim=Simulation())
    assert k.ring_hdr is None
    assert k.samples.kernel_task().task_fn == f"aoa_capture_samples_{nb}b_w2_pool_task"   # the same samples
    t = k.decide.kernel_task()
    assert t.task_fn == "aoa_capture_decide_pool_cu_task" and t.template_args == (C, nb, 64, 1024 // nb, 3, 1)


@pytest.mark.parametrize("nb", [2, 4])
def test_holds_are_notified_freed_or_refused(nb):
    """``hold12`` (R = 4): four holds -- a search's (below departure) and a check's (above arrival) each
    notified from its held buffer when the answer makes it count, each freed when not -- five notifications,
    two of them caught up, each from the buffer held; stream 1's check holds block 2, the block it is caught
    up at (the catch-up fix: before it, block 3).  ``nohold12`` (R = 1): both holds refused, the
    notifications those without catch-up."""
    b, _sc = _cu_bench(nb, 4, "hold12")
    assert b.k.counts == {"blocks": 12, "notified": 5, "dropped": 0}
    assert b.k.decide.pool_counts == {"held": 4, "caught_up": 2, "no_hold": 0}
    assert [(n, j, k) for n, j, k, _s in b.sent] == [(0, 1, 0), (1, 1, 1), (2, 1, 0), (7, 6, 0), (9, 6, 1)]
    b, _sc = _cu_bench(nb, 1, "nohold12")
    assert b.k.decide.pool_counts == {"held": 0, "caught_up": 0, "no_hold": 2}
    plain, _sc = _cu_bench(nb, 1, "nohold12", catch_up=False)
    assert b.sent == plain.sent and b.k.counts == plain.k.counts


@pytest.mark.parametrize("nb", [2, 4])
def test_a_caught_up_channel_holds_the_block_it_is_caught_up_at(nb):
    """``pulse12`` (R = 2): stream 1 on at blocks 0, 2, 6 and 7, then stream 2 the same from block 13, answered
    as their truth, one notification outstanding at a time.  Each stream is caught up at its blocks 2, 4, 6
    and 8 and each time holds that block for the new job -- the on block for a check after a departure, the
    off block for a search after an arrival -- so each next notification is of the block it was caught up
    at: stream 1's 1, 2, 4, 6, 8 after its arrival at 0.  At block 10 (23) it is caught up with nothing to
    hold (the block is off; the check watches above arrival).  Each caught-up notification from the buffer
    held."""
    b, _sc = _cu_bench(nb, 2, "pulse12")
    assert b.k.counts == {"blocks": 26, "notified": 12, "dropped": 0}
    assert b.k.decide.pool_counts == {"held": 10, "caught_up": 10, "no_hold": 0}
    assert [(n, j, k) for n, j, k, _s in b.sent] == [
        (0, 1, 0), (1, 1, 1), (2, 1, 0), (4, 1, 1), (6, 1, 0), (8, 1, 1),
        (13, 2, 0), (14, 2, 1), (15, 2, 0), (17, 2, 1), (19, 2, 0), (21, 2, 1)]
    assert all(not h for h in b.k.decide.holds)          # idle at the end: nothing held


def _cu_bench(nb, R, scenario, catch_up=True):
    from examples.aoa_detect.capture_system import scenario as scen

    sc = scen(scenario)
    b = CaptureBench(kernel_kw=dict(C=C, wpc=2, n_banks=nb, R=R, catch_up=catch_up, store="pool", **gating(C)),
                     ring="window")
    b.sent = []

    def answer(m):
        b.sent.append((int(m.block), int(m.channel), int(m.kind), int(m.slot)))
        return sc.answer(m)

    b.run(sc.blocks, sc.thresholds, answer, block_cycles=sc.block_cycles, answer_cycles=sc.answer_cycles)
    return b, sc


# -- Vitis HLS 2025.1 (-m vitis) ------------------------------------------------------------------------

CSIM = [((2, 4), "siteg", 11, 0), ((2, 4), "churn12", 144, 0), ((4, 4), "siteg", 11, 0),
        ((4, 4), "churn12", 144, 0), ((2, 1), "full12", 26, 96), ((4, 1), "full12", 26, 96)]


@pytest.mark.vitis
@pytest.mark.parametrize("nbR, case, notified, dropped", CSIM, ids=lambda x: str(x))
def test_the_pools_bodies_under_csim_equal_pysim(nbR, case, notified, dropped):
    """Every notification, counter, bank word (each padded depth) and BufAlloc, word for word against
    ``CaptureBench(store="pool")``."""
    from examples.aoa_detect.capture_csim import case as csim_case
    from examples.aoa_detect.capture_csim import run as csim
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    nb, R = nbR
    r = csim((nb, False, 16, R, C, "pool"), case)
    assert "CSim done with 0 errors" in r["log"], r["log"][-3000:]
    assert not r["errors"], r["errors"]
    assert (r["notifications"], r["dropped"]) == (notified, dropped)
    assert r["allocs"] == 2 * len(csim_case(case).blocks)            # a BufAlloc a block, two words


CU_CSIM = [((2, 4), "siteg", 11), ((4, 4), "siteg", 11), ((2, 4), "hold12", 5), ((4, 4), "hold12", 5),
           ((2, 1), "nohold12", 3), ((4, 1), "nohold12", 3), ((2, 2), "pulse12", 12), ((4, 2), "pulse12", 12)]


@pytest.mark.vitis
@pytest.mark.parametrize("nbR, case, notified", CU_CSIM, ids=lambda x: str(x))
def test_the_pools_catch_up_under_csim_equals_pysim(nbR, case, notified):
    """With catch-up: every notification (a caught-up one's block and buffer the held), counter, bank word
    and BufAlloc (a hold moves its channel), word for word against ``CaptureBench(store="pool",
    catch_up=True)``."""
    from examples.aoa_detect.capture_csim import case as csim_case
    from examples.aoa_detect.capture_csim import run as csim
    from waveflow.toolchain import toolchain

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    nb, R = nbR
    r = csim((nb, True, 16, R, C, "pool"), case)
    assert "CSim done with 0 errors" in r["log"], r["log"][-3000:]
    assert not r["errors"], r["errors"]
    assert (r["notifications"], r["dropped"]) == (notified, 0)
    assert r["allocs"] == 2 * len(csim_case(case).blocks)


@pytest.mark.vitis
@pytest.mark.parametrize("nb, R", [(nb, R) for R in (1, 2, 4, 8) for nb in (2, 4)])
def test_the_pools_catch_up_csynth_closes_and_every_loop_takes_a_cycle(nb, R):
    """With catch-up: under 4 ns, and the answers (two pushes an answer), allocation, holds and notify loops at
    II = 1, the sample loop the pool's."""
    from examples.aoa_detect import capture_build as cb
    from waveflow.toolchain import toolchain
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops, synth_target

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    rdir = cb.report_dir(nb, True, 16, R, C, store="pool")
    if not (rdir / f"{cb.top_of(nb, True, 16, R, C, 'pool')}_csynth.rpt").exists():
        cb.csynth(nb, True, 16, R=R, C=C, store="pool")
    t = synth_target(rdir)
    assert t["estimated_period_ns"] < cb.PERIOD_NS, t
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_csynth.xml")]
    for loop in ("samples", "answers", "alloc", "holds", "notify"):
        holders = [m for m in mods if loop in module_loops(rdir, m)]
        assert len(holders) == 1, (loop, holders)
        assert loop_pipeline_ii(rdir, holders[0], loop) == 1, loop


@pytest.mark.vitis
@pytest.mark.parametrize("nb, R", [(2, 4), (4, 4), (2, 1), (4, 1)])
def test_the_pools_csynth_closes_and_every_loop_takes_a_cycle(nb, R):
    """The clock estimate under 4 ns, the sample loop at II = 1 (two words a cycle), and the decide body's
    answers, allocation and notify loops at II = 1."""
    from examples.aoa_detect import capture_build as cb
    from waveflow.toolchain import toolchain
    from waveflow.utils.csynthparse import loop_pipeline_ii, module_loops, synth_target

    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found")
    rdir = cb.report_dir(nb, False, 16, R, C, store="pool")
    if not (rdir / f"{cb.top_of(nb, False, 16, R, C, 'pool')}_csynth.rpt").exists():
        cb.csynth(nb, False, 16, R=R, C=C, store="pool")
    t = synth_target(rdir)
    assert t["part"] == cb.PART and t["target_period_ns"] == cb.PERIOD_NS
    assert t["estimated_period_ns"] < cb.PERIOD_NS, t
    mods = [p.name[:-len("_csynth.xml")] for p in rdir.glob("*_csynth.xml")]
    for loop in ("samples", "answers", "alloc", "notify"):
        holders = [m for m in mods if loop in module_loops(rdir, m)]
        assert len(holders) == 1, (loop, holders)
        assert loop_pipeline_ii(rdir, holders[0], loop) == 1, loop


# -- at RTL (-m xsi): the pool's systems, xsim 2025.1, traced ------------------------------------------

#: The gate's runs, at two banks: the pool exhausted (R = 1: the drops), the blocks back to back (``tight12``:
#: each waits for its BufAlloc), and the paper's catch-up at R = 2 on ``pulse12`` (a channel caught up and
#: holding in the same block).  A test checks that nothing broke; the rest of the sweep (four banks, the other
#: R and scenarios) was measured and is recorded in :data:`WANT_LAST`, re-run by hand with
#: ``python -m examples.aoa_detect.capture_system_build --pool ...`` (AGENTS.md, Tests).
GATE_IDS = ("cap_c12_2b_pool_r1_full12", "cap_c12_2b_pool_r4_tight12", "cap_c12_2bcu_pool_r2_pulse12")


def _runs():
    from examples.aoa_detect.capture_system_build import RUNS_POOL_C12, RUNS_POOL_CU_C12

    return [r for r in list(RUNS_POOL_C12) + list(RUNS_POOL_CU_C12) if _xid(r) in GATE_IDS]


def _xid(run):
    from examples.aoa_detect.capture_system_build import top

    return top(*run)


@pytest.fixture(scope="module")
def runs():
    from examples.aoa_detect import capture_build as cb
    from examples.aoa_detect.capture_system_build import build_dag, work_of
    from waveflow.build.build import BuildConfig
    from waveflow.toolchain.toolchain import find_vivado_path

    if not find_vivado_path():
        pytest.skip("XSI gate prerequisite missing: Vivado (xsim) and Vitis HLS")
    out = {}
    for nb in sorted({r[0][0] for r in _runs()}):
        dag, prefixes = build_dag(nb, [r for r in _runs() if r[0][0] == nb], readers=[], C=C)
        for run, p in prefixes.items():
            res = dag.run(BuildConfig(root_dir=cb.root_of(nb, C), params={}), through=f"{p}compare")
            bad = {k: r.message for k, r in res.items() if not r.success}
            if bad:
                pytest.fail(f"{p}compare: {bad}")
            out[run] = work_of(*run)
    return out


@pytest.fixture(scope="module")
def ran(runs):
    """Each run's system, run in pysim (the reference of every timing gate)."""
    from examples.aoa_detect.capture_system import capture_system

    out = {}
    for run in runs:
        s = capture_system(*run)
        s.run()
        out[run] = s
    return out


def _bundle(work, name: str, k: int) -> np.ndarray:
    from waveflow.utils.burst_io import read_burst_bundle

    bursts = read_burst_bundle(work / "xsi_run" / "vectors" / name)
    return (np.concatenate([np.asarray(b, dtype=np.uint64).reshape(-1, k) for b in bursts])
            if bursts else np.zeros((0, k), dtype=np.uint64))


def _cycles(work, name: str) -> np.ndarray:
    return np.fromfile(work / "xsi_run" / "vectors" / name / "cycles.bin", dtype="<u8").astype(int)


def _acc(work, k) -> np.ndarray:
    return _cycles(work, "samp_acc").reshape(-1, k.C * k.B // k.wpc)


#: Each run's notifications and drops (the counters, read back over the bus).
COUNTS = {"siteg": (11, 0), "churn12": (144, 0), "tight12": (96, 0), "full12": (26, 96), "hold12": (5, 0),
          "nohold12": (3, 0), "pulse12": (12, 0)}


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs(), ids=_xid)
def test_notifications_buffers_and_counters_equal_pysim(runs, run):
    """``compare`` clean; every notification word for word (``slot`` its buffer); the read-back -- each
    channel's buffer of the last block and every buffer still held, holding its block -- and the counters."""
    from examples.aoa_detect.capture_system import capture_system, check

    work = runs[run]
    cmp = json.loads((work / "compare.json").read_text(encoding="utf-8"))
    assert cmp["trace_mismatches"] == [], cmp["trace_mismatches"][:3]
    s = capture_system(*run)
    kc = s.kernel.bank_bits // 64
    check(_bundle(work, "notif", 2), _bundle(work, "out", kc), s.plan, where="XSI: ")
    k = s.plan.bench.k
    assert (k.counts["notified"], k.counts["dropped"]) == COUNTS[run[1]]
    assert len(_cycles(work, "notif")) == COUNTS[run[1]][0]


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs(), ids=_xid)
def test_every_bufalloc_as_the_sample_stage_took_it(runs, ran, run):
    """Off the waveform's bank writes (port B): each block's writes in each bank cover exactly its channels'
    buffers, each word once, the buffers first written in channel order -- so every channel's buffer of
    every block is the one pysim's BufAlloc gave it (all but the last block's BufAlloc, which no block
    follows)."""
    from examples.aoa_detect.capture_system_build import top
    from waveflow.utils.bram_trace import port_samples

    work, s = runs[run], ran[run]
    k = s.kernel
    lay, allocs, nblk = k.layout, k.decide.allocs, len(s.plan.sc.blocks)
    (manifest,) = json.loads((work / "hazards.json").read_text(encoding="utf-8"))
    vcd = work / f"{top(*run)}_trace.vcd"
    assert len(manifest["memories"]) == k.n_banks
    for b, m in enumerate(manifest["memories"]):
        ps = port_samples(vcd, manifest, "write", inst=m["inst"])
        w = np.nonzero((np.asarray(ps.en) != 0) & (np.asarray(ps.we) != 0))[0]
        addr = np.asarray(ps.addr)[w].astype(int)
        segs = np.split(np.arange(len(w)), np.nonzero(np.diff(w) > 8)[0] + 1)
        assert len(segs) == nblk, (b, len(segs))
        chans = [j for j in range(k.C) if lay.bank_of(j) == b]
        for n, idx in enumerate(segs):
            buf = np.arange(k.C) if n == 0 else allocs[n - 1]
            a = addr[idx]
            want = np.concatenate([lay.chan_addr(int(buf[j]), j) + np.arange(lay.chan_words) for j in chans])
            assert len(a) == len(want) and np.array_equal(np.sort(a), np.sort(want)), (b, n)
            first = list(dict.fromkeys((a // lay.chan_words).tolist()))
            assert first == [int(buf[j]) // lay.n_banks for j in chans], (b, n, first)


#: Words of the first block taken a cycle late at RTL (as the ring's, xsim 2025.1).
START_UP_STALLS = 1


@pytest.mark.xsi
@pytest.mark.parametrize("run", [r for r in _runs() if r[1] != "tight12"], ids=_xid)
def test_no_bufalloc_comes_after_the_next_blocks_first_word(runs, ran, run):
    """At the design's pacing (2,083 cycles a block) the sample task reads each block's BufAlloc before
    its words and never waits: every beat taken the cycle it is offered, the blocks 2,083 cycles apart --
    and pysim saw no BufAlloc late."""
    work, s = runs[run], ran[run]
    acc = _acc(work, s.kernel)
    assert acc.shape[0] == len(s.plan.sc.blocks)
    assert (np.diff(acc[1:], axis=1) == 1).all()
    assert (np.diff(acc[1:, 0]) == s.plan.sc.block_cycles).all()
    assert int((np.diff(acc[0]) != 1).sum()) <= START_UP_STALLS
    assert s.kernel.samples.alloc_late == 0


@pytest.mark.xsi
@pytest.mark.parametrize("run", [r for r in _runs() if r[1] == "tight12"], ids=_xid)
def test_back_to_back_each_block_waits_for_its_bufalloc(runs, ran, run):
    """With the blocks back to back every block after the first waits for its BufAlloc: the sample task
    takes the block's first two beats, then waits, and takes the third within two cycles of the BufAlloc's
    cycle in the model (``END_CYCLES_POOL_C12``, its first send slot) -- 46 / 57 cycles after the previous
    block's last word at 2 x 512, with none / twelve answers drained (one more at 4 x 256).  pysim counts
    each wait (``alloc_late``) but does not hold the source back."""
    work, s = runs[run], ran[run]
    acc = _acc(work, s.kernel)
    n = acc.shape[0]
    assert s.kernel.samples.alloc_late == n - 1
    model = s.kernel.decide.alloc_after
    for i in range(1, n):
        d = np.diff(acc[i])
        gaps = np.nonzero(d != 1)[0]
        assert gaps.tolist() == [1], (i, gaps.tolist())            # two beats, then the wait
        resume = int(acc[i][2] - acc[i - 1][-1])
        assert 0 <= resume - round(model[i - 1]) <= 2, (i, resume, model[i - 1])


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs(), ids=_xid)
def test_each_notification_is_at_the_pools_end_of_block(runs, ran, run):
    """Each notification's cycle after its block's last word (each backend's own), RTL against pysim on
    the pool's measured model (``capture.END_CYCLES_POOL_C12``): within a cycle, every one, at RTL never
    before pysim -- with catch-up (``POOL_CU_C12_CYCLES``) within a cycle either way (stream 1's departures
    caught up, ``hold12``'s at block 2 and ``pulse12``'s at 2, 6 and 10, a cycle before)."""
    work, s = runs[run], ran[run]
    last_r = _acc(work, s.kernel)[:, -1]
    last_p = np.asarray(s.kernel.decide.last_at)
    rn = _cycles(work, "notif")
    pn = [t * 250e6 for t, _w in s.notif_snk.arrivals]
    lr = [int(c - last_r[int(np.searchsorted(last_r, c) - 1)]) for c in rn]
    lp = [round(c - last_p[int(np.searchsorted(last_p, c) - 1)]) for c in pn]
    assert len(lr) == len(lp) == COUNTS[run[1]][0]
    lo = -1 if run[0][1] else 0
    assert all(lo <= a - b <= 1 for a, b in zip(lr, lp)), list(zip(lr, lp))[:8]


#: Each run's last notification and its reader's last word, xsim 2025.1 (Vitis HLS 2025.1, ``xczu48dr`` at
#: 4 ns), recorded 2026-11-30; the catch-up runs re-recorded 2026-12-01 after the catch-up fix (a cycle later
#: where its holds loop is a stage deeper: 2 x 512 at R = 4 and 8, 4 x 256 at R = 2; ``pulse12`` new); every
#: run re-recorded 2026-12-03 for the sample loop's registered energy tree (``plans/aoa_buffer_pool.md``, *The
#: capture's word energy at 4 ns*): each notification a cycle later, ``tight12``'s last 8 (its 8 blocks back to
#: back, each waiting a cycle longer for its BufAlloc), the read-back unchanged.
#: Exact: a cycle that moves is a behaviour change.
WANT_LAST: dict[str, tuple[int, int]] = {
    "cap_c12_2b_pool_r4_siteg": (32836, 55852), "cap_c12_2b_pool_r4_churn12": (24532, 34696),
    "cap_c12_2b_pool_r4_tight12": (12738, 22500), "cap_c12_2b_pool_r1_full12": (24514, 32136),
    "cap_c12_4b_pool_r4_siteg": (32837, 59500), "cap_c12_4b_pool_r4_churn12": (24533, 41992),
    "cap_c12_4b_pool_r4_tight12": (12746, 29796), "cap_c12_4b_pool_r1_full12": (24515, 37000),
    "cap_c12_2bcu_pool_r4_siteg": (32853, 55852), "cap_c12_2bcu_pool_r4_hold12": (20355, 34056),
    "cap_c12_2bcu_pool_r1_nohold12": (9936, 26044), "cap_c12_2bcu_pool_r2_hold12": (20353, 34056),
    "cap_c12_2bcu_pool_r8_hold12": (20355, 34056), "cap_c12_2bcu_pool_r2_pulse12": (49511, 63218),
    "cap_c12_4bcu_pool_r4_siteg": (32854, 59500), "cap_c12_4bcu_pool_r4_hold12": (20356, 37704),
    "cap_c12_4bcu_pool_r1_nohold12": (9936, 29996), "cap_c12_4bcu_pool_r2_hold12": (20356, 37704),
    "cap_c12_4bcu_pool_r8_hold12": (20356, 37704), "cap_c12_4bcu_pool_r2_pulse12": (49514, 66866),
}


@pytest.mark.xsi
@pytest.mark.parametrize("run", _runs(), ids=_xid)
def test_the_last_cycles_are_exact(runs, run):
    work = runs[run]
    last = (int(_cycles(work, "notif")[-1]), int(_cycles(work, "out")[-1]))
    assert last == WANT_LAST[_xid(run)], last
