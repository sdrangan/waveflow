"""The emitter detector's ray-traced workload (``plans/aoa_sionna_workload.md``, *Gates*).

The fast gates need numpy only (the committed pool); the ``sionna`` gates retrace.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect import rt_pool
from examples.aoa_detect.array import element_gain_db, steering
from examples.aoa_detect.workload import (
    Workload,
    WorkloadConfig,
    accuracy_workload,
    place_emitter,
    timing_workload,
)
from waveflow.rfenv.apply import ChannelApplier
from waveflow.rfenv.paths import ABSOLUTE_DELAYS, SCHEMA_VERSION, PathSet, channel_map, spec_hash

C = 299_792_458.0
FS = 30.72e6


@pytest.fixture(scope="module")
def pool():
    return rt_pool.load()


# -- the pool -----------------------------------------------------------------------------------------
def test_the_pool_file_matches_its_metadata(pool):
    m = pool.meta
    assert len(pool) == m["kept"] == min(rt_pool.POOL_MAX, m["eligible"])
    assert m["candidates"] == m["no_path"] + m["below_floor"] + m["eligible"]
    assert int(pool.has_los.sum()) == m["los"]
    assert pool.has_los.mean() == pytest.approx(m["los_fraction"])
    assert pool.valid.sum(axis=1).max() == m["max_paths"] == pool.a.shape[1]
    assert len(m["spec_hash"]) == -(-m["candidates"] // rt_pool.BATCH)
    assert m["versions"]["sionna-rt"] == "2.2.0"


def test_every_position_obeys_the_sector_and_has_a_path_above_the_floor(pool):
    phi, _ = pool.los_direction()
    assert np.all(np.abs(phi) <= np.radians(60.0))
    assert np.all(pool.range_m < 2000.0)
    p = np.where(pool.valid, np.abs(pool.a) ** 2, 0.0).max(axis=1)
    assert np.all(rt_pool.PT_MAX_DBM + 10 * np.log10(p) > rt_pool.NOISE_DBM)
    assert np.all(pool.los <= pool.valid)
    assert np.all(pool.los.sum(axis=1) <= 1)


def test_paths_are_sorted_by_delay_and_the_line_of_sight_comes_first(pool):
    tau = np.where(pool.valid, pool.tau, 1.0)
    assert np.all(np.diff(tau, axis=1) >= 0)
    # invalid entries are padding at the end
    assert np.all(np.diff(pool.valid.astype(int), axis=1) <= 0)
    # the line of sight is the shortest path, at the geometric distance
    los = pool.has_los
    assert np.all(pool.los[los, 0])
    d = np.linalg.norm(pool.pos - pool.gnb, axis=1)
    np.testing.assert_allclose(pool.tau[los, 0], d[los] / C, rtol=1e-6)


def test_the_truth_is_the_line_of_sight_else_the_strongest_path(pool):
    t = pool.truth()
    los = t["los"]
    assert los.any() and (~los).any()
    # with a line of sight: the geometry, which is the line-of-sight path's own arrival direction
    np.testing.assert_allclose(t["phi"][los], t["los_phi"][los])
    np.testing.assert_allclose(t["eps"][los], t["los_eps"][los])
    pp, pe = pool.path_directions()
    np.testing.assert_allclose(pp[los, 0], t["los_phi"][los], atol=1e-5)
    np.testing.assert_allclose(pe[los, 0], t["los_eps"][los], atol=1e-5)
    # without: the strongest path's direction of arrival
    i = pool.strongest()
    n = np.arange(len(pool))
    np.testing.assert_allclose(t["phi"][~los], pp[n, i][~los])
    np.testing.assert_allclose(t["eps"][~los], pe[n, i][~los])


# -- the signal -----------------------------------------------------------------------------------
def test_one_path_is_the_geometric_models_plane_wave():
    """A single path: the samples are ``g a(theta) s``, delayed by the interpolator's D samples."""
    rng = np.random.default_rng(3)
    phi, eps, g = np.radians(23.0), np.radians(-4.0), 2.5 * np.exp(0.7j)
    sig = rt_pool.EmitterSignal(np.array([g / 2.5]), np.array([3.3e-6]), np.array([phi]),
                                np.array([eps]), 2.5, 4, 4, FS)
    d = sig.applier.group_delay_samp
    s = (rng.standard_normal(sig.history_len + 512) + 1j * rng.standard_normal(sig.history_len + 512))
    sig.prime(s[: sig.history_len])
    y = np.vstack([sig.block(s[sig.history_len + k * 256: sig.history_len + (k + 1) * 256])
                   for k in range(2)])
    want = g * s[sig.history_len - d: sig.history_len - d + 512, None] * steering(phi, eps, 4, 4)[None]
    np.testing.assert_allclose(y, want, atol=1e-12)


