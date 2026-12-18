"""Step C3 of plans/docs_and_first_answer.md Part C: the channel estimator's golden (examples/chest_kr)."""

from __future__ import annotations

import numpy as np
import pytest

from examples.chest_kr import golden as g
from examples.chest_kr import workload as wl
from waveflow.utils import complexutils as cx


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


# -- the profile-aware Wiener filter ------------------------------------------------------------------

@pytest.fixture(scope="module")
def munich20():
    return wl.make_scenario(env="munich", snr_db=20, n_slots=8), g.history("munich", 20, 8)


def test_the_hosts_profile_has_the_users_delay_spread(munich20) -> None:
    """Where the spread spans a few 10 ns delay bins, the profile the host estimates from the history
    has the true profile's RMS delay spread, within 30 %."""
    s, hist = munich20
    hh = g.ls(hist.pilots_rx(), hist.pilots_tx()[:, None, :])

    def rms(p, tau):
        return np.sqrt(np.sum(p * tau**2) - np.sum(p * tau) ** 2)

    for i in range(s.n_slots):
        p, tau = g.estimate_pdp(hh[i], s.noise_var)
        assert p.sum() == pytest.approx(1.0) and (p >= 0).all()
        assert rms(p, tau) == pytest.approx(rms(*s.pdp(i)), rel=0.3)


