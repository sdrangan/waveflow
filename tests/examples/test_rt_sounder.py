"""examples/rt_sounder (plans/sionna_rt/sionna_rt.md, M5): the ray-traced channel sounder, on the shot
buffers: RfShotTx plays a Zadoff-Chu sequence from memory, RtChannel is the street, RfShotRx captures.

Runs without Sionna: the channel is the committed ``examples/rt_sounder/data/street_canyon`` file.
``tests/rfenv/test_no_sionna.py`` runs this module under the Sionna import blocker too.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from examples.rt_sounder.rt_sounder import (
    BLKSIZE,
    FULL_SCALE,
    NSAMP,
    SAMP_RATE,
    SPEC,
    TAP_WINDOW_DB,
    TARGET_DBFS,
    ZC_AMPLITUDE,
    capture_window,
    captured,
    channel,
    compare_taps,
    estimate_taps,
    n_dropped,
    responses,
    run_sounder,
)
from waveflow.hw.rf_shot_tx import SHOT_LOADED
from waveflow.rfenv.apply import taps


def test_the_committed_channel_belongs_to_the_scene():
    # load_or_trace(..., retrace="never") refuses a file traced for another spec.
    ps = channel()
    assert ps.manifest["spec_hash"] == SPEC.hash()
    assert (ps.n_rx_ch, ps.n_tx_ch) == (1, 1) and int(ps.valid.sum()) == 5


def test_the_channel_has_a_cluster_and_a_distant_echo():
    """Taps above −30 dB: the cluster across lags 23-37 and the echo at lags 43-44."""
    ps = channel()
    h = taps(ps, SAMP_RATE, 0, math.ceil(ps.max_delay() * SAMP_RATE) + 4)[0, 0, 0]
    db = 20 * np.log10(np.abs(h) / np.abs(h).max())
    strong = np.flatnonzero(db > -30).tolist()
    assert strong == list(range(23, 38)) + [43, 44]
    assert int(np.argmax(np.abs(h))) in (30, 31)


# ---------------------------------------------------------------------------
# The sounder (AC7): host -> RfShotTx -> DAC -> RtChannel -> ADC -> RfShotRx -> host
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def sounded():
    return run_sounder()


def test_the_load_is_answered_and_played(sounded):
    """The host's one load is answered SHOT_LOADED, and the transmitter played it round and round."""
    tb = sounded
    assert responses(tb) == [(0, SHOT_LOADED)]
    assert tb.tx.n_plays >= 2


def test_the_loop_ran_clean(sounded):
    """Nothing lost anywhere on the loop: no RF edge refused a block, the DAC was never starved, the
    channel dropped nothing, and the receiver placed every word -- under absolute indexing a drop
    costs a whole window, so a host that kept up is part of the claim."""
    tb = sounded
    tb.chan.assert_ran()
    assert tb.chan.dropped_blocks == 0
    assert int(tb.dac_if.overrun) == 0 and int(tb.adc_if.overrun) == 0
    assert int(tb.dac_if.underrun) == 0
    assert int(tb.rx.n_dropped) == 0 and n_dropped(tb) == 0
    y = np.array(list(captured(tb).values()))
    assert max(np.abs(y.real).max(), np.abs(y.imag).max()) < FULL_SCALE


def test_a_whole_settled_period_reaches_the_host(sounded):
    """The host gets one whole period of the sequence, contiguous, after the loop has settled."""
    k0, y = capture_window(sounded)
    assert y.size == NSAMP and k0 > 0


def test_the_strongest_tap_sits_at_the_target_level(sounded):
    """AC7's setting: ``gain_db`` puts the strongest tap's share of the ZC at −10 dBFS."""
    tb = sounded
    h = estimate_taps(tb)
    # The strongest tap's share at the ADC, in sqrt(W): the DAC's amplitude through the tap and gain.
    amp = 10 ** (tb.gain_db / 20) * np.abs(h).max() * ZC_AMPLITUDE * FULL_SCALE
    level = 20 * math.log10(amp / FULL_SCALE)
    assert abs(level - TARGET_DBFS) <= 0.5


def test_the_sounder_recovers_the_ray_traced_taps(sounded):
    """AC7: every tap within 30 dB of the strongest at the same lag, |h|^2 within 0.5 dB."""
    cmp = compare_taps(sounded.paths, estimate_taps(sounded))
    print("\n" + cmp.table())
    assert [r[0] for r in cmp.rows] == list(range(23, 38)) + [43, 44]
    assert cmp.peak_lags[0] == cmp.peak_lags[1]
    assert cmp.worst_db <= 0.5, cmp.table()
    # The same lags both ways: nothing the estimate puts above the window (with the same 0.5 dB)
    # sits at a lag where Sionna has no such tap.
    assert cmp.spurious[1] <= -TAP_WINDOW_DB + 0.5, cmp.table()


def test_only_the_declared_latency_passes_ac7(sounded):
    """The comparison has teeth: read at any other latency within a block either way -- one sample
    early or late, or a whole converter hop -- the same estimate fails AC7."""
    h = estimate_taps(sounded)
    passing = [
        s
        for s in range(-BLKSIZE, BLKSIZE + 1)
        if compare_taps(sounded.paths, np.roll(h, s)).worst_db <= 0.5
    ]
    assert passing == [0]