def _full_pathset(a_rp: np.ndarray, tau: np.ndarray) -> PathSet:
    n_rx, n_p = a_rp.shape
    shape = (n_rx, 1, n_p)
    spec = {"test": "full"}
    return PathSet(a=a_rp.reshape(shape), tau=np.broadcast_to(tau, shape).copy(),
                   doppler=np.zeros(shape), valid=np.ones(shape, bool),
                   manifest={"schema_version": SCHEMA_VERSION, "carrier_hz": 3.5e9,
                             "delays": ABSOLUTE_DELAYS,
                             "channels": channel_map([("rx", i) for i in range(n_rx)], [("tx", 0)]),
                             "generator": {"name": "test"}, "spec": spec,
                             "spec_hash": spec_hash(spec), "created": "2026-11-29"})


def test_the_paths_then_the_array_equal_the_applier_on_the_full_array(pool):
    """The per-path application equals ChannelApplier on the 16-channel PathSet, for the pool's
    richest multipath positions (fractional delays)."""
    rng = np.random.default_rng(4)
    for i in np.argsort(-pool.valid.sum(axis=1))[:3]:
        v = pool.valid[i]
        phi, eps = (x[i][v] for x in pool.path_directions())
        amp = 1e5
        sig = rt_pool.emitter_signal(pool, int(i), amp, 4, 4, FS)
        S = steering(phi, eps, 4, 4)                                  # (P, 16)
        ref = ChannelApplier(_full_pathset((pool.a[i][v] * amp)[None, :] * S.T, pool.tau[i][v]),
                             FS, delay_mode="relative")
        for k in range(3):
            s = rng.standard_normal(256) + 1j * rng.standard_normal(256)
            np.testing.assert_allclose(sig.block(s), ref.process(s[None], k * 256).T,
                                       rtol=1e-10, atol=1e-10 * amp)


def test_a_line_of_sight_emitters_power_is_its_snr(pool):
    """One path: the mean power per element is the per-element SNR the truth log records."""
    cfg = timing_workload(mode="rt")
    i = int(np.flatnonzero(pool.valid.sum(axis=1) == 1)[0])
    pt = 20.0
    snr = pt + pool.element_gain_db(4, 4, FS)[i] - cfg.noise_dbm
    assert pool.element_gain_db(4, 4, FS)[i] == pytest.approx(pool.gain_db()[i], abs=1e-9)
    sig = rt_pool.emitter_signal(pool, i, np.sqrt(10 ** ((pt - cfg.noise_dbm) / 10)), 4, 4, FS)
    rng = np.random.default_rng(5)
    s = (rng.standard_normal(200_000) + 1j * rng.standard_normal(200_000)) / np.sqrt(2)
    p = np.mean(np.abs(sig.block(s)) ** 2)
    assert 10 * np.log10(p) == pytest.approx(snr, abs=0.05)


def test_a_multipath_emitters_power_is_its_snr(pool):
    """Several paths, some within a sample of each other: the measured mean power per element is
    the element gain, not the paths' power sum."""
    rng = np.random.default_rng(6)
    g = pool.element_gain_db(4, 4, FS)
    multi = np.flatnonzero(pool.valid.sum(axis=1) >= 2)
    i = int(multi[np.argmax(np.abs(g[multi] - pool.gain_db()[multi]))])
    assert abs(g[i] - pool.gain_db()[i]) > 0.5
    amp = 1.0 / np.sqrt(10 ** (g[i] / 10))
    sig = rt_pool.emitter_signal(pool, i, amp, 4, 4, FS)
    s = (rng.standard_normal(400_000) + 1j * rng.standard_normal(400_000)) / np.sqrt(2)
    sig.prime(s[: sig.history_len])
    p = np.mean(np.abs(sig.block(s[sig.history_len:])) ** 2)
    assert 10 * np.log10(p) == pytest.approx(0.0, abs=0.03)


# -- the mode ---------------------------------------------------------------------------------------
def test_the_rt_workload_is_fixed_by_its_seed_and_logs_its_truth(pool):
    def run():
        w = Workload(timing_workload(mode="rt", seed=7))
        return [(re.copy(), im.copy()) for _, re, im in w.blocks(40)], w.finish()

    b1, t1 = run()
    b2, t2 = run()
    assert all(np.array_equal(x[0], y[0]) and np.array_equal(x[1], y[1]) for x, y in zip(b1, b2))
    assert [vars(e) for e in t1] == [vars(e) for e in t2]
    assert len(t1) > 20
    truth = pool.truth()
    cfg = WorkloadConfig()
    gain = pool.element_gain_db(cfg.n_h, cfg.n_v, cfg.fs)
    for e in t1:
        assert 0 <= e.pool_index < len(pool)
        assert e.los == bool(truth["los"][e.pool_index])
        assert e.phi == truth["phi"][e.pool_index] and e.eps == truth["eps"][e.pool_index]
        assert e.snr_db == pytest.approx(e.pt_dbm + gain[e.pool_index] - cfg.noise_dbm)
        assert 5.0 <= e.pt_dbm <= 30.0


