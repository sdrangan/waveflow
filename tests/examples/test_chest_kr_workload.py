"""Step C2 of plans/docs_and_first_answer.md Part C: the channel estimator's workload (examples/chest_kr)."""

from __future__ import annotations

import numpy as np
import pytest

from examples.chest_kr import workload as wl


def test_the_numerology_is_the_briefs() -> None:
    assert wl.FS_HZ == 122.88e6 and wl.PILOTS.size == 1638 and wl.PILOTS[-1] == wl.N_SC - 2
    # A symbol at 250 MHz: 8,919 cycles with the normal CP (brief.md).
    assert round((wl.N_FFT + wl.CP) / wl.FS_HZ * 250e6) == 8919


@pytest.mark.parametrize("bits", [2, 4])
def test_qam_has_unit_power_and_every_point(bits) -> None:
    pts = wl.qam(bits, np.arange(1 << bits))
    assert len(set(np.round(pts, 9))) == 1 << bits
    assert np.mean(np.abs(pts) ** 2) == pytest.approx(1.0)


def test_a_scenario_is_a_function_of_its_seed_and_the_channel_does_not_depend_on_snr() -> None:
    a = wl.make_scenario(seed=3, snr_db=0, n_slots=2)
    b = wl.make_scenario(seed=3, snr_db=0, n_slots=2)
    c = wl.make_scenario(seed=3, snr_db=20, n_slots=2)
    d = wl.make_scenario(seed=4, snr_db=0, n_slots=2)
    assert np.array_equal(a.y, b.y)
    assert np.array_equal(a.h, c.h) and np.array_equal(a.x, c.x) and not np.array_equal(a.y, c.y)
    assert not np.array_equal(a.h, d.h)


def test_the_dmrs_symbol_carries_unit_pilots_and_nothing_between_them() -> None:
    s = wl.make_scenario(n_slots=1)
    dmrs = s.x[0, wl.DMRS_SYM]
    assert np.allclose(np.abs(dmrs[wl.PILOTS]), 1.0)
    assert np.count_nonzero(dmrs) == wl.PILOTS.size


def test_the_channel_file_is_a_pathset_and_its_response_has_unit_power() -> None:
    s = wl.make_scenario(n_slots=16, snr_db=30)
    ps = s.channels[0]
    assert ps.a.shape == (4, 1, 24) and ps.min_delay() == 0.0
    assert np.allclose(wl.freq_response(ps), s.h[0])
    assert np.mean(np.abs(s.h) ** 2) == pytest.approx(1.0, rel=0.1)


@pytest.mark.parametrize("ds_ns", wl.DELAY_SPREADS_NS)
def test_the_delay_spread_is_the_one_asked_for(ds_ns) -> None:
    s = wl.make_scenario(seed=1, delay_spread_ns=ds_ns, n_slots=64)
    rms = []
    for ps in s.channels:
        p, tau = np.abs(ps.a[0, 0]) ** 2, ps.tau[0, 0]
        p = p / p.sum()
        rms.append(np.sqrt(np.sum(p * tau**2) - np.sum(p * tau) ** 2))
    assert np.mean(rms) == pytest.approx(ds_ns * 1e-9, rel=0.2)


def test_a_longer_spread_decorrelates_the_channel_faster_across_subcarriers() -> None:
    """What sets sigma (C3): the channel's correlation four subcarriers (two pilots) apart."""
    def corr(ds_ns):
        h = wl.make_scenario(seed=2, delay_spread_ns=ds_ns, n_slots=32).h.reshape(-1, wl.N_SC)
        return abs(np.mean(h[:, 4:] * np.conj(h[:, :-4]))) / np.mean(np.abs(h) ** 2)
    c = [corr(ds) for ds in wl.DELAY_SPREADS_NS]
    assert c[0] > c[1] > c[2] and c[0] > 0.95


def test_the_noise_is_at_the_snr() -> None:
    s = wl.make_scenario(snr_db=10, n_slots=2)
    n = s.y - s.h[:, :, None, :] * s.x[:, None, :, :]
    assert np.mean(np.abs(n) ** 2) == pytest.approx(s.noise_var, rel=0.02)


def test_the_time_domain_slot_returns_its_grid_through_cp_removal_and_an_fft() -> None:
    s = wl.make_scenario(n_slots=1)
    grid = s.y[0, 0]                                   # [symbol, subcarrier]
    t = wl.to_time_domain(grid)
    assert t.size == 14 * wl.N_FFT + 13 * wl.CP + wl.CP_LONG
    bins = (np.arange(wl.N_SC) - wl.N_SC // 2) % wl.N_FFT
    pos = 0
    for sym in range(wl.N_SYM):
        pos += wl.cp_of(sym)
        f = np.fft.fft(t[pos:pos + wl.N_FFT]) / np.sqrt(wl.N_FFT)
        assert np.allclose(f[bins], grid[sym])
        pos += wl.N_FFT
