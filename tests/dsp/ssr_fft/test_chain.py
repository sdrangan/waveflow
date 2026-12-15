"""The word-level chain (``waveflow.dsp.ssr_fft.chain``) against the RTL, beat for beat, its depths read
from the platform's records (``plans/ssr_fft_platform_ledger.md`` Stage 2).

``examples/ssr_fft/backpressure.json`` records ``SsrFft`` at RTL -- Vitis HLS / xsim 2025.1, ``xczu48dr`` at
250 MHz; ``L = 64, 256, 1024``, either commutator, either reorder, either boundary, forward, inverse and the
runtime direction -- 24 frames back to back or with random gaps, the sink dropping TREADY on 0-75% of cycles:
the cycle of every input and output beat.  Replayed through
:class:`~waveflow.dsp.ssr_fft.chain.Chain` -- the testbench driver's offers, the sink BFM's own stall pattern
(``policy.stalled``) -- every beat must come out on the same cycle.  ``examples/ssr_fft/gaps.json`` records
every frame's latency and interval at ``L`` = 16 to 4096, back to back, at constant gaps and at random
gaps: the chain must give each.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from waveflow.dsp.ssr_fft.calib import chain_depths, default_platform, depths_from_hops
from waveflow.dsp.ssr_fft import hls
from waveflow.dsp.ssr_fft.chain import DelayModel, chain_for, modelled, task_groups
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.dsp.ssr_fft.model import Geometry
from waveflow.simulation.policy import stalled
from waveflow.simulation.simulation import Simulation

HERE = Path(__file__).resolve().parents[3] / "examples" / "ssr_fft"
RECORD = HERE / "backpressure.json"
RUNS = json.loads(RECORD.read_text(encoding="utf-8"))["runs"] if RECORD.exists() else {}
GAPS = HERE / "gaps.json"
GAP_RUNS = ({k: r for k, r in json.loads(GAPS.read_text(encoding="utf-8"))["runs"].items()
             if r["commutator"] == "buffer"} if GAPS.exists() else {})
#: The BFMs' cycle of the first input beat (their counts start at 1, the driver offers from the next).
START = 2

#: The depths fitted by hand to the two traced ``L = 64`` runs before they were records (Vitis HLS / xsim
#: 2025.1): what the records must give back.
HAND_FIT = {
    "fixed": {"in_reg": 1, "tp0": 1, "tp1": 1, "st0": 3, "cm0": 1, "st1": 3, "cm1": 1, "st2": 2,
              "rc": 1, "rp": 1},
    "runtime": {"in_reg": 1, "tp0": 1, "tp1": 1, "st0": 3, "cm0": 1, "st1": 4, "cm1": 1, "st2": 2,
                "rc": 1, "rp": 1},
}


def _fft(L: int, direction: str = "fixed", inverse: bool = False, reorder: str = "pingpong",
         lanes: bool = False, commutator: str = "buffer") -> SsrFft:
    return SsrFft(name="f", sim=Simulation(), L=L, direction=direction, inverse=inverse, reorder=reorder,
                  lanes=lanes, commutator=commutator)


def _chain(L: int, direction: str = "fixed", **build):
    fft = _fft(L, direction, **build)
    return chain_for(fft.geo, chain_depths(fft, default_platform()), reorder=fft.reorder, lanes=fft.lanes,
                     commutator=fft.commutator)


def drive(L: int, direction: str, n: int, gaps: list[int], *, seed: int = 0, stall_pct: int = 0,
          start: int = START, dir_beats=(), **build) -> tuple[list[int], list[int]]:
    """The chain under the testbench's driver (a frame's words a cycle apart, *gaps* idle cycles between
    frames) and the sink BFM's stall pattern: each input and output beat's cycle.  *build*: ``inverse``,
    ``reorder``, ``lanes`` -- the build the run measured."""
    ch = _chain(L, direction, **build)
    nw = Geometry(L).n_words
    dirs = [start + x for x in dir_beats]
    ins, outs = [], []
    offer_at, t, k = start, 0, 0
    while len(outs) < n:
        t += 1
        while k < len(dirs) and dirs[k] < t:
            k += 1
        offered = ch.n_in < n and t >= offer_at
        took, gave = ch.step(offered, not stalled(seed, t - 1, stall_pct), k)
        if took:
            ins.append(t)
            f, w = divmod(ch.n_in, nw)
            offer_at = t + 1 + (gaps[f - 1] if w == 0 and 0 < f <= len(gaps) else 0)
        if gave:
            outs.append(t)
        assert t < 1_000_000, "the chain stopped"
    return ins, outs


def replay(rec: dict) -> tuple[list[int], list[int]]:
    """A backpressure.json run: each input and output beat's cycle, from the first input's.  A runtime
    build's direction words arrive when the RTL's direction port took them."""
    nw, n = Geometry(rec["L"]).n_words, len(rec["rtl"]["in_beats"])
    ins, outs = drive(rec["L"], rec.get("direction", "fixed"), n, rec.get("gaps") or [0] * (n // nw - 1),
                      seed=rec["seed"], stall_pct=rec["stall_pct"],
                      start=rec["rtl"].get("first_in_cycle", START), dir_beats=rec["rtl"].get("dir_beats", []),
                      inverse=rec.get("inverse", False), reorder=rec.get("reorder", "pingpong"),
                      lanes=rec.get("lanes", False), commutator=rec.get("commutator", "buffer"))
    return [x - ins[0] for x in ins], [x - ins[0] for x in outs]


@pytest.mark.skipif(not RUNS, reason="examples/ssr_fft/backpressure.json not present")
@pytest.mark.parametrize("key", sorted(RUNS))
def test_chain_reproduces_every_rtl_beat(key):
    rec = RUNS[key]
    ins, outs = replay(rec)
    assert ins == rec["rtl"]["in_beats"]
    assert outs == rec["rtl"]["out_beats"]


def _frames(L: int, run: dict) -> tuple[list[int], list[int]]:
    """A gaps.json run through the chain, the sink never stalling: each frame's latency (its first input
    beat to its last output beat) and the intervals between frames' last output beats."""
    nw = Geometry(L).n_words
    gaps = list(run["gaps"])
    ins, outs = drive(L, "fixed", (len(gaps) + 1) * nw, gaps)
    done = [outs[(f + 1) * nw - 1] for f in range(len(gaps) + 1)]
    lat = [d - ins[f * nw] for f, d in enumerate(done)]
    return lat, [b - a for a, b in zip(done, done[1:])]