def test_an_idle_rt_channel_is_noise_and_a_busy_one_carries_its_emitter():
    w = Workload(timing_workload(mode="rt", seed=2, p_burst=0.0, p_pulse_enter=0.0))
    for n, re, im in w.blocks(30):
        x = (re + 1j * im) / w.cfg.noise_lsb
        for j in range(w.cfg.C):
            e = next((e for e in w.truth if e.channel == j and e.on_at(n)), None)
            p = 10 * np.log10(np.mean(np.abs(x[j]) ** 2))
            if e is None:
                assert abs(p) < 0.5
            elif e.snr_db > 15:
                assert p == pytest.approx(10 * np.log10(1 + 10 ** (e.snr_db / 10)), abs=1.5)


def test_the_accuracy_twin_draws_the_snr_uniformly():
    cfg = accuracy_workload(mode="rt")
    assert cfg.mode == "rt" and cfg.rt_power == "snr"
    rng = np.random.default_rng(0)
    snr = np.array([place_emitter(rng, cfg)["snr_db"] for _ in range(4000)])
    assert snr.min() >= -20 and snr.max() <= 30
    assert abs(np.mean(snr) - 5.0) < 0.6


# -- retraced (Sionna RT) ---------------------------------------------------------------------------
@pytest.mark.sionna
def test_the_committed_pool_is_what_a_fresh_trace_gives(pool):
    """The first batch retraced: its spec hash and every kept position's paths, bit for bit."""
    from examples.data.denver import scenario as sc

    grid = sc.coverage_grid()
    gnb, pos = rt_pool.candidates(grid)
    np.testing.assert_array_equal(gnb, pool.gnb)
    rec = rt_pool.trace_batch(gnb, pos[: rt_pool.BATCH])
    assert rec["spec_hash"] == pool.meta["spec_hash"][0]
    with np.load(rt_pool.POOL_FILE) as f:
        cand = f["cand_index"]
    sel = cand < rt_pool.BATCH
    np.testing.assert_array_equal(pos[cand[sel]], pool.pos[sel])
    n = int(pool.valid[sel].sum(axis=1).max())
    assert int(rec["valid"][cand[sel]].sum(axis=1).max()) == n
    for k in ("a", "tau", "valid", "los", "k_rx"):
        np.testing.assert_array_equal(rec[k][cand[sel]][:, :n], getattr(pool, k)[sel][:, :n],
                                      err_msg=k)


@pytest.mark.sionna
def test_an_emitter_alone_in_an_empty_scene_is_the_geometric_model():
    """One emitter, no buildings: one path, the line of sight, its direction the geometry's and its
    gain free-space loss plus the tilted element's pattern (``element_gain_db``) plus the UE's dipole,
    pointed at the array (1.76 dBi)."""
    from waveflow.rfenv.sionna_backend import DeviceSpec, SceneSpec

    from examples.data.denver import scenario as sc

    gnb = np.array([0.0, 0.0, 40.0])
    pos = np.array([[700.0, 250.0, 1.5], [1500.0, -900.0, 1.5]])
    spec = rt_pool.scene_spec(gnb, pos)
    spec = SceneSpec(scene="empty", frequency_hz=spec.frequency_hz, transmitters=spec.transmitters,
                     receivers=spec.receivers, tx_array=spec.tx_array, rx_array=spec.rx_array,
                     solver=spec.solver)
    rec = sc.trace_links(spec)
    a, valid, los, k = (rec[x][0] for x in ("a", "valid", "los", "k_rx"))
    for i, p in enumerate(pos):
        assert valid[i].sum() == 1 and los[i, 0]
        u = (p - gnb) / np.linalg.norm(p - gnb)
        np.testing.assert_allclose(k[i, 0], u, atol=1e-6)
        phi, eps = rt_pool.direction(u)
        d = np.linalg.norm(p - gnb)
        want = (-20 * np.log10(4 * np.pi * d / sc.WAVELENGTH)
                + element_gain_db(phi, eps, np.radians(rt_pool.TILT_DEG)) + 1.76)
        assert 20 * np.log10(abs(a[i, 0])) == pytest.approx(want, abs=0.02)
