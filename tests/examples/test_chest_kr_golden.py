"""Step C3 of plans/docs_and_first_answer.md Part C: the channel estimator's golden (examples/chest_kr)."""

from __future__ import annotations

import numpy as np
import pytest

from examples.chest_kr import golden as g
from examples.chest_kr import workload as wl
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp


@pytest.mark.parametrize("sigma", g.SIGMAS)
def test_the_hosts_weights_are_normalized_and_a_two_phase_fir_away_from_the_edges(sigma) -> None:
    w = g.kr_weights(sigma)
    assert np.allclose(w.sum(axis=1), 1.0) and (w >= 0).all()
    idx, tw = g.taps(sigma)
    assert tw.shape == (wl.N_SC, g.n_taps(sigma)) and np.allclose(tw.sum(axis=1), 1.0)
    assert np.allclose(np.take_along_axis(w, idx, 1) * (tw > 0), tw)      # the FIR is the weights
    rows = g.polyphase_rows(sigma)
    assert rows["phases"].shape == (2, g.n_taps(sigma))
    # What the hardware holds: two rows, plus the edge rows -- a few dozen, not 3,276.
    assert rows["edge_rows"] <= 2 * g.win_for(sigma) + 1
    mid = wl.N_SC // 2
    assert np.allclose(tw[mid + 2], tw[mid]) and np.allclose(tw[mid + 3], tw[mid + 1])


@pytest.mark.parametrize("sigma", g.SIGMAS)
def test_the_weights_fit_their_format_with_no_saturation(sigma) -> None:
    _, tw = g.taps(sigma)
    assert (tw / np.sqrt(2)).max() < 1 - 2.0 ** -g.W_FMT.frac_bits          # <18, 1> holds [-1, 1)


def _exact(yq, xq, idx, wq):
    """The golden's sum in exact arithmetic (Python integers scaled by powers of two, via float64,
    which holds every value here exactly: under 53 bits), before the one rounding."""
    y = g.to_complex(yq, g.Y_FMT)
    x = g.to_complex(xq, g.XQ_FMT)
    hp = y * np.conj(x)
    return np.einsum("...kt,kt->...k", hp[..., idx], fp.to_float(wq, g.W_FMT))


@pytest.mark.parametrize("sigma", g.SIGMAS)
def test_the_fixed_golden_is_the_exact_sum_rounded_once_to_half_a_step(sigma) -> None:
    s = wl.make_scenario(env="munich", snr_db=10, n_slots=2)
    idx, wq = g.quantize_weights(sigma)
    yq = g.quantize_y(s.pilots_rx())
    xq = g.pilot_signs(s.pilots_tx())[:, None, :]
    v, f = g.estimate_fixed(yq, xq, idx, wq)
    got = g.to_complex(v, f)
    want = _exact(yq, xq, idx, wq)
    half = 2.0 ** -f.frac_bits / 2
    assert np.abs(got.real - want.real).max() <= half and np.abs(got.imag - want.imag).max() <= half


def test_the_corner_saturates_it_does_not_wrap() -> None:
    """The worst case: every pilot at full scale on both components with the same sign product.  An LS
    component reaches |yr| + |yi| = 8 (inside <19, 6>), and the estimate 8 / sqrt(2) = 5.7, past the
    output's [-4, 4): it must clip to the largest positive value, not wrap to a negative one."""
    idx, wq = g.quantize_weights(g.SIGMA)
    top = (1 << (g.Y_FMT.W - 1)) - 1
    yq = cx.make_complex(np.full(wl.PILOTS.size, top), np.full(wl.PILOTS.size, -top), g.Y_FMT)
    xq = cx.make_complex(np.ones(wl.PILOTS.size, np.int64), -np.ones(wl.PILOTS.size, np.int64), g.XQ_FMT)
    v, f = g.estimate_fixed(yq, xq, idx, wq)
    assert (cx.re_of(v) == (1 << (f.W - 1)) - 1).all()


def test_pilot_signs_times_their_scale_are_the_pilots() -> None:
    s = wl.make_scenario(n_slots=1)
    xq = g.to_complex(g.pilot_signs(s.pilots_tx()), g.XQ_FMT)
    assert np.allclose(xq / np.sqrt(2), s.pilots_tx())


@pytest.mark.parametrize("env", ["street_canyon", "munich"])
def test_the_fixed_point_loss_is_under_a_tenth_of_a_db(env) -> None:
    """brief.md's target, at 30 dB where quantization matters most."""
    s = wl.make_scenario(env=env, snr_db=30, n_slots=2)
    for sigma in g.SIGMAS:
        loss = g.nmse_db(g.estimate_fixed_scenario(s, sigma), s.h) - g.nmse_db(g.estimate_float(s, sigma), s.h)
        assert abs(loss) < 0.1


@pytest.mark.parametrize("env", ["street_canyon", "munich"])
def test_kernel_regression_beats_linear_at_low_snr_and_the_genie_bounds_both(env) -> None:
    s = wl.make_scenario(env=env, snr_db=0, n_slots=2)
    lin = g.nmse_db(g.estimate_linear(s), s.h)
    best = min(g.nmse_db(g.estimate_float(s, sig), s.h) for sig in g.SIGMAS)
    genie = g.nmse_db(g.estimate_lmmse(s), s.h)
    assert best < lin - 5 and genie < best


def test_a_long_delay_spread_at_high_snr_wants_the_narrow_kernel() -> None:
    """Why there is a menu: in Munich at 30 dB the widest kernel's bias floors it, the narrowest does not."""
    s = wl.make_scenario(env="munich", snr_db=30, n_slots=2)
    r = {sig: g.nmse_db(g.estimate_float(s, sig), s.h) for sig in g.SIGMAS}
    assert r[1.0] < r[3.0] < r[6.0] and r[6.0] > -15


def test_the_equalizer_with_the_true_channel_gains_the_four_antennas() -> None:
    """With the true channel the SNDR is the SNR plus the array gain, 10 log10 4 = 6 dB, less a little for
    the fading across resource elements."""
    s = wl.make_scenario(env="street_canyon", snr_db=20, n_slots=2)
    assert 20 + 6 - 1 < g.sndr_db(s, s.h) < 20 + 6 + 0.1


def test_the_sndr_loss_of_linear_interpolation_is_the_theorys() -> None:
    """The metric's check: linear interpolation's error is sigma^2 on a pilot and about sigma^2 / 2 between
    two, so the equalizer sees (1 + 0.75) sigma^2 of noise and distortion -- a loss of 10 log10 1.75 =
    2.43 dB, whatever the SNR (here 20 dB, the canyon, where interpolation itself is nearly exact)."""
    s = wl.make_scenario(env="street_canyon", snr_db=20, n_slots=2)
    assert g.sndr_loss_db(s, g.estimate_linear(s)) == pytest.approx(10 * np.log10(1.75), abs=0.1)
    assert g.sndr_loss_db(s, s.h) == 0.0