@pytest.mark.skipif(not GAP_RUNS, reason="examples/ssr_fft/gaps.json not present")
@pytest.mark.parametrize("key", sorted(GAP_RUNS))
def test_chain_gives_every_frames_latency_and_interval(key):
    """Every gaps.json run of the buffered build -- back to back, each constant gap, random gaps -- through
    the chain whose depths are the platform record's: each frame's latency and interval as at RTL."""
    rec = GAP_RUNS[key]
    for name, run in [*((f"const {g}", r) for g, r in rec["const"].items()), ("random", rec["random"])]:
        lat, interval = _frames(rec["L"], run)
        assert interval == run["interval"], (key, name)
        assert lat == run["latency"], (key, name)


@pytest.mark.parametrize("direction", sorted(HAND_FIT))
def test_the_records_give_back_the_hand_fitted_depths(direction):
    fft = _fft(64, direction)
    assert chain_depths(fft, default_platform()) == HAND_FIT[direction]


def test_depths_follow_from_the_hops():
    """``hop = group + p + 1``; the output's hop a cycle more (the port's slice)."""
    groups = {"a": 0, "b": 4, "c": 16}
    hops = [["a", "in", 2], ["a", "stage", 4], ["b", "commutator_buf", 6], ["out", "out", 19]]
    assert depths_from_hops(groups, list(groups), hops) == {"a": 3, "b": 1, "c": 1}


def test_a_build_not_modelled_or_not_measured_is_refused():
    geo = Geometry(64)
    depths = HAND_FIT["fixed"]
    assert chain_for(geo, depths).tasks
    # every structure the block builds is modelled; a name it does not have is refused, naming what is
    assert all(modelled(reorder=r, commutator=c, lanes=ln) for r in hls.REORDERS for c in hls.COMMUTATORS
               for ln in (False, True))
    with pytest.raises(ValueError, match="models commutator='buffer' or 'delay'"):
        chain_for(geo, depths, commutator="systolic")
    with pytest.raises(ValueError, match="no measured depth"):
        chain_for(geo, {k: v for k, v in depths.items() if k != "st1"})
    assert list(task_groups(geo)) == list(depths)
    # pysim="words" on a configuration the platform has not measured: refused, naming the command
    with pytest.raises(ValueError, match="ssr_fft_calibrate"):
        SsrFft(name="f", sim=Simulation(), L=64, inverse=True, reorder="pingpong", pysim="words")


@pytest.mark.parametrize("d", [1, 4, 16])
def test_the_delay_commutators_tick_is_cycle_refs(d):
    """:class:`DelayModel`'s input side against ``cycle_ref.CommutatorTask`` (the C++ body statement for
    statement), words arriving with random gaps inside and between groups: the same words leave, in order,
    on the same tick -- the bubble groups, the stalls and the hold of a word that comes in during a bubble
    group included."""
    from collections import deque

    import numpy as np

    from waveflow.dsp.ssr_fft.cycle_ref import CommutatorTask

    for seed in range(8):
        rng = np.random.default_rng(seed)
        n = 4 * d * 6
        gaps = {i: int(rng.integers(0, 3 * d)) for i in range(n) if rng.random() < 0.2}
        ref, model = CommutatorTask(d), DelayModel("cm", (4 - 1) * d, 1, d=d)
        fin_ref, fin_model = deque(), deque()
        out_ref: list = []
        got_ref, got_model = [], []
        nxt, wait = 0, gaps.get(0, 0)
        for c in range(20 * n + 40 * d):
            if nxt < n:
                if wait:
                    wait -= 1
                else:
                    word = (4 * nxt, 4 * nxt + 1, 4 * nxt + 2, 4 * nxt + 3)
                    fin_ref.append(word)
                    fin_model.append(word)
                    nxt += 1
                    wait = gaps.get(nxt, 0)
            k = len(out_ref)
            ref.step(fin_ref, out_ref)
            got_ref += [c] * (len(out_ref) - k)
            _, took, out = model.tick(bool(fin_model))
            if took:
                fin_model.popleft()
            if out is not None:
                got_model.append((c, out))
        assert len(got_ref) == n, (d, seed)
        assert got_model == [(c, i) for i, c in enumerate(got_ref)], (d, seed)
        assert not model.holds()
