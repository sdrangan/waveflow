"""The word-level chain (``waveflow.dsp.ssr_fft.chain``) against the RTL, beat for beat.

``examples/ssr_fft/backpressure.json`` records ``SsrFft`` (``L = 64``, buffered commutators, ping-pong reorder)
at RTL -- Vitis HLS / xsim 2025.1, ``xczu48dr`` at 250 MHz -- 24 frames back to back or with random gaps, the
sink dropping TREADY on 0-75% of cycles: the cycle of every input and output beat.  Replayed through
:class:`~waveflow.dsp.ssr_fft.chain.Chain` -- the testbench driver's offers, the sink BFM's own stall pattern
(``policy.stalled``) -- every beat must come out on the same cycle.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from waveflow.dsp.ssr_fft.chain import chain_for, measured
from waveflow.dsp.ssr_fft.model import Geometry
from waveflow.simulation.policy import stalled

RECORD = Path(__file__).resolve().parents[3] / "examples" / "ssr_fft" / "backpressure.json"
RUNS = json.loads(RECORD.read_text(encoding="utf-8"))["runs"] if RECORD.exists() else {}
#: The BFMs' cycle of the first input beat (their counts start at 1, the driver offers from the next).
START = 2


def replay(rec: dict) -> tuple[list[int], list[int]]:
    """The chain under the run's driver and sink: each input and output beat's cycle, from the first input's.
    A runtime build's direction words arrive when the RTL's direction port took them."""
    geo = Geometry(rec["L"], runtime=rec.get("direction") == "runtime")
    ch = chain_for(geo)
    nw, n = geo.n_words, len(rec["rtl"]["in_beats"])
    gaps = rec.get("gaps") or [0] * (n // nw - 1)
    start = rec["rtl"].get("first_in_cycle", START)
    dirs = [start + x for x in rec["rtl"].get("dir_beats", [])]
    ins, outs = [], []
    offer_at, t, k = start, 0, 0
    while len(outs) < n:
        t += 1
        while k < len(dirs) and dirs[k] < t:
            k += 1
        offered = ch.n_in < n and t >= offer_at
        took, gave = ch.step(offered, not stalled(rec["seed"], t - 1, rec["stall_pct"]), k)
        if took:
            ins.append(t)
            f, w = divmod(ch.n_in, nw)
            offer_at = t + 1 + (gaps[f - 1] if w == 0 and 0 < f <= len(gaps) else 0)
        if gave:
            outs.append(t)
        assert t < 100_000, "the chain stopped"
    return [x - ins[0] for x in ins], [x - ins[0] for x in outs]


@pytest.mark.skipif(not RUNS, reason="examples/ssr_fft/backpressure.json not present")
@pytest.mark.parametrize("key", sorted(RUNS))
def test_chain_reproduces_every_rtl_beat(key):
    rec = RUNS[key]
    ins, outs = replay(rec)
    assert ins == rec["rtl"]["in_beats"]
    assert outs == rec["rtl"]["out_beats"]


def test_a_build_not_measured_is_refused():
    assert measured(Geometry(64), reorder="pingpong", commutator="buffer", lanes=False)
    for kw in ({"reorder": "sob"}, {"commutator": "delay"}, {"lanes": True}):
        args = {"reorder": "pingpong", "commutator": "buffer", "lanes": False, **kw}
        with pytest.raises(ValueError, match="measured"):
            chain_for(Geometry(64), **args)
    with pytest.raises(ValueError, match="L = 256"):
        chain_for(Geometry(256))
