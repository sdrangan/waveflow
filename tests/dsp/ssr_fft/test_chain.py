"""The word-level chain (``waveflow.dsp.ssr_fft.chain``) against the RTL, beat for beat, its depths read
from the platform's records (``plans/ssr_fft_platform_ledger.md`` Stage 2).

``examples/ssr_fft/backpressure.json`` records ``SsrFft`` (``L = 64``, buffered commutators, ping-pong reorder)
at RTL -- Vitis HLS / xsim 2025.1, ``xczu48dr`` at 250 MHz -- 24 frames back to back or with random gaps, the
sink dropping TREADY on 0-75% of cycles: the cycle of every input and output beat.  Replayed through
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
from waveflow.dsp.ssr_fft.chain import chain_for, task_groups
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
         lanes: bool = False) -> SsrFft:
    return SsrFft(name="f", sim=Simulation(), L=L, direction=direction, inverse=inverse, reorder=reorder,
                  lanes=lanes)


def _chain(L: int, direction: str = "fixed", **build):
    fft = _fft(L, direction, **build)
    return chain_for(fft.geo, chain_depths(fft, default_platform()), reorder=fft.reorder, lanes=fft.lanes)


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
                      lanes=rec.get("lanes", False))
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
    for kw in ({"commutator": "delay"},):
        with pytest.raises(ValueError, match="models"):
            chain_for(geo, depths, **kw)
    with pytest.raises(ValueError, match="no measured depth"):
        chain_for(geo, {k: v for k, v in depths.items() if k != "st1"})
    assert list(task_groups(geo)) == list(depths)
    # pysim="words" on a configuration the platform has not measured: refused, naming the command
    with pytest.raises(ValueError, match="ssr_fft_calibrate"):
        SsrFft(name="f", sim=Simulation(), L=64, inverse=True, reorder="pingpong", pysim="words")