def test_the_wiener_table_is_two_phases_plus_the_edges(munich20) -> None:
    s, hist = munich20
    idx, w = g.host_taps(s, hist)[0]
    assert idx.shape == w.shape == (wl.N_SC, g.T_WIENER)
    assert g.table_rows() == 2 + 2 * (g.T_WIENER - 1)                # 130 rows, not 3,276
    mid = wl.N_SC // 2
    assert np.allclose(w[mid + 2], w[mid]) and np.allclose(w[mid + 3], w[mid + 1])
    assert np.abs(idx - np.arange(wl.N_SC)[:, None] // 2).max() <= g.T_WIENER   # the nearest pilots


@pytest.mark.parametrize("env", ["street_canyon", "munich"])
def test_the_wiener_taps_fit_their_format_with_no_saturation(env) -> None:
    """The largest tap is at the highest SNR (the filter narrows); every component, divided by sqrt(2),
    stays well inside <18, 1>'s [-1, 1)."""
    s = wl.make_scenario(env=env, snr_db=30, n_slots=8)
    for _, w in g.host_taps(s, g.history(env, 30, 8)):
        assert max(np.abs(w.real).max(), np.abs(w.imag).max()) / np.sqrt(2) < 0.75


def _exact(yq, xq, idx, wq):
    """The golden's sum in exact arithmetic (Python integers scaled by powers of two, via float64,
    which holds every value here exactly: under 53 bits), before the one rounding."""
    y = g.to_complex(yq, g.Y_FMT)
    x = g.to_complex(xq, g.XQ_FMT)
    hp = y * np.conj(x)
    return np.einsum("...kt,kt->...k", hp[..., idx], g.to_complex(wq, g.W_FMT))


@pytest.mark.parametrize("table", ["wiener", *g.SIGMAS])
def test_the_fixed_golden_is_the_exact_sum_rounded_once_to_half_a_step(table) -> None:
    s = wl.make_scenario(env="munich", snr_db=10, n_slots=2)
    if table == "wiener":
        idx, w = g.host_taps(s, g.history("munich", 10, 2))[0]
        wq = g.quantize_taps(w)
    else:
        idx, wq = g.quantize_weights(table)
    yq = g.quantize_y(s.pilots_rx())
    xq = g.pilot_signs(s.pilots_tx())[:, None, :]
    v, f = g.estimate_fixed(yq, xq, idx, wq)
    got = g.to_complex(v, f)
    want = _exact(yq, xq, idx, wq)
    half = 2.0 ** -f.frac_bits / 2
    assert np.abs(got.real - want.real).max() <= half and np.abs(got.imag - want.imag).max() <= half


def test_the_corner_saturates_it_does_not_wrap() -> None:
    """The worst case: every pilot at full scale on both components with the same sign product.  An LS
    component reaches |yr| + |yi| = 8 (inside <18, 5>), and the estimate 8 / sqrt(2) = 5.7, past the
    output's [-4, 4): it must clip to the largest positive value, not wrap to a negative one."""
    idx, wq = g.quantize_weights(g.SIGMA)
    top = (1 << (g.Y_FMT.W - 1)) - 1
    yq = cx.make_complex(np.full(wl.PILOTS.size, top), np.full(wl.PILOTS.size, -top), g.Y_FMT)
    xq = cx.make_complex(np.ones(wl.PILOTS.size, np.int64), -np.ones(wl.PILOTS.size, np.int64), g.XQ_FMT)
    v, f = g.estimate_fixed(yq, xq, idx, wq)
    assert (cx.re_of(v) == (1 << (f.W - 1)) - 1).all()


def test_ls_holds_its_corner_exactly() -> None:
    """LS is a product by a sign (``cx.cmult_sign``) into ``<18, 5>``: a part is ``+-yr +- yi``, and at
    the FFT output's minimum, ``-(-4) - (-4) = 8``, which one bit fewer (``<17, 4>``, ``[-8, 8)``) would
    wrap."""
    lo = -(1 << (g.Y_FMT.W - 1))
    yq = cx.make_complex(np.array([lo]), np.array([lo]), g.Y_FMT)                  # -4 - 4j
    xq = cx.make_complex(np.array([-1]), np.array([-1]), g.XQ_FMT)                 # -1 - j
    assert g.HP_FMT == cx.cmult_sign_format(g.Y_FMT) and (g.HP_FMT.W, g.HP_FMT.int_bits) == (18, 5)
    assert g.to_complex(g.ls_fixed(yq, xq), g.HP_FMT)[0] == 8 + 0j                # (-4 - 4j)(-1 + j)


def test_pilot_signs_times_their_scale_are_the_pilots() -> None:
    s = wl.make_scenario(n_slots=1)
    xq = g.to_complex(g.pilot_signs(s.pilots_tx()), g.XQ_FMT)
    assert np.allclose(xq / np.sqrt(2), s.pilots_tx())


@pytest.mark.parametrize("env", ["street_canyon", "munich"])
def test_the_fixed_point_loss_is_under_a_hundredth_of_a_db(env) -> None:
    """brief.md's target, at 30 dB where quantization matters most: the fixed-point golden's SNDR is the
    float filter's."""
    s = wl.make_scenario(env=env, snr_db=30, n_slots=2)
    hist = g.history(env, 30, 2)
    assert abs(g.sndr_db(s, g.estimate_wiener_fixed(s, hist)) - g.sndr_db(s, g.estimate_wiener(s, hist))) < 0.01
    for sigma in g.SIGMAS:
        assert abs(g.sndr_db(s, g.estimate_fixed_scenario(s, sigma)) - g.sndr_db(s, g.estimate_float(s, sigma))) < 0.01


@pytest.mark.parametrize("env", ["street_canyon", "munich"])
def test_the_estimators_rank_as_chosen_and_the_genie_bounds_them(env) -> None:
    """At 0 dB: the profile-aware Wiener filter beats the best Gaussian width, which beats linear
    interpolation; the genie (all pilots, the true profile) is below them all."""
    s = wl.make_scenario(env=env, snr_db=0, n_slots=4)
    lin = g.sndr_loss_db(s, g.estimate_linear(s))
    kr = min(g.sndr_loss_db(s, g.estimate_float(s, sig)) for sig in g.SIGMAS)
    wie = g.sndr_loss_db(s, g.estimate_wiener(s, g.history(env, 0, 4)))
    genie = g.sndr_loss_db(s, g.estimate_lmmse(s))
    assert genie < wie < kr < lin


@pytest.mark.parametrize(("env", "snrs", "target"), [("street_canyon", (0, 10, 20), 0.25),
                                                      ("munich", (5, 10), 0.25),
                                                      ("munich", (0, 15, 20), 0.35)])
def test_the_wiener_filter_meets_the_sndr_loss_target(env, snrs, target) -> None:
    """The brief's target, < 0.25 dB, in the street canyon from 0 to 20 dB and in Munich around 10 dB;
    elsewhere in Munich, whose echoes reach 2.5 us past the 65 pilots' reach of 2 x 65 x 30 kHz, within
    0.35 dB (curves.py)."""
    for snr in snrs:
        s = wl.make_scenario(env=env, snr_db=snr, n_slots=8)
        assert g.sndr_loss_db(s, g.estimate_wiener_fixed(s, g.history(env, snr, 8))) < target


def test_a_long_delay_spread_at_high_snr_wants_the_narrow_kernel() -> None:
    """Why the Gaussian baseline needs a menu: in Munich at 30 dB the widest kernel's bias floors it, the narrowest does not."""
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
